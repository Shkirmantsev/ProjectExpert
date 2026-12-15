package main

import (
	"archive/tar"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

const checkpointBlockBytes = 4 * 1024 * 1024
const checkpointManifestBytes = 48 * 1024 * 1024
const incrementalManifestName = "checkpoint-v2.json"

type incrementalCheckpoint struct {
	Schema     int                 `json:"schema_version"`
	Checkpoint Checkpoint          `json:"checkpoint"`
	Blocks     map[string][]string `json:"blocks"`
}

func validBlockID(id string) bool {
	_, err := hex.DecodeString(id)
	return len(id) == 64 && id == strings.ToLower(id) && err == nil
}

func blockPath(root, id string) string {
	return filepath.Join(root, "objects", id[:2], id)
}

func digestBlock(data []byte) string {
	hash := sha256.Sum256(data)
	return hex.EncodeToString(hash[:])
}

func readBackupFile(path string, limit int64) ([]byte, error) {
	file, err := openSource(path)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, limit+1))
	if err == nil && int64(len(data)) > limit {
		err = errors.New("checkpoint entry exceeds limit")
	}
	return data, err
}

func backupBlocks(root string, visit func(string, string) error) error {
	objects := filepath.Join(root, "objects")
	info, err := os.Lstat(objects)
	if os.IsNotExist(err) {
		return nil
	}
	if err != nil || !info.IsDir() || reparse(info) {
		return errors.New("unsafe checkpoint object store")
	}
	prefixes, err := os.ReadDir(objects)
	if err != nil {
		return err
	}
	for _, prefix := range prefixes {
		if !prefix.IsDir() || len(prefix.Name()) != 2 {
			continue
		}
		path := filepath.Join(objects, prefix.Name())
		info, err := os.Lstat(path)
		if err != nil || !info.IsDir() || reparse(info) {
			return errors.New("unsafe checkpoint object prefix")
		}
		entries, err := os.ReadDir(path)
		if err != nil {
			return err
		}
		for _, entry := range entries {
			id := entry.Name()
			if validBlockID(id) && id[:2] == prefix.Name() {
				if err := visit(id, blockPath(root, id)); err != nil {
					return err
				}
			}
		}
	}
	return nil
}

func knownBackupBlocks(ctx context.Context, root string) (string, error) {
	var list strings.Builder
	err := backupBlocks(root, func(id, path string) error {
		if err := ctx.Err(); err != nil {
			return err
		}
		if list.Len() < 410000*65 {
			data, err := readBackupFile(path, checkpointBlockBytes)
			if err == nil && len(data) != 0 && digestBlock(data) == id {
				list.WriteString(id + "\n")
			}
		}
		return nil
	})
	return list.String(), err
}

func receiveIncrementalCheckpoint(ctx context.Context, stream io.Reader, root, staging string) error {
	archive := tar.NewReader(backupReader{ctx, stream})
	manifest := false
	var bytesReceived int64
	for count := 0; ; count++ {
		header, err := archive.Next()
		if err == io.EOF && manifest {
			return nil
		}
		if err != nil || manifest || count > 205121 || header.Typeflag != tar.TypeReg || header.Size <= 0 {
			return errors.New("invalid incremental checkpoint archive")
		}
		if header.Name == incrementalManifestName {
			if header.Size > checkpointManifestBytes {
				return errors.New("incremental checkpoint manifest exceeds size limit")
			}
			data, err := io.ReadAll(archive)
			if err != nil {
				return err
			}
			if err := saveBytes(filepath.Join(staging, incrementalManifestName), data); err != nil {
				return err
			}
			manifest = true
			continue
		}
		id := strings.TrimPrefix(header.Name, "blocks/")
		bytesReceived += header.Size
		if id == header.Name || !validBlockID(id) || header.Size > checkpointBlockBytes || bytesReceived > 20*1024*1024*1024 {
			return errors.New("invalid incremental checkpoint block")
		}
		data, err := io.ReadAll(archive)
		if err != nil || digestBlock(data) != id {
			return errors.New("invalid incremental checkpoint block checksum")
		}
		path := blockPath(root, id)
		if old, err := readBackupFile(path, checkpointBlockBytes); err == nil && bytes.Equal(old, data) {
			continue
		}
		if info, err := os.Lstat(path); err == nil && !info.Mode().IsRegular() {
			return errors.New("unsafe checkpoint block destination")
		}
		if err := mkdirBackupPrefix(root, id[:2]); err != nil {
			return err
		}
		available, err := freeBytes(root)
		if err != nil {
			return err
		}
		if available < uint64(len(data))+256*1024*1024 {
			return errors.New("insufficient free disk space for new checkpoint blocks")
		}
		if err := saveBytes(path, data); err != nil {
			return err
		}
	}
}

func ensureBackupDirectory(path string) error {
	info, err := os.Lstat(path)
	if os.IsNotExist(err) {
		if err := os.Mkdir(path, 0700); err != nil {
			return err
		}
		return syncDirectory(filepath.Dir(path))
	}
	if err != nil || !info.IsDir() || reparse(info) {
		return errors.New("unsafe checkpoint directory")
	}
	return nil
}

func mkdirBackupPrefix(root, prefix string) error {
	objects := filepath.Join(root, "objects")
	if err := ensureBackupDirectory(objects); err != nil {
		return err
	}
	return ensureBackupDirectory(filepath.Join(objects, prefix))
}

