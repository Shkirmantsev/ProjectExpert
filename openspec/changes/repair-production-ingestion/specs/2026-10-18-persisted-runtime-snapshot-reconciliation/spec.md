## ADDED Requirements

### Requirement: failed candidate suspension
The monitor MUST suspend identical typed permanent or configuration failures across restart and permit explicit retry or changed input. Typed transient failures MUST use bounded delayed retries. Last-good published state MUST be retained.

#### Scenario: repeated bad encoding
- **WHEN** complete ingestion fails with unchanged source errors
- **THEN** subsequent automatic polling does not schedule the same failure repeatedly
- **AND** an explicit Reindex permits one further attempt

### Requirement: Pin read views to one published generation

Retrieval, graph and source views MUST be published in one immutable generation
handle. Same-checkout search and task context may read the prior generation if
its retrieval policy is current. The response MUST include the serving identity
and stale status. Writes and explicit-version reads remain gated during refresh.

#### Scenario: A reader overlaps a generation swap
- **WHEN** a refresh publishes while a request reads the old generation
- **THEN** that request uses the old handle throughout and reports it as stale
- **AND** a checkout or policy change invalidates that stale read

### Requirement: Coalesce automatic working-tree refresh

Automatic monitoring MUST debounce working-tree edits with a configurable quiet
window and a bounded maximum delay. Initial indexing, ref changes, and explicit
reindexing MUST bypass the debounce.

#### Scenario: Several edits arrive before the quiet window ends
- **WHEN** repeated same-branch edits arrive within a debounce period
- **THEN** the monitor schedules one refresh of the latest observed input

### Requirement: Incremental managed checkpoint transfer

The backup service MUST store and transfer only missing verified content blocks
after the first checkpoint. It MUST publish a generation only after every
reference and the active runtime bundle have been validated. Restore MUST accept
both the new manifest and existing v1 directory checkpoints.

#### Scenario: An edit changes one block of a checkpointed database
- **WHEN** a managed backup runs after the edit
- **THEN** unchanged blocks are reused and the changed block is transferred
- **AND** an interrupted transfer leaves the prior generation restorable
