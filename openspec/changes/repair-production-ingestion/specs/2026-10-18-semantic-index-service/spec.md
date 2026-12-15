## ADDED Requirements

### Requirement: Warm document vectors while parsing sources

The resumable production indexer MUST be able to persist compatible vectors
from durably parsed regular sources before parsing completes. The pending
work MUST be bounded. Only the finalized candidate may mutate its dense
generation and enter publication.

#### Scenario: A late source is still being parsed
- **WHEN** a compatible plain text projection is already committed
- **THEN** its durable vector can be computed without changing the dense index
- **AND** its identity and the final candidate generation match serial indexing

### Requirement: Schedule media without fragmenting text batches

The embedding adapter MUST keep independent text and media scheduling while
returning vectors in original input order. The indexer MUST schedule media
across a mixed corpus and expose separate processing progress for each lane.

#### Scenario: A mixed indexing job contains text and images
- **WHEN** the server supports both modalities
- **THEN** image requests do not flush partially packed text batches
- **AND** the candidate retains the same canonical chunk ordering
