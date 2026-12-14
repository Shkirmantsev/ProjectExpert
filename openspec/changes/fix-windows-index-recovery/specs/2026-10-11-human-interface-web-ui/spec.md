## ADDED Requirements

### Requirement: Explain Windows indexing state

Existing authorized status views SHALL distinguish requested and effective routes, stage constraints, restore decisions and dependency failures without exposing sensitive data.

#### Scenario: Endpoint unavailable

- **WHEN** the primary refuses an image request after reboot
- **THEN** the operator sees operation, route alias, error class, retry schedule or repair action and accurate file counts

#### Scenario: Waiting for restore

- **WHEN** a restore request is queued behind indexing
- **THEN** the operator sees the owning stage and a safe next action

#### Scenario: Limited throughput

- **WHEN** media is served only by the primary while document workers are idle
- **THEN** the view identifies primary-only routing and separates eligible workers from those completing work
