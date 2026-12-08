## ADDED Requirements

### Requirement: Compatible dependency and structural graph relations

The production graph SHALL expose legacy `DEPENDSON` edges as `DEPENDS_ON`
without requiring sources to be reparsed. Default expansion SHALL include
`CONTAINS`, `EXTENDS`, `ANNOTATED_BY` and `DECLARED_BY` alongside the existing
edge families. Explicit filters SHALL continue to bound expansion by family.

#### Scenario: An existing Maven or Python dependency is indexed

- **WHEN** a caller expands a module with a legacy dependency edge
- **THEN** the edge is returned as `DEPENDS_ON`
