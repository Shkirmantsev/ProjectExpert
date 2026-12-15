## ADDED Requirements

### Requirement: Show the effective document workers separately from Auto

The UI SHALL report Multi-device with the effective worker names when at
least two compatible document workers complete independent batches. The
request selector SHALL continue to show Auto when that policy is requested.
The primary execution label SHALL remain available for queries and media.

#### Scenario: Parallel document workers and primary search

Given Auto has qualified CPU, CUDA and Vulkan document workers
When all three complete independent batches in an indexing job
Then the UI shows Multi-device with CPU, CUDA and Vulkan
And the selected request remains Auto

#### Scenario: One remaining route

Given a document worker outage leaves one effective route
When the status is reported
Then the UI shows the primary execution mode and document fallback detail
