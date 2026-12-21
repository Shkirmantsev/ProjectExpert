## ADDED Requirements

### Requirement: Reconcile Windows activation

The launcher SHALL advertise only verified routes, preserve potentially referenced workers while deployment state is unknown and reconcile before reuse.

#### Scenario: Partial start

- **WHEN** Docker times out after creating a production container
- **THEN** startup reports pending reconciliation and preserves candidate ownership until inspection proves detachment or successful activation

#### Scenario: Optional CPU unavailable

- **WHEN** the optional CPU worker stays Created or fails application-side reachability
- **THEN** the active plan excludes it and a verified primary stays usable

#### Scenario: Reboot with stale plan

- **WHEN** a running deployment references an absent native primary
- **THEN** the next managed start revalidates and repairs the route or reports a specific blocked reason without silently changing a strict selection

#### Scenario: First container CUDA activation fails

- **WHEN** a non-strict first start cannot activate container CUDA and Docker state is known
- **THEN** the launcher attempts CPU once and commits only after consumer verification

#### Scenario: A replacement fails with a previous pool

- **WHEN** the previous primary and optional workers remain reachable
- **THEN** rollback verifies the restored routes before retiring candidate-only workers and reports the failed replacement

#### Scenario: Retry after a compensated start

- **WHEN** the previous attempt stopped its only production consumer
- **THEN** the next start excludes that stopped consumer from its running inventory

### Requirement: Safe native shutdown

The launcher SHALL require trusted executable identity and matching process creation time before termination.

#### Scenario: Unverified process

- **WHEN** a saved PID is reused or its path cannot be verified
- **THEN** the live process is untouched and independent container shutdown remains possible with a visible cleanup result

### Requirement: Independent devices and resource limits

Managed Auto SHALL evaluate markerless adapters using independent identity evidence and expose effective bounded settings.

#### Scenario: Integrated Intel

- **WHEN** a markerless Iris Xe is uniquely verified alongside CUDA MX550
- **THEN** only the independent device proceeds to compatibility and throughput qualification

#### Scenario: Ambiguous adapter

- **WHEN** a Vulkan device is software, duplicated or ambiguous
- **THEN** it is excluded with a reason

#### Scenario: Configured threads

- **WHEN** a valid pool override fits the available shared budget
- **THEN** the launched worker honors it and reports the effective value


### Requirement: Bounded native primary media concurrency

A managed native Windows primary SHALL default to one media slot. An operator
MAY opt in to two slots while keeping the context per slot and the embedding
profile unchanged. Media and queries continue to use the primary route.

#### Scenario: Explicit two-slot experiment

- **WHEN** a managed native primary is started with two requested slots and passes route verification
- **THEN** the application MAY issue at most two concurrent singleton media requests to that primary and returns vectors in their original input order

#### Scenario: Change slots on a running primary

- **WHEN** the saved native process was started with a different slot count
- **THEN** the launcher requests a managed stop before replacing it and keeps its identity intact
