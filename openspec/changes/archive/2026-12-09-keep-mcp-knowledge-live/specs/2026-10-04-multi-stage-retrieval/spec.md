## ADDED Requirements

### Requirement: Failed graph evidence is visible

Graph and hierarchy failures SHALL be reported on their stage reports and on
an explicitly requested trace. Retrieval SHALL retain the eligible direct hits
when optional graph evidence fails. Diagnostics SHALL omit exception payloads.

#### Scenario: Graph adapter cannot read a shard

- **WHEN** graph expansion fails with a read error
- **THEN** eligible direct hits remain available and the graph stage reports its failure
