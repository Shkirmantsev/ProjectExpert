## ADDED Requirements

### Requirement: Bounded parse progress

Ingestion SHALL expose admission constraints, preserve source accounting and bound concurrent work by the available budget.

#### Scenario: Unknown memory

- **WHEN** an unknown-cost source arrives among estimated text jobs
- **THEN** exclusive admission remains safe and the wait reason and duration are observable

#### Scenario: Worker crash

- **WHEN** a Java subprocess exits abnormally and degraded text is permitted
- **THEN** one degraded outcome retains source identity and exit classification while other sources continue


### Requirement: Bounded completion order and PDF converter reuse

The ingestion scheduler SHALL release reservations for completed regular
sources within a bounded reorder window and return reports in source order.
Unknown and oversized sources SHALL retain exclusive admission. An opt-in
PDF worker MAY reuse its isolated converter for a second source. Each source
still uses a separate spool and independently verified commit.

#### Scenario: A slow source finishes after a later source

- **WHEN** a worker completes a later source while the first source is still running
- **THEN** capacity becomes available for further admitted work within the reorder window and final reports retain input order

#### Scenario: The second PDF exits abnormally

- **WHEN** a reused worker crashes after the first PDF was committed
- **THEN** the first PDF stays committed and the second PDF is reported as an unfinished source without publishing its partial spool
