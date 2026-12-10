## ADDED Requirements

### Requirement: Managed parallel document embedding

When the managed GGUF deployment uses Auto, it SHALL support independent CPU,
CUDA and Vulkan document workers where the platform verifies distinct supported
devices and compatible embedding results. The pool SHALL require repeated
document-throughput evidence above the fastest single participating route.
Unavailable or unqualified workers SHALL leave the primary runtime usable.

#### Scenario: Qualified workers index new text

Given three healthy compatible routes with throughput and quality evidence
When the indexer processes sufficient uncached text
Then independent text batches may run simultaneously on the CPU, discrete GPU and iGPU
And valid cached vectors remain reusable under the same embedding profile
And media and search queries use the primary route
And the UI identifies the participating backends separately from requested Auto

#### Scenario: An optional endpoint fails during indexing

Given an active document worker pool and an available primary route
When an optional worker fails to complete a batch
Then only unfinished work is reassigned
And the previous published generation remains available under its existing readiness policy

#### Scenario: Restore does not qualify hardware

Given a managed deployment with optional document workers
When strict restore runs or a refresh contains no document cache misses
Then document-pool qualification generates no vectors
