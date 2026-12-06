## ADDED Requirements

### Requirement: generated worktree pruning
Python and Go source discovery MUST prune generated .claude/worktrees paths before descending, while preserving authored .claude commands and ordinary worktrees documentation.

#### Scenario: nested generated checkout
- **WHEN** a source tree contains a nested .claude/worktrees checkout
- **THEN** neither inventory includes its duplicate files
- **AND** no filesystem files or Git worktree metadata are deleted

### Requirement: Ordinary Git discovery respects ignored untracked paths

Git-backed discovery SHALL index tracked and non-ignored untracked supported inputs. A managed workspace receives the host Git admission decisions with its applied manifest. Explicit local inboxes SHALL retain their independent discovery policy.

#### Scenario: An ignored file is present in the checkout

- **WHEN** a supported file is ignored and untracked
- **THEN** ordinary source discovery SHALL omit it
- **AND** a tracked file matching the same ignore rule SHALL remain eligible