func loadIncrementalCheckpoint(path string) (incrementalCheckpoint, error) {
	var plan incrementalCheckpoint
	raw, err := readBackupFile(filepath.Join(path, incrementalManifestName), checkpointManifestBytes)
	if err != nil {
		return plan, err
	}
	err = json.Unmarshal(raw, &plan)
	m := plan.Checkpoint
	if err != nil || plan.Schema != 2 || m.Schema != 1 || m.Product != "0.1.0" || m.Generation == "" ||
		m.Profile == "" || len(m.Files) > 200000 || len(plan.Blocks) != len(m.Files) {
		return plan, errors.New("incompatible incremental checkpoint manifest")
	}
	legacyManifest, err := json.Marshal(m)
	if err != nil || len(legacyManifest) > 16*1024*1024 {
		return plan, errors.New("checkpoint cannot be reconstructed within the restore manifest limit")
	}
	var total int64
	for name, file := range m.Files {
		blocks, ok := plan.Blocks[name]
		if !ok || !checkpointPath(name) || !allowedCheckpoint(name) || !validBlockID(file.SHA) ||
			file.Size < 0 || file.Size > 20*1024*1024*1024 || int64(len(blocks)) != (file.Size+checkpointBlockBytes-1)/checkpointBlockBytes {
			return plan, errors.New("invalid incremental checkpoint file")
		}
		total += file.Size
		if total > 20*1024*1024*1024 {
			return plan, errors.New("incremental checkpoint exceeds byte limit")
		}
		for _, id := range blocks {
			if !validBlockID(id) {
				return plan, errors.New("invalid checkpoint block identity")
			}
		}
	}
	snapshot, ok := m.Files["runtime-state/snapshot.json"]
	if !ok || snapshot.Size > 16*1024*1024 {
		return plan, errors.New("incremental checkpoint missing bounded active snapshot")
	}
	return plan, nil
}

func (plan incrementalCheckpoint) copyFile(ctx context.Context, root, name string, output io.Writer) error {
	file := plan.Checkpoint.Files[name]
	digest := sha256.New()
	remaining := file.Size
	for _, id := range plan.Blocks[name] {
		if err := ctx.Err(); err != nil {
			return err
		}
		data, err := readBackupFile(blockPath(root, id), checkpointBlockBytes)
		size := min(remaining, checkpointBlockBytes)
		if err != nil || int64(len(data)) != size || digestBlock(data) != id {
			return errors.New("missing or corrupt checkpoint block")
		}
		digest.Write(data)
		written, err := output.Write(data)
		if err != nil {
			return err
		}
		if written != len(data) {
			return io.ErrShortWrite
		}
		remaining -= size
	}
	if remaining != 0 || hex.EncodeToString(digest.Sum(nil)) != file.SHA {
		return errors.New("incremental checkpoint file checksum mismatch")
	}
	return nil
}

func (plan incrementalCheckpoint) verify(ctx context.Context, root string) error {
	const bundle = "runtime-state/snapshot.json"
	var snapshot bytes.Buffer
	for name := range plan.Checkpoint.Files {
		output := io.Discard
		if name == bundle {
			output = &snapshot
		}
		if err := plan.copyFile(ctx, root, name, output); err != nil {
			return err
		}
	}
	return verifyBackupBundle(snapshot.Bytes(), plan.Checkpoint)
}

func (plan incrementalCheckpoint) writeTar(ctx context.Context, root string, archive *tar.Writer) error {
	names := make([]string, 0, len(plan.Checkpoint.Files))
	for name := range plan.Checkpoint.Files {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		if err := archive.WriteHeader(&tar.Header{Name: name, Mode: 0600, Size: plan.Checkpoint.Files[name].Size}); err != nil {
			return err
		}
		if err := plan.copyFile(ctx, root, name, archive); err != nil {
			return err
		}
	}
	data, err := json.Marshal(plan.Checkpoint)
	if err != nil || len(data) > 16*1024*1024 {
		return errors.New("reconstructed checkpoint manifest exceeds size limit")
	}
	if err := archive.WriteHeader(&tar.Header{Name: "checkpoint-manifest.json", Mode: 0600, Size: int64(len(data))}); err != nil {
		return err
	}
	_, err = archive.Write(data)
	return err
}

func pruneIncrementalCheckpoints(ctx context.Context, root, newest string, retention int) error {
	generations := filepath.Join(root, "generations")
	entries, err := os.ReadDir(generations)
	if err != nil {
		return err
	}
	plans := map[string]incrementalCheckpoint{}
	keep := []string{newest}
	for _, entry := range entries {
		if !entry.IsDir() || strings.HasPrefix(entry.Name(), ".") {
			continue
		}
		path := filepath.Join(generations, entry.Name())
		plan, err := loadIncrementalCheckpoint(path)
		if err != nil {
			return err // Do not collect blocks with unknown ownership.
		}
		plans[path] = plan
		if path != newest {
			keep = append(keep, path)
		}
	}
	sort.Sort(sort.Reverse(sort.StringSlice(keep[1:])))
	referenced := map[string]bool{}
	var occupied int64
	for index, path := range keep {
		if err := ctx.Err(); err != nil {
			return err
		}
		plan := plans[path]
		added := map[string]bool{}
		var required int64
		if index < retention {
			for name, blocks := range plan.Blocks {
				for offset, id := range blocks {
					if !referenced[id] && !added[id] {
						added[id] = true
						required += min(plan.Checkpoint.Files[name].Size-int64(offset)*checkpointBlockBytes, checkpointBlockBytes)
					}
				}
			}
		}
		if index >= retention || occupied+required > 40*1024*1024*1024 {
			if err := os.RemoveAll(path); err != nil {
				return err
			}
			continue
		}
		for id := range added {
			referenced[id] = true
		}
		occupied += required
	}
	if err := syncDirectory(generations); err != nil {
		return err
	}
	return backupBlocks(root, func(id, path string) error {
		if err := ctx.Err(); err != nil {
			return err
		}
		if !referenced[id] {
			return os.Remove(path)
		}
		return nil
	})
}
