## ADDED Requirements

### Requirement: Pause background indexing

A local administrator SHALL be able to pause and resume background indexing using the UI or command interface. Pause SHALL preserve completed work and the last published index.

#### Scenario: Pause during indexing
- **WHEN** an administrator pauses during a refresh
- **THEN** the refresh yields at a safe checkpoint, and further automatic refreshes are suppressed until resumed
