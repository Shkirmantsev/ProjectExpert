// Host-native bounded scanner and Docker archive transport. No runtime dependencies.
package main

import (
	"archive/tar"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strings"
	"time"
)

type File struct {
	Size int64  `json:"size"`
	SHA  string `json:"sha256"`
}
type Manifest struct {
	Schema     int               `json:"schema_version"`
	Generation string            `json:"generation"`
	Files      map[string]File   `json:"files"`
	VCS        map[string]string `json:"vcs"`
}
type Config struct {
	Repo, Context, Workspace, Runtime, Image string
	Endpoint                                 string
	UID, GID                                 int
}

func command(args ...string) (string, error) {
	b, e := exec.Command("docker", args...).CombinedOutput()
	if e != nil {
		return "", fmt.Errorf("docker operation failed: %w", e)
	}
	return strings.TrimSpace(string(b)), nil
}
func contextName() (string, error) { return command("context", "show") }
func excluded(name string) bool {
	name = filepath.ToSlash(name)
	parts := strings.Split(strings.ToLower(name), "/")
	for i := 0; i+1 < len(parts); i++ {
		if parts[i] == ".claude" && parts[i+1] == "worktrees" {
			return true
		}
	}
	if name == ".idea/workspace.xml" || strings.HasSuffix(name, "/.idea/workspace.xml") {
		return true
	}
	if name == "tmp/local" || strings.HasPrefix(name, "tmp/local/") || name == "distribution/sbom" || strings.HasPrefix(name, "distribution/sbom/") {
		return true
	}
	for _, part := range strings.Split(filepath.ToSlash(name), "/") {
		p := strings.ToLower(part)
		switch p {
		case ".worktrees", ".git", ".svn", ".hg", ".projectexpert-workspace", "project-knowledge", ".project-intelligence-cache", ".project-intelligence-deploy", "node_modules", "__pycache__", ".venv", "venv", "target", "build", "dist", "out", ".next", "vendor", "third_party", "generated", ".generated", "credentials", "credentials.json", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", ".ssh", ".aws", ".azure", ".kube", ".docker", ".npmrc", ".pypirc", ".netrc", ".git-credentials":
			return true
		}
		if strings.HasPrefix(p, ".env") || strings.HasPrefix(p, ".dev_db_dump_") || strings.HasSuffix(p, ".pem") || strings.HasSuffix(p, ".key") || strings.HasSuffix(p, ".p12") || strings.HasSuffix(p, ".pfx") {
			return true
		}
	}
	return false
}

var errStopRequested = errors.New("workspace quiesced before transfer")

