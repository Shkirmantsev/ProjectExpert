## ADDED Requirements

### Requirement: reviewed legacy source decoding
The platform MUST decode Java, SQL and plain text using strict Unicode precedence and reviewed repository-relative legacy fallback rules, without modifying source bytes or guessing language encodings. Conflicting matching rules MUST be rejected.

#### Scenario: multilingual legacy source
- **WHEN** an operator configures a compatible CP1252, CP1251 or Japanese legacy rule
- **THEN** source text is decoded losslessly and records contain decoding provenance
- **AND** original file bytes remain unchanged

#### Scenario: independent compatibility
- **WHEN** a fallback rule changes for one source
- **THEN** its pipeline identity changes and unrelated sources retain compatible cache keys
- **AND** portable imports cannot silently reuse the incompatible source

### Requirement: Empty image input is a terminal source outcome

An empty supported image SHALL be recorded as an invalid media source before projection or embedding. Strict completeness SHALL reject the incomplete candidate. Permissive completeness SHALL report the skipped source and allow remaining valid sources to publish. The source SHALL NOT have a fabricated media vector and SHALL be reconsidered when its bytes change.

#### Scenario: A repository contains a zero-byte image

- **WHEN** the image is discovered with otherwise valid project sources
- **THEN** it SHALL be classified as invalid media before embedding
- **AND** permissive indexing SHALL publish with the skipped source recorded

### Requirement: Invalid nonempty media is isolated before image inference

Image container validation SHALL identify unsupported encodings, corrupt or truncated image data before sending a document embedding request. The source failure SHALL be reported without inventing image evidence. A failed runtime request SHALL retain its infrastructure error semantics.

#### Scenario: An image queue contains a corrupt file next to a valid image

- **WHEN** image bytes do not pass validation
- **THEN** the corrupt file SHALL be recorded as invalid media
- **AND** permissive completeness SHALL still allow the valid image and text to publish

### Requirement: Isolate definitive embedding input rejections

The server MUST split a batch on a classified input failure within a bounded
budget. Permissive mode excludes each rejected source from retrieval and export
coverage. Strict mode blocks the candidate. A server outage MUST remain a
candidate failure subject to the existing transient retry policy.

#### Scenario: An otherwise valid image is rejected by the model runtime
- **WHEN** image inference rejects one source inside a mixed indexing batch
- **THEN** successful neighboring vectors remain reusable
- **AND** permissive publication excludes the failed source and records the cause

### Requirement: Concurrent document parsing uses bounded admission

When parallel parsing is enabled and CPU capacity allows it, the resumable
indexer MUST admit isolated PDF workers and regular parsers concurrently.
The groups MUST share a CPU token pool and stop scheduling after a fatal result.
Report order MUST match source order.

#### Scenario: PDF and Markdown enter a parallel candidate
- **WHEN** both groups are eligible and a CPU slot is available for each
- **THEN** the regular parser can finish while the PDF worker is active
- **AND** a fatal error cancels pending work in both groups
