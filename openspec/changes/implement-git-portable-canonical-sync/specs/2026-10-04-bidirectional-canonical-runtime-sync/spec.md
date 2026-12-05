## ADDED Requirements

### Requirement: Production portable snapshots
The system SHALL stage deterministic, bounded textual snapshots of the published
resumable generation, exclude restricted source derivatives, and publish only
through the trusted materialisation boundary. Publication SHALL preserve Wiki,
v1 data and the previous valid root on failure and SHALL NOT run Git mutations.

#### Scenario: Cross-machine reuse
- **WHEN** a committed v2 snapshot is checked out in a different repository path
- **THEN** matching source bytes, policy and portable pipeline identity seed the
  actual resumable cache before parsing and only current source membership serves.

#### Scenario: Exact optional vectors
- **WHEN** approved textual vectors match the active embedding profile
- **THEN** float32 bytes roundtrip and unchanged document embeddings are reused.

#### Scenario: Invalid snapshot
- **WHEN** a declared file, checksum, record, membership or path is invalid
- **THEN** verification fails before source import or query publication.

#### Scenario: Repeat export
- **WHEN** the published eligible generation is unchanged
- **THEN** export produces identical bytes, no rewritten canonical files and no
  generated source admissions.

### Requirement: Browser publication validates the reviewed proposal without rescanning in the request

A browser submission SHALL bind the queued job to the reviewed staging and snapshot identifiers using bounded private proposal metadata. The publication worker SHALL verify the complete staged snapshot and the installed immutable files before changing the Git root. A changed proposal, stale generation, policy change, or invalid approval SHALL leave the previous root intact.

#### Scenario: An administrator submits a large reviewed proposal

- **WHEN** an administrator requests publication of the staging and snapshot identifiers shown in the preview
- **THEN** the browser request SHALL return an accepted job without scanning the staged shards
- **AND** the worker SHALL use one semantic verification of the staged snapshot and verify installed file hashes before installing the root

#### Scenario: The proposal or staged bytes changed after review

- **WHEN** the worker sees different reviewed identifiers or the staged files fail verification
- **THEN** the worker SHALL fail the job without replacing the root

### Requirement: Portable capacity and publication approval have bounded operator settings

The production snapshot writer, verifier and retained-file audit SHALL enforce the same configured total byte and file limits. The default total is 2048 MiB and the operator MAY set a total up to 8192 MiB. This SHALL NOT change the per-file bounds.

Operator-issued manual and explicitly enabled automatic Git publication grants SHALL default to 86400 seconds and support a shorter positive configured limit. Authorization SHALL expire at the expiry instant. Other operations SHALL keep their existing approval lifetime.

#### Scenario: An operator chooses a larger portable budget

- **WHEN** an operator selects a supported larger byte budget
- **THEN** staging, verification and the audit SHALL use it without increasing the per-file limit

#### Scenario: Manual publication takes longer than five minutes

- **WHEN** a publication authorized with the default publication grant takes 750 seconds
- **THEN** the grant SHALL still be valid if its scope and policy remain valid

### Requirement: Failed staging leaves no new review proposal

A handled staging failure SHALL remove its own incomplete private output while preserving other proposals and the current Git root.

#### Scenario: An export exceeds capacity during staging

- **WHEN** a private staging job fails after creating its output directory
- **THEN** the incomplete proposal SHALL be removed
- **AND** an earlier reviewable proposal SHALL remain available

### Requirement: Warm indexing reuses verified portable admissions

An ordinary refresh with compatible local source and vector records SHALL reuse a bounded private verification receipt for the same portable snapshot after verifying all referenced bytes. It SHALL preserve checked contexts subject to current policy. An explicit restore, missing required local record, changed snapshot or failed integrity check SHALL use the normal verification path or reject the snapshot.

#### Scenario: An ordinary working-tree edit after a full import

- **WHEN** a previously verified snapshot is unchanged and the refresh has compatible local records for its unchanged content
- **THEN** the refresh SHALL reuse its portable admissions without rebuilding the complete SQLite verification spool
- **AND** changed checked-out bytes SHALL still be detected even when the root manifest did not change

### Requirement: Permissive Git export reports source coverage

When incomplete indexing is explicitly permitted, an otherwise eligible published generation with isolated skipped sources MAY be exported. The snapshot SHALL record the published source coverage. Strict mode SHALL continue to reject a partial generation. Existing policy filtering and signed publication SHALL apply.

#### Scenario: An eligible published generation skipped an invalid input

- **WHEN** an administrator with an active approval exports in permissive mode
- **THEN** only successfully indexed, shareable records are exported
- **AND** the manifest identifies the eligible, indexed and skipped counts
