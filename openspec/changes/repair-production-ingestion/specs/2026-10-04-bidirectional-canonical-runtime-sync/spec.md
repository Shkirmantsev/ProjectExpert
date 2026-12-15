## ADDED Requirements

### Requirement: Reuse installed objects in portable Git proposals

The exporter MUST stage only missing or changed immutable objects while
retaining the portable v2 interchange format. Publication MUST verify proposed
and reused bytes, preserve the current root until its replacement is complete,
and retire only obsolete generated files with verified previous ownership.
Previously protected data and unowned files remain subject to existing audits.

#### Scenario: An indexed source changes after a portable export
- **WHEN** an operator prepares and approves a new export
- **THEN** unchanged objects are reused and the new root is verified before replacement
- **AND** obsolete objects from the previous verified root can be retired after replacement

#### Scenario: Replacement is interrupted
- **WHEN** installing the new root fails
- **THEN** every object referenced by the previous root remains readable
