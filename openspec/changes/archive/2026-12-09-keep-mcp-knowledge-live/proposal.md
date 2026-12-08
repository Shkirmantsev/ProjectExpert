## Why

Strict portable restore requires complete current outputs and vectors. A safe export can intentionally omit private sources and vectors, so restore can fail before making any knowledge available. Some MCP tools advertise successful lookups while returning fixed empty responses.

## What Changes

- Publish verified, compatible portable text and available vectors before processing the remaining inputs on cold start.
- Continue serving the compatible published generation during same-checkout refresh.
- Resolve MCP evidence from indexed text, graph relations and recorded freshness. Queue incremental retrieval updates after durable Wiki writes.
