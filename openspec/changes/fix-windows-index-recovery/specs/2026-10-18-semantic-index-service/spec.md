## ADDED Requirements

### Requirement: Recoverable dependency outage

The indexer SHALL distinguish dependency outages from source failures, retain completed work and preserve existing publication policy.

#### Scenario: No compatible endpoint

- **WHEN** an embedding endpoint remains unreachable through the retry limit even in permissive ingestion mode
- **THEN** publication stays blocked with an endpoint reason and no synthetic failed file

#### Scenario: Recovery

- **WHEN** a compatible route recovers for a suspended job with unchanged inputs
- **THEN** one resumed job reuses valid checkpoints and retries only unfinished work

### Requirement: Restore coordination

Explicit restore SHALL serialize with publication and expose its wait, cancellation and compatibility outcome.

#### Scenario: Restore during refresh

- **WHEN** restore is requested while a builder is active
- **THEN** the request visibly waits and confirmed cancellation yields at a safe boundary before restore can publish

#### Scenario: Cold compatible cache

- **WHEN** a valid complete portable snapshot matches the checkout and profile on an empty runtime
- **THEN** restore precedes rebuilding and performs zero new embeddings

#### Scenario: Unexpected dimensions

- **WHEN** saved vectors disagree with the required profile
- **THEN** restore identifies incompatibility and leaves the active generation intact


#### Scenario: Restore escalation

- **WHEN** a confirmed interrupt arrives for a target with a queued or running restore
- **THEN** the same job ID is returned and the refresh yields between batches without incrementing source failure attempts

### Requirement: Mixed document dispatch

The indexer SHALL preserve request order and media ownership while routing eligible text through the qualified pool.

#### Scenario: Interleaved document inputs

- **WHEN** a qualified document window contains both media and text
- **THEN** media uses the primary, text uses qualified routes and completed text input counts identify the actual serving backends