func stopRequested(kit string) bool {
	_, err := os.Stat(filepath.Join(kit, "workspace-stop"))
	return err == nil
}
func scanUntilStopped(root, kit string) (Manifest, error) {
	// Avoid an extra NTFS stat per source while keeping cancellation responsive.
	nextCheck := time.Time{}
	return scanControlled(root, func() bool {
		if time.Now().Before(nextCheck) {
			return false
		}
		nextCheck = time.Now().Add(100 * time.Millisecond)
		return stopRequested(kit)
	}, kit)
}
func scan(root string, omit ...string) (Manifest, error) {
	return scanControlled(root, nil, omit...)
}
func scanControlled(root string, stopped func() bool, omit ...string) (Manifest, error) {
	policy, policyErr := loadPolicy(root)
	if policyErr != nil {
		return Manifest{}, policyErr
	}
	m := Manifest{Schema: 1, Files: map[string]File{}, VCS: map[string]string{"provider": "none"}}
	var total int64
	seen := map[string]bool{}
	err := filepath.WalkDir(root, func(path string, d os.DirEntry, e error) error {
		if stopped != nil && stopped() {
			return errStopRequested
		}
		if e != nil {
			return e
		}
		if path == root {
			return nil
		}
		for _, skip := range omit {
			if path == skip {
				if d.IsDir() {
					return filepath.SkipDir
				}
				return nil
			}
		}
		name, e := filepath.Rel(root, path)
		if e != nil {
			return e
		}
		name = filepath.ToSlash(name)
		if excluded(name) || policy.excludes(name, d.IsDir()) {
			if d.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		if d.Type()&os.ModeSymlink != 0 {
			return nil
		}
		info, e := d.Info()
		if e != nil {
			return e
		}
		if reparse(info) {
			if d.IsDir() {
				return filepath.SkipDir
			}
			return nil
		}
		if !info.Mode().IsRegular() {
			if d.IsDir() {
				return nil
			}
			return errors.New("special source file")
		}
		if reparse(info) {
			return errors.New("reparse source file")
		}
		if info.Size() > policy.maxFile {
			return nil
		}
		if len(m.Files) >= 200000 {
			return errors.New("file limit")
		}
		total += info.Size()
		if total > 20*1024*1024*1024 {
			return errors.New("byte limit")
		}
		key := strings.ToLower(name)
		if seen[key] {
			return errors.New("case collision")
		}
		seen[key] = true
		if hash, ok := cached(path, info.Size(), info.ModTime().UnixNano()); ok {
			m.Files[name] = File{info.Size(), hash}
			return nil
		}
		f, e := openSource(path)
		if e != nil {
			return e
		}
		h := sha256.New()
		_, e = io.Copy(h, io.LimitReader(f, info.Size()+1))
		after, se := f.Stat()
		f.Close()
		if e != nil {
			return e
		}
		if se != nil || after.Size() != info.Size() || !after.ModTime().Equal(info.ModTime()) {
			return fmt.Errorf("source changed during scan: %s", name)
		}
		hash := hex.EncodeToString(h.Sum(nil))
		m.Files[name] = File{info.Size(), hash}
		hashCache[path] = cachedHash{info.Size(), info.ModTime().UnixNano(), hash, time.Now().Unix()}
		return nil
	})
	if err != nil {
		return m, err
	}
	m.VCS, err = hostVCS(root)
	if err != nil {
		return m, err
	}
	if err = setIndexGitPolicy(root, &m); err != nil {
		return m, err
	}
	b, _ := json.Marshal(struct {
		Files map[string]File
		VCS   map[string]string
	}{m.Files, m.VCS})
	h := sha256.Sum256(b)
	m.Generation = hex.EncodeToString(h[:])
	return m, nil
}
func save(path string, v any) error {
	data, e := json.MarshalIndent(v, "", "  ")
	if e != nil {
		return e
	}
	return saveBytes(path, data)
}
func saveBytes(path string, data []byte) error {
	f, e := os.CreateTemp(filepath.Dir(path), ".workspace-write-")
	if e != nil {
		return e
	}
	temporary := f.Name()
	defer os.Remove(temporary)
	if _, e = f.Write(data); e != nil {
		f.Close()
		return e
	}
	if e = f.Sync(); e != nil {
		f.Close()
		return e
	}
	if e = f.Close(); e != nil {
		return e
	}
	if e = os.Rename(temporary, path); e != nil {
		return e
	}
	return syncDirectory(filepath.Dir(path))
}
func readConfig(kit string) (Config, error) {
	var c Config
	b, e := os.ReadFile(filepath.Join(kit, "workspace-agent.json"))
	if e == nil {
		e = json.Unmarshal(b, &c)
	}
	return c, e
}
func pinned(c Config) error {
	n, e := contextName()
	if e != nil {
		return e
	}
	endpoint, err := command("context", "inspect", c.Context, "--format", "{{.Endpoints.docker.Host}}")
	if err != nil || endpoint != c.Endpoint {
		return errors.New("Docker endpoint changed; refusing transfer")
	}
	if n != c.Context {
		return errors.New("Docker context changed; refusing transfer")
	}
	return nil
}
func prepare(repo, kit string) error {
	ctx, e := contextName()
	if e != nil {
		return e
	}
	endpoint, e := command("context", "inspect", ctx, "--format", "{{.Endpoints.docker.Host}}")
	if e != nil {
		return e
	}
	if !strings.HasPrefix(endpoint, "unix://") && !strings.HasPrefix(endpoint, "npipe://") {
		return errors.New("only local Docker endpoints are allowed")
	}
	kind, e := command("--context", ctx, "info", "--format", "{{.OSType}}")
	if e != nil || kind != "linux" {
		return errors.New("Linux Docker engine required")
	}
	hash := sha256.Sum256([]byte(repo + "\x00" + ctx + "\x00" + endpoint))
	id := hex.EncodeToString(hash[:12])
	image := configuredImage(kit)
	if image == "" {
		return errors.New("PI_IMAGE missing: use a published digest-bound deployment kit or set an explicit compatible image")
	}
	if strings.ContainsAny(repo+image, "\r\n"+string(rune(39))+string(rune(34))) {
		return errors.New("invalid configuration")
	}
	if e = os.MkdirAll(filepath.Join(repo, "project-knowledge"), 0755); e != nil {
		return e
	}
	uid, gid := owners(repo)
	c := Config{Repo: repo, Context: ctx, Endpoint: endpoint, Workspace: "projectexpert-workspace-" + id, Runtime: "projectexpert-runtime-" + id, Image: image, UID: uid, GID: gid}
	if e = os.MkdirAll(kit, 0700); e != nil {
		return e
	}
	if previous, err := readConfig(kit); err == nil {
		if previous.Repo != repo || previous.Context != ctx || previous.Endpoint != endpoint || previous.Image != image {
			if guard, lockErr := supervisorLock(filepath.Join(kit, "workspace-supervisor.lock")); lockErr != nil {
				return errors.New("stop the existing workspace supervisor before changing project, context or image")
			} else {
				guard.Close()
			}
		}
		if previous.Repo == repo && previous.Context == ctx && previous.Endpoint == endpoint {
			c.Runtime = previous.Runtime
		}
	}
	if e = mountPreflight(&c); e != nil {
		return e
	}
	if e = save(filepath.Join(kit, "workspace-agent.json"), c); e != nil {
		return e
	}
	return writeWorkspaceEnv(c, kit)
}
func writeWorkspaceEnv(c Config, kit string) error {
	env := fmt.Sprintf("PI_WORKSPACE_MODE=volume\nPI_WORKSPACE_VOLUME=%s\nPI_RUNTIME_VOLUME=%s\nPI_CANONICAL_HOST_DIR='%s'\nPI_WORKSPACE_CONTEXT=%s\n", c.Workspace, c.Runtime, filepath.ToSlash(filepath.Join(c.Repo, "project-knowledge")), c.Context)
	return saveBytes(filepath.Join(kit, "workspace.env"), []byte(env))
}
func syncRepo(c Config, kit string) error {
	deadline := time.Now().Add(120 * time.Second)
	for {
		if stopRequested(kit) {
			return errStopRequested
		}
		lock, err := supervisorLock(filepath.Join(kit, "workspace-operation.lock"))
		if err == nil {
			defer lock.Close()
			return syncRepoLocked(c, kit)
		}
		if time.Now().After(deadline) {
			return errors.New("workspace operation lock timed out")
		}
		time.Sleep(100 * time.Millisecond)
	}
}

// firstChangedSource makes a volatile source actionable without exposing contents.
func firstChangedSource(before, after Manifest) string {
	names := map[string]bool{}
	for name := range before.Files {
		names[name] = true
	}
	for name := range after.Files {
		names[name] = true
	}
	ordered := make([]string, 0, len(names))
	for name := range names {
		ordered = append(ordered, name)
	}
	sort.Strings(ordered)
	for _, name := range ordered {
		previous, was := before.Files[name]
		current, now := after.Files[name]
		if was != now || previous != current {
			return name
		}
	}
	return "VCS metadata"
}
func syncRepoLocked(c Config, kit string) error {
	started := time.Now()
	phase := func(name string, count int) {
		save(filepath.Join(kit, "workspace-operation-status.json"), map[string]any{
			"schema_version": 1, "operation": "sync", "phase": name, "scan_entries": count,
			"stop_requested": stopRequested(kit), "elapsed_seconds": time.Since(started).Seconds()})
	}
	phase("scan", 0)
	defer phase("idle", 0)
	if e := pinned(c); e != nil {
		return e
	}
	if !cacheLoaded {
		cacheLoaded = true
		b, _ := os.ReadFile(filepath.Join(kit, "workspace-hash-cache.json"))
		json.Unmarshal(b, &hashCache)
		if hashCache == nil {
			hashCache = map[string]cachedHash{}
		}
	}
	m, e := scanUntilStopped(c.Repo, kit)
	if e != nil {
		return e
	}
	confirm, err := scanUntilStopped(c.Repo, kit)
	if err != nil {
		return err
	}
	if confirm.Generation != m.Generation {
		return fmt.Errorf("source changed during reconciliation: %s; retry", firstChangedSource(m, confirm))
	}
	var old Manifest
	for _, v := range []string{c.Workspace, c.Runtime} {
		if _, e = command("--context", c.Context, "volume", "create", v); e != nil {
			return e
		}
	}
	// Receiver owns the applied manifest; host state is only a cache.
	raw, err := command("--context", c.Context, "run", "--rm", "--network", "none", "--mount", "type=volume,src="+c.Workspace+",dst=/repo,readonly", "--entrypoint", "python", c.Image, "-c", `import pathlib; p=pathlib.Path('/repo/.projectexpert-workspace/applied-generation.json');print(p.read_text() if p.exists() else '{}')`)
	if err != nil {
		return err
	}
	if err = json.Unmarshal([]byte(raw), &old); err != nil {
		return err
	}
	if stopRequested(kit) {
		return errStopRequested
	}
	// Cancellation owns only the transfer. Commit is fenced separately once
	// the archive has been sent and the receiver can start publication.
	phase("transfer", len(m.Files))
	args := []string{"--context", c.Context, "run", "--rm", "-i", "--network", "none", "--mount", "type=volume,src=" + c.Workspace + ",dst=/repo", "--entrypoint", "python", c.Image, "-m", "pi_platform.adapters.sync.workspace_importer", "--owner-uid", fmt.Sprint(c.UID), "--owner-gid", fmt.Sprint(c.GID)}
	transferCtx, cancelTransfer := context.WithCancel(context.Background())
	defer cancelTransfer()
	transferDone := make(chan struct{})
	watcherDone := make(chan struct{})
	transferring := true
	defer func() {
		if transferring {
			close(transferDone)
		}
	}()
	cmd := exec.CommandContext(transferCtx, "docker", args...)
	stdin, e := cmd.StdinPipe()
	if e != nil {
		return e
	}
	cmd.Stdout = os.Stdout
	cmd.Stderr = os.Stderr
	if e = cmd.Start(); e != nil {
		return e
	}
	go func() {
		defer close(watcherDone)
		ticker := time.NewTicker(100 * time.Millisecond)
		defer ticker.Stop()
		for {
			select {
			case <-transferDone:
				return
			case <-ticker.C:
				if stopRequested(kit) {
					cancelTransfer()
					return
				}
			}
		}
	}()
	tw := tar.NewWriter(stdin)
	data, _ := json.Marshal(m)
	e = tw.WriteHeader(&tar.Header{Name: "manifest.json", Mode: 0600, Size: int64(len(data))})
	if e == nil {
		_, e = tw.Write(data)
	}
	var bytes int64
	for name, meta := range m.Files {
		if e != nil {
			break
		}
		if old.Files[name] == meta {
			continue
		}
		path := filepath.Join(c.Repo, filepath.FromSlash(name))
		info, err := os.Lstat(path)
		if err != nil || !info.Mode().IsRegular() || reparse(info) {
			e = fmt.Errorf("source changed before transfer: %s", name)
			break
		}
		f, err := openSource(path)
		if err != nil {
			e = err
			break
		}
		e = tw.WriteHeader(&tar.Header{Name: name, Mode: 0644, Size: meta.Size})
		if e == nil {
			var n int64
			n, e = io.Copy(tw, io.LimitReader(f, meta.Size+1))
			bytes += n
		}
		f.Close()
	}
	// Keep cancellation responsive during the pipe writes above. Join the
	// watcher before entering commit so it cannot interrupt a valid publish.
	close(transferDone)
	transferring = false
	<-watcherDone
	closeErr := tw.Close()
	stdin.Close()
	phase("commit", len(m.Files))
	waitErr := cmd.Wait()
	if transferCtx.Err() != nil {
		return errStopRequested
	}
	if e != nil {
		return e
	}
	if closeErr != nil {
		return closeErr
	}
	if waitErr != nil {
		os.Remove(filepath.Join(kit, "workspace-manifest.json"))
		return waitErr
	}
	save(filepath.Join(kit, "workspace-hash-cache.json"), hashCache)
	if e = save(filepath.Join(kit, "workspace-manifest.json"), m); e != nil {
		return e
	}
	return save(filepath.Join(kit, "workspace-status.json"), map[string]any{"generation": m.Generation, "transferred_bytes": bytes, "last_sync": time.Now().UTC(), "pending_files": 0})
}
func run() error {
	if len(os.Args) < 2 {
		return errors.New("expected prepare, sync, supervise, stop, status")
	}
	action := os.Args[1]
	fs := flag.NewFlagSet(action, flag.ContinueOnError)
	backupPath := fs.String("backup", "", "verified host snapshot for explicit inactive restore")
	repo := fs.String("repo", "", "host repository")
	kit := fs.String("kit", "", "deployment kit")
	if e := fs.Parse(os.Args[2:]); e != nil {
		return e
	}
	if *repo == "" || *kit == "" {
		return errors.New("--repo and --kit required")
	}
	r, e := filepath.Abs(*repo)
	if e != nil {
		return e
	}
	k, e := filepath.Abs(*kit)
	if e != nil {
		return e
	}
	if action == "prepare" {
		return prepare(r, k)
	}
	c, e := readConfig(k)
	if e != nil {
		return e
	}
	if c.Repo != r {
		return errors.New("repository identity mismatch")
	}
	switch action {
	case "sync":
		// An explicit startup/manual sync resumes a previously quiesced kit.
		if stopRequested(k) {
			if err := resumeQuiesced(k); err != nil {
				return err
			}
		}
		return syncRepo(c, k)
	case "context":
		if e = pinned(c); e != nil {
			return e
		}
		if e = writeWorkspaceEnv(c, k); e != nil {
			return e
		}
		fmt.Println(c.Context)
		return nil
	case "backup":
		return backup(c, k)
	case "restore":
		return restore(c, k, *backupPath)
	case "status":
		b, e := os.ReadFile(filepath.Join(k, "workspace-status.json"))
		if e != nil {
			return e
		}
		var status map[string]any
		if e = json.Unmarshal(b, &status); e != nil {
			return e
		}
		if raw, err := os.ReadFile(filepath.Join(k, "workspace-backup-status.json")); err == nil {
			var backupState any
			if json.Unmarshal(raw, &backupState) == nil {
				status["backup"] = backupState
			}
		}
		if raw, err := os.ReadFile(filepath.Join(k, "workspace-operation-status.json")); err == nil {
			var operationState any
			if json.Unmarshal(raw, &operationState) == nil {
				status["operation"] = operationState
			}
		}
		output, e := json.MarshalIndent(status, "", "  ")
		if e != nil {
			return e
		}
		fmt.Println(string(output))
		return nil
	case "stop":
		timeout := 15 * time.Second
		if raw := os.Getenv("PI_WORKSPACE_STOP_TIMEOUT_SECONDS"); raw != "" {
			parsed, err := time.ParseDuration(raw + "s")
			if err != nil || parsed < time.Second || parsed > 120*time.Second {
				return errors.New("stop timeout must be 1..120 seconds")
			}
			timeout = parsed
		}
		return quiesce(k, timeout)
	case "supervise":
		lock := filepath.Join(k, "workspace-supervisor.lock")
		f, e := supervisorLock(lock)
		if e != nil {
			return e
		}
		defer f.Close()
		os.Remove(filepath.Join(k, "workspace-stop"))
		backoff := time.Second
		backupCtx, cancelBackups := context.WithCancel(context.Background())
		defer cancelBackups()
		go func() {
			ticker := time.NewTicker(100 * time.Millisecond)
			defer ticker.Stop()
			for {
				select {
				case <-backupCtx.Done():
					return
				case <-ticker.C:
					if stopRequested(k) {
						cancelBackups()
						return
					}
				}
			}
		}()
		var schedule backupSchedule
		events := watch(c.Repo, k)
		for {
			if _, e := os.Stat(filepath.Join(k, "workspace-stop")); e == nil {
				return nil
			}
			e = syncRepo(c, k)
			if errors.Is(e, errStopRequested) {
				return nil
			}
			if e != nil {
				save(filepath.Join(k, "workspace-status.json"), map[string]string{"error": e.Error()})
				if waitForStop(k, backoff) {
					return nil
				}
				if backoff < 30*time.Second {
					backoff *= 2
				}
			} else {
				backoff = time.Second
				if stopRequested(k) {
					return nil
				}
				if err := schedule.run(backupCtx, k, time.Now(), func(ctx context.Context) (string, error) {
					return activeGeneration(ctx, c)
				}, func(ctx context.Context) error {
					return backupContext(ctx, c, k)
				}); err != nil && backupCtx.Err() == nil {
					fmt.Fprintln(os.Stderr, "Runtime backup pending:", err)
				}
				select {
				case <-events:
					hashCache = map[string]cachedHash{}
					time.Sleep(debounceInterval())
				case <-time.After(5 * time.Second):
				}
			}
		}
	default:
		return errors.New("unknown action")
	}
}

func waitForStop(kit string, duration time.Duration) bool {
	deadline := time.Now().Add(duration)
	for time.Now().Before(deadline) {
		if stopRequested(kit) {
			return true
		}
		remaining := time.Until(deadline)
		if remaining > 100*time.Millisecond {
			remaining = 100 * time.Millisecond
		}
		time.Sleep(remaining)
	}
	return stopRequested(kit)
}

func resumeQuiesced(kit string) error {
	supervisor, err := supervisorLock(filepath.Join(kit, "workspace-supervisor.lock"))
	if err != nil {
		return errors.New("STOP_PENDING: supervisor has not quiesced")
	}
	defer supervisor.Close()
	operation, err := supervisorLock(filepath.Join(kit, "workspace-operation.lock"))
	if err != nil {
		return errors.New("STOP_PENDING: operation has not quiesced")
	}
	defer operation.Close()
	return os.Remove(filepath.Join(kit, "workspace-stop"))
}

// Signal first; never wait on the operation lock before asking the scanner to stop.
func quiesce(kit string, timeout time.Duration) error {
	if err := os.WriteFile(filepath.Join(kit, "workspace-stop"), []byte("stop"), 0600); err != nil {
		return err
	}
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		supervisor, err := supervisorLock(filepath.Join(kit, "workspace-supervisor.lock"))
		if err == nil {
			operation, opErr := supervisorLock(filepath.Join(kit, "workspace-operation.lock"))
			if opErr == nil {
				operation.Close()
				supervisor.Close()
				return save(filepath.Join(kit, "workspace-operation-status.json"), map[string]any{"schema_version": 1, "state": "quiesced", "stop_requested": true})
			}
			supervisor.Close()
		}
		time.Sleep(50 * time.Millisecond)
	}
	return errors.New("STOP_PENDING: workspace operation still owns its OS lock; retry stop after safe commit; inspect workspace-operation-status.json")
}

