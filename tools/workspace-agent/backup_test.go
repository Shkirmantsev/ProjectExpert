package main

import (
	"archive/tar"
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func testCheckpoint(t *testing.T, files map[string][]byte) string {
	t.Helper()
	root := t.TempDir()
	m := Checkpoint{Schema: 1, Product: "0.1.0", Generation: "gen", Profile: "profile", Files: map[string]File{}}
	for name, data := range files {
		path := filepath.Join(root, filepath.FromSlash(name))
		os.MkdirAll(filepath.Dir(path), 0700)
		os.WriteFile(path, data, 0600)
		h := sha256.Sum256(data)
		m.Files[name] = File{Size: int64(len(data)), SHA: hex.EncodeToString(h[:])}
	}
	data, _ := json.Marshal(m)
	os.WriteFile(filepath.Join(root, "checkpoint-manifest.json"), data, 0600)
	return root
}
func TestBackupRequiresActualGenerationAndNoCredentials(t *testing.T) {
	for _, files := range []map[string][]byte{{}, {"settings.json": []byte(`{"api_key":"secret"}`)}, {".env": []byte("key")}, {"runtime-state/snapshot.json": []byte(`{"active":{"active_index_generation":"other","embedding_profile_identity":"profile"}}`)}} {
		root := testCheckpoint(t, files)
		if _, err := verifyBackup(root); err == nil {
			t.Fatal("accepted unusable/sensitive snapshot")
		}
	}
	root := testCheckpoint(t, map[string][]byte{"runtime-state/snapshot.json": []byte(`{"active":{"active_index_generation":"gen","embedding_profile_identity":"profile"}}`), "embeddings.sqlite": []byte("vector")})
	if _, err := verifyBackup(root); err != nil {
		t.Fatal(err)
	}
	os.WriteFile(filepath.Join(root, "extra"), []byte("unlisted"), 0600)
	if _, err := verifyBackup(root); err == nil {
		t.Fatal("accepted unlisted")
	}
}
func TestBackupArchiveRejectsTraversalAndLinks(t *testing.T) {
	for _, name := range []string{"../outside", "/outside", "a/../b", "a\\b"} {
		var stream bytes.Buffer
		tw := tar.NewWriter(&stream)
		tw.WriteHeader(&tar.Header{Name: name, Mode: 0600, Size: 1})
		tw.Write([]byte("x"))
		tw.Close()
		if err := extractBackup(&stream, t.TempDir()); err == nil {
			t.Fatal("accepted", name)
		}
	}
}
func TestSourceOpenRejectsSymlinkParents(t *testing.T) {
	root := t.TempDir()
	outside := t.TempDir()
	os.WriteFile(filepath.Join(outside, "private"), []byte("secret"), 0600)
	if err := os.Symlink(outside, filepath.Join(root, "linked")); err != nil {
		t.Skip(err)
	}
	if f, err := openSource(filepath.Join(root, "linked", "private")); err == nil {
		f.Close()
		t.Fatal("followed parent link")
	}
}

func TestWindowsCRLFImageConfiguration(t *testing.T) {
	t.Setenv("PI_IMAGE", "")
	kit := t.TempDir()
	os.WriteFile(filepath.Join(kit, "deployment.env"), []byte("# comment\r\nPI_IMAGE=\"projectexpert:fixture\"\r\n"), 0600)
	if image := configuredImage(kit); image != "projectexpert:fixture" {
		t.Fatal(image)
	}
	t.Setenv("PI_IMAGE", "override:exact")
	if configuredImage(kit) != "override:exact" {
		t.Fatal("environment precedence")
	}
}

func TestBackupIncludesResumableIndexingState(t *testing.T) {
	if !allowedCheckpoint("indexing-state.sqlite") {
		t.Fatal("resumable indexing state was excluded")
	}
	for _, name := range []string{"indexing-state.sqlite-wal", "indexing-state.sqlite-shm", "indexing.lock", "restore-in-progress.json"} {
		if allowedCheckpoint(name) {
			t.Fatal("accepted uncheckpointed sidecar or recovery marker", name)
		}
	}
	root := testCheckpoint(t, map[string][]byte{
		"runtime-state/snapshot.json": []byte(`{"active":{"active_index_generation":"gen","embedding_profile_identity":"profile"}}`),
		"indexing-state.sqlite":       []byte("standalone SQLite checkpoint verified in Python"),
	})
	manifest, err := verifyBackup(root)
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := manifest.Files["indexing-state.sqlite"]; !ok {
		t.Fatal("resumable state missing from verified backup")
	}
}

func TestFirstStartImageFromVerifiedRelease(t *testing.T) {
	t.Setenv("PI_IMAGE", "")
	kit := t.TempDir()
	digest := strings.Repeat("a", 64)
	image := "ghcr.io/shkirmantsev/project-intelligence@sha256:" + digest
	raw := `{"schema_version":1,"release_status":"verified","application_image":"` + image + `"}`
	os.WriteFile(filepath.Join(kit, "asset-release.json"), []byte(raw), 0600)
	if got := configuredImage(kit); got != image {
		t.Fatalf("fresh kit image = %q", got)
	}
	for _, raw := range []string{
		`{"schema_version":1,"release_status":"blocked","application_image":"` + image + `"}`,
		`{"schema_version":1,"release_status":"verified","application_image":"ghcr.io/shkirmantsev/project-intelligence:latest"}`,
		`{"schema_version":1,"release_status":"verified","application_image":"evil.example/app@sha256:` + digest + `"}`,
		`{`,
	} {
		os.WriteFile(filepath.Join(kit, "asset-release.json"), []byte(raw), 0600)
		if got := configuredImage(kit); got != "" {
			t.Fatalf("accepted invalid release: %q", got)
		}
	}
	os.WriteFile(filepath.Join(kit, "deployment.env"), []byte("PI_IMAGE=custom:operator\r\n"), 0600)
	if got := configuredImage(kit); got != "custom:operator" {
		t.Fatal("lost explicit kit override")
	}
}

func TestScheduledBackupSkipsRecentAndUnchangedAfterRestart(t *testing.T) {
	kit := t.TempDir()
	t.Setenv("PI_RUNTIME_BACKUP", "")
	t.Setenv("PI_RUNTIME_BACKUP_INTERVAL_MINUTES", "1440")
	now := time.Date(2026, 12, 5, 12, 0, 0, 0, time.UTC)
	previous := filepath.Join(kit, "verified-backup")
	if err := os.Mkdir(previous, 0700); err != nil {
		t.Fatal(err)
	}
	if err := save(filepath.Join(kit, "workspace-backup-status.json"), map[string]any{
		"generation": "previous", "last_backup": now, "path": previous,
	}); err != nil {
		t.Fatal(err)
	}
	probes, writes := 0, 0
	generation := "previous"
	read := func(context.Context) (string, error) { probes++; return generation, nil }
	write := func(context.Context) error { writes++; return nil }
	var schedule backupSchedule
	if err := schedule.run(context.Background(), kit, now.Add(time.Hour), read, write); err != nil {
		t.Fatal(err)
	}
	if probes != 0 || writes != 0 {
		t.Fatalf("recent backup: probes=%d writes=%d", probes, writes)
	}
	due := now.Add(24 * time.Hour)
	for _, stamp := range []time.Time{due, due.Add(5 * time.Second)} {
		if err := schedule.run(context.Background(), kit, stamp, read, write); err != nil {
			t.Fatal(err)
		}
	}
	if probes != 1 || writes != 0 {
		t.Fatalf("unchanged generation: probes=%d writes=%d", probes, writes)
	}
	generation = "next"
	if err := schedule.run(context.Background(), kit, due.Add(5*time.Minute), read, write); err != nil {
		t.Fatal(err)
	}
	if probes != 2 || writes != 1 {
		t.Fatalf("changed generation: probes=%d writes=%d", probes, writes)
	}
}

func TestBackupPreflightUsesLastVerifiedSize(t *testing.T) {
	root, kit := t.TempDir(), t.TempDir()
	path := filepath.Join(kit, "workspace-backup-status.json")
	if err := save(path, map[string]int64{"size_bytes": 4 * 1024 * 1024 * 1024}); err != nil {
		t.Fatal(err)
	}
	if err := checkBackupSpace(root, kit, func(string) (uint64, error) { return 4 * 1024 * 1024 * 1024, nil }); err == nil {
		t.Fatal("backup admitted without its safety reserve")
	}
	if err := checkBackupSpace(root, kit, func(string) (uint64, error) { return 5 * 1024 * 1024 * 1024, nil }); err != nil {
		t.Fatal(err)
	}
}
