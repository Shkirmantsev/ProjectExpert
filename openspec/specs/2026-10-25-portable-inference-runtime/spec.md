# portable-inference-runtime Specification

## Purpose

Define how the platform discovers, selects and starts the inference runtime,
and what happens when the requested accelerator is not usable. A deployment
MUST support CPU-only operation. The default policy MUST fall back to the
validated CPU profile. Windows strict accelerator startup MAY require the
explicitly requested GPU backend.

This capability covers the backend candidate order, the evidence a candidate
MUST present before it is selected, the rejection of software rasterisers, the
explicit runtime argument vector, the operator diagnostics and the degradation
matrix.

## Requirements

### Requirement: portable inference runtime policy

The platform MUST own the inference runtime policy in one place: backend
discovery, device selection, the launch flags and the degradation behaviour.
The platform MUST offer a documented command that reports the detected
hardware, the validated backends, the selected profile and the reason a
candidate was rejected, without starting the application.

The decision MUST be derived from evidence produced by the runtime itself.
The presence of a GPU vendor tool on the host MUST NOT by itself be treated
as proof that the backend is usable.

#### Scenario: CPU-only host selects the CPU profile

Given a Linux or Windows host with no supported GPU device
When the operator asks for the inference diagnostics
Then the report names the CPU profile as selected
And the report lists each rejected GPU candidate with its reason
And the report never claims GPU acceleration

#### Scenario: unavailable GPU degrades instead of failing

Given a host where the selected GPU backend cannot be validated
And default fallback is enabled
When the deployment starts
Then the deployment uses the validated CPU profile
And the application starts and serves normally
And the downgrade is reported to the operator

#### Scenario: a software rasteriser is never selected

Given a Vulkan loader that reports only a software device
When the backends are probed
Then the Vulkan candidate is rejected with an explicit software-device reason
And the CPU profile is used

### Requirement: automatic GPU selection compares with the CPU baseline

The deployment launcher MUST compare each GPU route considered for automatic
selection with the CPU baseline on the same fixed query corpus. The default
minimum speedup is 1.0x. If no considered GPU route matches or exceeds the CPU
baseline, the launcher MUST select CPU. The launcher selects a primary
embedding backend from the validated routes.

The device memory the runtime reports is the FREE figure. The memory
fit budget MUST be computed from the free memory only: a budget derived
from the total memory would promise memory the runtime cannot use.

An explicitly selected backend is the operator's decision and MUST NOT
be second-guessed by the benchmark. It MUST still be validated. An invalid
requested backend MUST degrade to CPU under the default policy. Windows with
`PI_ACCELERATOR_STRICT=1` MUST report failure when it cannot activate the
explicitly requested CUDA or Vulkan backend.

#### Scenario: a slower GPU is rejected in favour of the CPU baseline

Given a host whose validated GPU profile is slower than the CPU baseline
When the launcher selects the backend
Then the GPU candidate is rejected with the measured speed-up as the reason
And the CPU profile is used
And the measured latencies are reported

#### Scenario: a faster GPU is selected

Given a host whose validated GPU profile is measurably faster than the CPU
baseline
When the launcher selects the backend
Then the GPU profile is selected
And the device and the memory fit budget are applied

#### Scenario: the fit budget uses the free memory

Given a runtime that reports the total and the free device memory
When the memory fit budget is computed
Then the budget is computed from the free memory

### Requirement: explicit runtime arguments

The platform MUST pass inference runtime flags as an explicit argument
vector to the runtime process. The platform MUST NOT rely on environment
variables whose names are specific to one runtime version, because such names
differ from the flag names and are silently ignored when they do not match.

The reference CPU profile MUST disable GPU device use entirely, MUST keep the
multimodal projector off the GPU, and MUST bound the context, batch and
parallel settings.

#### Scenario: the requested batch policy reaches the runtime

Given a deployment that requests a physical batch size
When the runtime starts
Then the runtime log reports the requested physical batch size
And the runtime log does not report a different default value

#### Scenario: the CPU profile cannot use a GPU

Given the CPU profile on a host that has a GPU
When the runtime starts
Then the runtime is started with GPU devices disabled
And the multimodal projector is not offloaded to the GPU

### Requirement: one embedding model

The platform MUST offer exactly one production embedding model. The retired
alternative model MUST NOT remain selectable, MUST NOT remain in the licence
inventory as a production-enabled record, and MUST NOT remain part of a
deployment setup option. Selecting a retired alias MUST fail with an
actionable message naming the supported alias.

Retiring an alias MUST NOT delete any stored vector data.

#### Scenario: the retired alias is rejected with guidance

Given an operator configuration that still names the retired model alias
When the runtime configuration is resolved
Then resolution fails with an actionable error naming the supported alias
And no embedding backend is silently substituted

#### Scenario: retiring an alias keeps stored vectors

Given an existing dense index built with the retired model
When the alias is retired
Then the stored vectors remain on disk
And the retired vector space is never merged with the current one

### Requirement: Measured device consistency
Linux GPU measurement SHALL use the same validated device and memory fit settings as the final inference plan. A successful device enumeration followed by failed startup or invalid embedding output SHALL reject the candidate. Automatic selection SHALL fall back to CPU when required measurements are unavailable.

#### Scenario: Enumerated GPU cannot load the model
- **GIVEN** a runtime reports a GPU
- **WHEN** candidate model startup fails
- **THEN** the launcher selects CPU and does not treat enumeration as successful inference

### Requirement: Embedding input capacity across launch paths
The shipped native and managed embedding runtime defaults SHALL provide at least 4096 tokens of context, batch and microbatch capacity with one parallel slot. Capacity SHALL not fall below the known 1049-token project input. CPU, Vulkan and CUDA launch paths SHALL use equivalent capacity defaults.

#### Scenario: Wider project chunk
- **GIVEN** a project embedding input of 1049 tokens
- **WHEN** the runtime uses shipped defaults
- **THEN** it does not reject the input due to a 1024-token batch or microbatch limit

### Requirement: Bounded managed runtime control
A managed runtime controller SHALL own only the embedding server child, authenticate mutations, validate device identifiers and preserve its fixed model/path/launch constraints. It SHALL expose observed state and available devices. Auto SHALL reuse the accepted measured CPU/GPU policy. It SHALL not require a Docker socket in the application. Failed reconfiguration SHALL restore the previous child when possible and prevent unverified index publication.

#### Scenario: Invalid or unavailable GPU
- **GIVEN** a requested device not available to the controller
- **WHEN** reconfiguration is requested
- **THEN** no arbitrary process is launched, the previous child is retained or restored and an actionable failure is returned

### Requirement: Short verified Windows asset cache

The Windows launcher SHALL extract primary offline assets into a short user-local staging directory, verify the complete pinned manifest and preserve the previous pack on explicit repair.

#### Scenario: Deep project checkout

- **GIVEN** a deployment kit nested in a long Windows project path
- **WHEN** the launcher verifies a primary offline asset pack
- **THEN** extraction uses the short user directory and failed verification preserves the existing pack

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
