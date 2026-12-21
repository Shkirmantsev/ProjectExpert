## ADDED Requirements

### Requirement: Operator source masks and resource admission

Production indexing SHALL exclude log files by default and apply local administrator source masks consistently to discovery and refresh detection. The ingest scheduler SHALL choose default concurrency based on admitted CPU and memory and reuse unchanged source outputs.

#### Scenario: An excluded log changes
- **WHEN** a background process updates a file matched by the source exclusion policy
- **THEN** the file is absent from index inputs and its content change does not by itself trigger a new index candidate
