## Why

The explicit multi-endpoint scheduler has no managed deployment callers. A host
with CUDA and an independent Vulkan iGPU uses one embedding backend even when
combined document throughput is greater.

## Change

Qualify an optional document worker pool at normal Auto startup on Linux and
Windows. Keep interactive query and media work on the existing primary route.
Publish effective pool status separately from the requested setting.
