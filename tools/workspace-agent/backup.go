package main

import (
	"archive/tar"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

type Checkpoint struct {
	Schema     int             `json:"schema_version"`
	Product    string          `json:"product_version"`
	Generation string          `json:"generation"`
	Profile    string          `json:"embedding_profile"`
	Files      map[string]File `json:"files"`
}

func checkpointPath(name string) bool {
	if name == "" || strings.ContainsAny(name, "\\:\x00") || strings.HasPrefix(name, "/") {
		return false
	}
	for _, part := range strings.Split(name, "/") {
		if part == "" || part == "." || part == ".." {
			return false
		}
	}
	return true
}
func allowedCheckpoint(name string) bool {
	switch name {
	case "runtime.db", "embeddings.sqlite", "index.json", "wal.jsonl", "documents-v2.sqlite", "ingestion.json", "source-inventory.json", "workspace-index.json", "indexing-state.sqlite":
		return true
	}
	first := strings.Split(name, "/")[0]
	switch first {
	case "objects", "indexes", "runtime-state", "document-assets", "dense", "graph":
		return !strings.HasSuffix(name, "-wal") && !strings.HasSuffix(name, "-shm") && !strings.HasSuffix(name, ".tmp") && !strings.HasSuffix(name, ".lock")
	}
	return false
}

type backupReader struct {
	ctx    context.Context
	source io.Reader
}

func (r backupReader) Read(buffer []byte) (int, error) {
	if err := r.ctx.Err(); err != nil {
		return 0, err
	}
	return r.source.Read(buffer)
}

func verifyBackup(root string) (Checkpoint, error) {
	return verifyBackupContext(context.Background(), root)
}

func verifyBackupContext(ctx context.Context, root string) (Checkpoint, error) {
	var m Checkpoint
	data, e := os.ReadFile(filepath.Join(root, "checkpoint-manifest.json"))
	if e != nil || len(data) > 16*1024*1024 {
		return m, errors.New("missing or oversized checkpoint manifest")
	}
	if e = json.Unmarshal(data, &m); e != nil {
		return m, e
	}
	if m.Schema != 1 || m.Product != "0.1.0" || m.Generation == "" || m.Profile == "" || len(m.Files) > 200000 {
		return m, errors.New("incompatible checkpoint")
	}
	var total int64
	for name, meta := range m.Files {
		if !checkpointPath(name) || !allowedCheckpoint(name) || meta.Size < 0 {
			return m, errors.New("unsafe backup entry")
		}
		path := filepath.Join(root, filepath.FromSlash(name))
		info, err := os.Lstat(path)
		if err != nil || !info.Mode().IsRegular() || info.Size() != meta.Size {
			return m, errors.New("backup size mismatch")
		}
		f, err := openSource(path)
		if err != nil {
			return m, err
		}
		h := sha256.New()
		_, err = io.Copy(h, backupReader{ctx, f})
		f.Close()
		if err != nil || hex.EncodeToString(h.Sum(nil)) != meta.SHA {
			return m, errors.New("backup checksum mismatch")
		}
		total += meta.Size
		if total > 20*1024*1024*1024 {
			return m, errors.New("backup byte limit")
		}
	}
	bundlePath := filepath.Join(root, "runtime-state", "snapshot.json")
	if _, ok := m.Files["runtime-state/snapshot.json"]; !ok {
		return m, errors.New("checkpoint missing active snapshot")
	}
	bundleBytes, err := os.ReadFile(bundlePath)
	if err != nil {
		return m, err
	}
	if err := verifyBackupBundle(bundleBytes, m); err != nil {
		return m, err
	}
	e = filepath.WalkDir(root, func(path string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if path == root {
			return nil
		}
		if d.Type()&os.ModeSymlink != 0 {
			return errors.New("linked backup entry")
		}
		if d.IsDir() {
			return nil
		}
		rel, _ := filepath.Rel(root, path)
		name := filepath.ToSlash(rel)
		if name != "checkpoint-manifest.json" {
			if _, ok := m.Files[name]; !ok {
				return errors.New("unlisted backup file")
			}
		}
		return nil
	})
	return m, e
}
func verifyBackupBundle(bundleBytes []byte, m Checkpoint) error {
	var bundle struct {
		Active struct {
			Generation string `json:"active_index_generation"`
			Profile    string `json:"embedding_profile_identity"`
		} `json:"active"`
	}
	if err := json.Unmarshal(bundleBytes, &bundle); err != nil || bundle.Active.Generation != m.Generation || bundle.Active.Profile != m.Profile {
		return errors.New("checkpoint generation/profile mismatch")
	}
	return nil
}
func extractBackup(stream io.Reader, root string) error {
	tr := tar.NewReader(stream)
	seen := map[string]bool{}
	var total int64
	for {
		h, e := tr.Next()
		if e == io.EOF {
			break
		}
		if e != nil {
			return e
		}
		if !checkpointPath(h.Name) || seen[h.Name] || h.Typeflag != tar.TypeReg || h.Size < 0 || len(seen) > 200000 {
			return errors.New("unsafe backup archive")
		}
		seen[h.Name] = true
		total += h.Size
		if total > 20*1024*1024*1024 || (h.Name == "checkpoint-manifest.json" && h.Size > 16*1024*1024) {
			return errors.New("backup byte limit")
		}
		target := filepath.Join(root, filepath.FromSlash(h.Name))
		if e = os.MkdirAll(filepath.Dir(target), 0700); e != nil {
			return e
		}
		f, e := os.OpenFile(target, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
		if e != nil {
			return e
		}
		_, e = io.Copy(f, tr)
		if e == nil {
			e = f.Sync()
		}
		f.Close()
		if e != nil {
			return e
		}
	}
	var dirs []string
	e := filepath.WalkDir(root, func(path string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			dirs = append(dirs, path)
		}
		return nil
	})
	if e != nil {
		return e
	}
	sort.Sort(sort.Reverse(sort.StringSlice(dirs)))
	for _, path := range dirs {
		if e = syncDirectory(path); e != nil {
			return e
		}
	}
	return nil
}
func runtimeArgs(c Config, write bool) []string {
	mode := ",readonly"
	if write {
		mode = ""
	}
	return []string{"--context", c.Context, "run", "--rm", "-i", "--network", "none", "--user", fmt.Sprintf("%d:%d", c.UID, c.GID),
		"--mount", "type=volume,src=" + c.Workspace + ",dst=/repo,readonly",
		"--mount", "type=volume,src=" + c.Runtime + ",dst=/repo/.project-intelligence-cache" + mode,
		"--entrypoint", "python", c.Image}
}
func activeGeneration(ctx context.Context, c Config) (string, error) {
	args := runtimeArgs(c, false)
	args = append(args, "-c", `import json,pathlib;p=pathlib.Path('/repo/.project-intelligence-cache/runtime-state/active-version.json'); print(json.loads(p.read_text()).get('active_index_generation','') if p.exists() else '')`)
	probeCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	raw, err := exec.CommandContext(probeCtx, "docker", args...).Output()
	return strings.TrimSpace(string(raw)), err
}

type backupSchedule struct {
	nextProbe time.Time
}

func (s *backupSchedule) run(ctx context.Context, kit string, now time.Time,
	readGeneration func(context.Context) (string, error), writeBackup func(context.Context) error) error {
	if os.Getenv("PI_RUNTIME_BACKUP") == "off" || now.Before(s.nextProbe) {
		return nil
	}
	s.nextProbe = now.Add(5 * time.Minute)
	interval := 24 * time.Hour
	if raw := os.Getenv("PI_RUNTIME_BACKUP_INTERVAL_MINUTES"); raw != "" {
		minutes, err := time.ParseDuration(raw + "m")
		if err != nil || minutes < time.Minute {
			return errors.New("PI_RUNTIME_BACKUP_INTERVAL_MINUTES must be a positive duration in minutes")
		}
		interval = minutes
	}
	var previous struct {
		At         time.Time `json:"last_backup"`
		Generation string    `json:"generation"`
		Path       string    `json:"path"`
	}
	raw, err := os.ReadFile(filepath.Join(kit, "workspace-backup-status.json"))
	if err == nil {
		decodeErr := json.Unmarshal(raw, &previous)
		info, statErr := os.Stat(previous.Path)
		if decodeErr != nil || statErr != nil || !info.IsDir() {
			previous.At, previous.Generation = time.Time{}, ""
		}
	}
	if !previous.At.IsZero() && now.Sub(previous.At) < interval {
		return nil
	}
	generation, err := readGeneration(ctx)
	if err != nil || generation == "" || generation == previous.Generation {
		return err
	}
	return writeBackup(ctx)
}

func backupRoot(c Config) (string, error) {
	root := os.Getenv("PI_RUNTIME_BACKUP_DIR")
	if root == "" {
		root = filepath.Join(filepath.Dir(c.Repo), "ProjectExpert-backups", strings.TrimPrefix(c.Workspace, "projectexpert-workspace-"))
	}
	root, e := filepath.Abs(root)
	if e != nil {
		return "", e
	}
	if e = os.MkdirAll(root, 0700); e != nil {
		return "", e
	}
	resolved, e := filepath.EvalSymlinks(root)
	if e != nil {
		return "", e
	}
	rel, e := filepath.Rel(c.Repo, resolved)
	if e == nil && rel != ".." && !strings.HasPrefix(rel, ".."+string(os.PathSeparator)) {
		return "", errors.New("backup directory must be outside source repository")
	}
	return resolved, nil
}
func backup(c Config, kit string) error {
	return backupContext(context.Background(), c, kit)
}

func backupContext(ctx context.Context, c Config, kit string) (result error) {
	defer func() {
		if result != nil {
			var state map[string]any
			data, _ := os.ReadFile(filepath.Join(kit, "workspace-backup-status.json"))
			json.Unmarshal(data, &state)
			if state == nil {
				state = map[string]any{}
			}
			state["error"] = result.Error()
			state["last_attempt"] = time.Now().UTC()
			save(filepath.Join(kit, "workspace-backup-status.json"), state)
		}
	}()
	lock, e := operationLock(filepath.Join(kit, "workspace-operation.lock"))
	if e != nil {
		return e
	}
	defer lock.Close()
	return backupLocked(ctx, c, kit)
}
func checkpointBytes(checkpoint Checkpoint) int64 {
	var total int64
	for _, file := range checkpoint.Files {
		total += file.Size
	}
	return total
}

func checkBackupSpace(root, kit string, available func(string) (uint64, error)) error {
	var previous struct {
		Bytes int64 `json:"size_bytes"`
	}
	if kit != "" {
		if data, err := os.ReadFile(filepath.Join(kit, "workspace-backup-status.json")); err == nil {
			if json.Unmarshal(data, &previous) != nil || previous.Bytes < 0 || previous.Bytes > 20*1024*1024*1024 {
				previous.Bytes = 0
			}
		}
	}
	free, err := available(root)
	if err != nil {
		return fmt.Errorf("cannot check free space at runtime backup destination: %w", err)
	}
	required := uint64(previous.Bytes) + 256*1024*1024
	if free < required {
		return fmt.Errorf("insufficient free disk space for runtime backup: need %d bytes, have %d", required, free)
	}
	return nil
}

func backupLocked(ctx context.Context, c Config, kit string) error {
	if os.Getenv("PI_RUNTIME_BACKUP") == "off" {
		return nil
	}
	if e := pinned(c); e != nil {
		return e
	}
	retention := 1
	if raw := os.Getenv("PI_RUNTIME_BACKUP_RETENTION"); raw != "" {
		configured, err := strconv.Atoi(raw)
		if err != nil || configured < 1 || configured > 32 {
			return errors.New("PI_RUNTIME_BACKUP_RETENTION must be 1..32")
		}
		retention = configured
	}
	root, e := backupRoot(c)
	if e != nil {
		return e
	}
	root = filepath.Join(root, "incremental-"+identityHash(c.Workspace)[:16])
	generations := filepath.Join(root, "generations")
	if e := ensureBackupDirectory(root); e != nil {
		return e
	}
	if e := ensureBackupDirectory(generations); e != nil {
		return e
	}
	lock, e := supervisorLock(filepath.Join(root, "checkpoint.lock"))
	if e != nil {
		return e
	}
	defer lock.Close()
	if e := checkBackupSpace(root, "", freeBytes); e != nil {
		return e
	}
	ctx, cancel := context.WithTimeout(ctx, 10*time.Minute)
	defer cancel()
	known, e := knownBackupBlocks(ctx, root)
	if e != nil {
		return e
	}
	temporary, e := os.MkdirTemp(generations, ".incomplete-")
	if e != nil {
		return e
	}
	defer os.RemoveAll(temporary)
	args := append(runtimeArgs(c, true), "-m", "pi_platform.adapters.runtime.runtime_checkpoint_export",
		"create", "--target", "/repo", "--incremental")
	cmd := exec.CommandContext(ctx, "docker", args...)
	cmd.Stderr = os.Stderr
	cmd.Stdin = strings.NewReader(known)
	pipe, e := cmd.StdoutPipe()
	if e != nil {
		return e
	}
	if e = cmd.Start(); e != nil {
		return e
	}
	e = receiveIncrementalCheckpoint(ctx, pipe, root, temporary)
	if e != nil {
		cmd.Process.Kill()
	}
	wait := cmd.Wait()
	if e != nil {
		return e
	}
	if wait != nil {
		return wait
	}
	plan, e := loadIncrementalCheckpoint(temporary)
	if e != nil {
		return e
	}
	if e := plan.verify(ctx, root); e != nil {
		return e
	}
	m := plan.Checkpoint
	if err := ctx.Err(); err != nil {
		return err
	}
	name := time.Now().UTC().Format("20060102T150405.000000000Z") + "-" + identityHash(m.Generation)[:16]
	final := filepath.Join(generations, name)
	if e = os.Rename(temporary, final); e != nil {
		return e
	}
	if e = syncDirectory(generations); e != nil {
		return e
	}
	if e = save(filepath.Join(kit, "workspace-backup-status.json"), map[string]any{"last_backup": time.Now().UTC(), "generation": m.Generation, "path": final, "size_bytes": checkpointBytes(m)}); e != nil {
		return e
	}
	// Host acknowledgment follows verification and the final rename.
	ack := append(runtimeArgs(c, true), "-c", `from pathlib import Path; from pi_platform.core.runtime.runtime_checkpoint import atomic_json; import datetime; atomic_json(Path('/repo/.project-intelligence-cache/checkpoint-status.json'), {'last_backup':datetime.datetime.now(datetime.timezone.utc).isoformat(),'error':None,'state':'host-verified'})`)
	ackCtx, cancelAck := context.WithTimeout(ctx, 30*time.Second)
	defer cancelAck()
	if e = exec.CommandContext(ackCtx, "docker", ack...).Run(); e != nil {
		return e
	}
	return pruneIncrementalCheckpoints(ctx, root, final, retention)
}

func restore(c Config, kit, source string) error {
	if source == "" {
		return errors.New("restore requires --backup PATH and stopped application")
	}
	if e := pinned(c); e != nil {
		return e
	}
	source, e := filepath.Abs(source)
	if e != nil {
		return e
	}
	var incremental *incrementalCheckpoint
	var objectsRoot string
	if _, err := os.Lstat(filepath.Join(source, incrementalManifestName)); err == nil {
		parent := filepath.Dir(source)
		if filepath.Base(parent) != "generations" {
			return errors.New("incremental checkpoint must stay with its object store and generations directory")
		}
		objectsRoot = filepath.Dir(parent)
		for _, path := range []string{objectsRoot, parent, source} {
			info, err := os.Lstat(path)
			if err != nil || !info.IsDir() || reparse(info) {
				return errors.New("unsafe incremental checkpoint location")
			}
		}
		lock, err := supervisorLock(filepath.Join(objectsRoot, "checkpoint.lock"))
		if err != nil {
			return err
		}
		defer lock.Close()
		plan, err := loadIncrementalCheckpoint(source)
		if err != nil {
			return err
		}
		if err := plan.verify(context.Background(), objectsRoot); err != nil {
			return err
		}
		incremental = &plan
	} else if !os.IsNotExist(err) {
		return err
	} else if _, e = verifyBackup(source); e != nil {
		return e
	}
	running, e := command("--context", c.Context, "ps", "-q", "--filter", "volume="+c.Workspace)
	if e != nil {
		return e
	}
	if running != "" {
		return errors.New("stop application and supervisor before restore")
	}
	if f, err := supervisorLock(filepath.Join(kit, "workspace-supervisor.lock")); err != nil {
		return errors.New("stop supervisor before restore")
	} else {
		defer f.Close()
	}
	selected := c.Runtime + "-restore-" + time.Now().UTC().Format("20060102150405")
	if _, e = command("--context", c.Context, "volume", "create", selected); e != nil {
		return e
	}
	args := []string{"--context", c.Context, "run", "--rm", "-i", "--network", "none", "--mount", "type=volume,src=" + selected + ",dst=/inactive", "--entrypoint", "python", c.Image, "-m", "pi_platform.adapters.runtime.runtime_checkpoint_export", "restore", "--inactive-root", "/inactive"}
	cmd := exec.Command("docker", args...)
	cmd.Stderr = os.Stderr
	pipe, e := cmd.StdinPipe()
	if e != nil {
		return e
	}
	if e = cmd.Start(); e != nil {
		return e
	}
	tw := tar.NewWriter(pipe)
	if incremental != nil {
		e = incremental.writeTar(context.Background(), objectsRoot, tw)
	} else {
		e = filepath.WalkDir(source, func(path string, d os.DirEntry, err error) error {
			if err != nil {
				return err
			}
			if d.IsDir() {
				return nil
			}
			rel, _ := filepath.Rel(source, path)
			info, err := d.Info()
			if err != nil {
				return err
			}
			if err = tw.WriteHeader(&tar.Header{Name: filepath.ToSlash(rel), Mode: 0600, Size: info.Size()}); err != nil {
				return err
			}
			f, err := openSource(path)
			if err != nil {
				return err
			}
			defer f.Close()
			_, err = io.Copy(tw, f)
			return err
		})
	}
	closeErr := tw.Close()
	pipe.Close()
	wait := cmd.Wait()
	if e != nil {
		return e
	}
	if closeErr != nil {
		return closeErr
	}
	if wait != nil {
		return wait
	}
	c.Runtime = selected
	if e = save(filepath.Join(kit, "workspace-agent.json"), c); e != nil {
		return e
	}
	if e = writeWorkspaceEnv(c, kit); e != nil {
		return e
	}
	fmt.Println("Restored into inactive volume", selected, "; previous runtime preserved. Start normally to validate/rebuild readiness.")
	return nil
}
