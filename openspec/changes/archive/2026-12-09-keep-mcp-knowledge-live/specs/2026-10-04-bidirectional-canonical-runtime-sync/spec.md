## ADDED Requirements

### Requirement: Explicit Git restore performs no source or embedding work

The explicit administrative Restore operation SHALL restore only a complete
compatible portable snapshot using existing data. The operation SHALL NOT
schedule parsing, OCR, embedding, or managed inference calibration. If
coverage is missing, it SHALL return `requires-reindex` and preserve the
previously published generation. Normal startup and incremental updates
MAY serve compatible imported evidence while computing the missing inputs.

#### Scenario: Operator restores a snapshot missing vectors

- **WHEN** the administrator requests explicit Restore
- **THEN** the result indicates the need for a separate update and creates no new embeddings
