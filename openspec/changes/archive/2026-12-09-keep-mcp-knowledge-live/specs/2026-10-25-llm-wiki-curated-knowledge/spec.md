## ADDED Requirements

### Requirement: Curated MCP writes queue live retrieval refresh

A durable write in a monitored deployment SHALL request a local incremental refresh. The response SHALL distinguish storage and queued indexing. A dry run or revision conflict SHALL NOT request refresh.

#### Scenario: New Wiki page during an agent session

- **WHEN** the caller stores a valid curated page
- **THEN** it is immediately readable in the Wiki and becomes searchable through the next incremental generation without restarting the server
