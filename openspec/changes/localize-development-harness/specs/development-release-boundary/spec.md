## ADDED Requirements

### Requirement: Local development tooling remains available

The repository SHALL exclude ProjectExpert's development harness from future
Git trees while preserving the existing local workspace copies when untracking.

#### Scenario: An existing development tool is made local-only

- **WHEN** a tracked development-only tool is excluded from Git
- **THEN** its local file remains available
- **AND** Git ignores subsequent local changes to it.

### Requirement: Release artifacts remain verifiable

The repository SHALL retain product assets, OpenSpec workflows, architecture
documentation, architectural decisions and structured session history in Git.
Release checks SHALL run from a fresh checkout without local development tools.

#### Scenario: A release checkout runs its checks

- **WHEN** a clean checkout runs the release verification workflow
- **THEN** it validates OpenSpec, product tests and the release manifest
- **AND** it does not require the local development harness.
