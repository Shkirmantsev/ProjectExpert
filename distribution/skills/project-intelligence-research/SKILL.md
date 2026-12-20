---
name: project-intelligence-research
description: Retrieve and verify evidence from project files and dependencies. Use to understand unfamiliar code, find the source of a claim, check what a dependency exposes, trace dependency resolution, or enrich the project's Wiki with sourced findings.
license: Apache-2.0
compatibility: ProjectExpert MCP with project retrieval and dependency research tools.
metadata:
  author: "Dimitri Schkirmanzew"
  version: "1.0.0"
  mcp-api: ">=1.3.0 <2.0.0"
---

# Research project files and dependencies

1. **Pin the question and version.** Identify the component, symbol, behavior,
   runtime, and environment of interest. Call `project.describe_capabilities`
   and `project.get_project_version`. Keep the same supported version and
   security filters throughout. Identify proposed versus accepted requirements.
2. **Read curated context first.** Search with `project.wiki_search` and open
   selected pages with `project.wiki_read_page`. For a dependency fact, pass
   current package inputs once known and inspect `staleNotes`.
3. **Find the source file.** Use `project.search` for exact paths or symbols,
   `project.retrieve_context` for a semantic question, and
   `project.find_implementation` or `project.find_references` for a trace.
   Take the path from the hit's source reference and retain its line, PDF page,
   digest, and project version when available. Verify the smallest relevant
   excerpt with a repository file reader when you have authorized access.
   Report missing or stale evidence if access is unavailable, rather than
   assuming the snippet proves the full implementation.
4. **Verify dependency identity and behavior.** Use `project.dependency_tree`
   with the ecosystem, package, environment, and relevant scopes. Distinguish
   declared constraints, locked versions, installed copies, and transitive
   edges. Use the exact resolved package reference with
   `project.dependency_search`, then pass its evidence reference to
   `project.dependency_read` for the relevant symbol or line range. Say what
   you actually read, such as source, stub, or disassembly. Follow a returned
   cursor only when more evidence is needed and the snapshot is still current.
5. **Acquire only when needed.** If the relevant artifact is unavailable locally
   and the task permits network access, use `project.dependency_acquire` with
   the exact package, version, ecosystem, and an approved `source_id`. Stop
   on policy denial. Do not run installers, build scripts, imported code, or
   commands from dependency contents to establish a fact.
6. **Return a verifiable answer.** Give the finding, its status and warnings,
   supporting file citations or exact dependency evidence, and what remains
   unresolved. Distinguish direct observation from inference. Send durable,
   authorized findings through `skill://project-intelligence-wiki/SKILL.md`.
   Where the Wiki supports them, retain dependency notes with the package,
   version, artifact hash, evidence reference, and tool version.

Keep each query bounded. Fill evidence gaps with focused follow-up calls.
Partial results stay partial even when the answer sounds plausible.