func main() {
	if e := run(); e != nil {
		fmt.Fprintln(os.Stderr, e)
		os.Exit(1)
	}
}

func eventRelevant(root, omit, name string) bool {
	full := filepath.Join(root, filepath.FromSlash(name))
	if full == omit || strings.HasPrefix(full, omit+string(os.PathSeparator)) {
		return false
	}
	return !excluded(filepath.ToSlash(name))
}

func configuredImage(kit string) string {
	image := os.Getenv("PI_IMAGE")
	if image != "" {
		return image
	}
	data, _ := os.ReadFile(filepath.Join(kit, "deployment.env"))
	for _, line := range strings.Split(string(data), "\n") {
		if strings.HasPrefix(line, "PI_IMAGE=") {
			image = strings.Trim(strings.TrimSpace(strings.TrimPrefix(line, "PI_IMAGE=")), "\"'")
		}
	}
	if image != "" {
		return image
	}
	// The digest-bound release is shipped by the trusted kit exporter. Never
	// invent a registry digest or take a mutable source-template tag here.
	data, err := os.ReadFile(filepath.Join(kit, "asset-release.json"))
	if err != nil {
		return ""
	}
	var release struct {
		Schema int    `json:"schema_version"`
		Status string `json:"release_status"`
		Image  string `json:"application_image"`
	}
	if json.Unmarshal(data, &release) != nil || release.Schema != 1 || release.Status != "verified" {
		return ""
	}
	const prefix = "ghcr.io/shkirmantsev/project-intelligence@sha256:"
	if !strings.HasPrefix(release.Image, prefix) {
		return ""
	}
	digest := strings.TrimPrefix(release.Image, prefix)
	if len(digest) != 64 || strings.ToLower(digest) != digest {
		return ""
	}
	if _, err := hex.DecodeString(digest); err != nil {
		return ""
	}
	return release.Image
}
