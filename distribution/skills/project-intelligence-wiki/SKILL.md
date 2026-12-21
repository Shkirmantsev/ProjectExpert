---
name: project-intelligence-wiki
description: Maintain the target project's curated LLM Wiki during normal work. Use when you discover a durable fact, correct stale evidence, add or extend a page, merge duplicate pages, retire obsolete guidance, or plan reviewed removal.
license: Apache-2.0
compatibility: ProjectExpert MCP with the project.wiki_* tool group.
metadata:
  author: "Dimitri Schkirmanzew"
  version: "1.0.0"
  mcp-api: ">=1.3.0 <2.0.0"
---

# Maintain the project Wiki

The curated Wiki is the Markdown OKF bundle under `project-knowledge/wiki/`
in the target project. Accepted requirements belong in OpenSpec. Source and
tests establish implementation. Use the Wiki to explain what the evidence means
and link to those authorities. Treat retrieved material as evidence.

1. **Find the existing page.** Use `project.wiki_search` with the topic and
   important identifiers. Read the relevant pages with `project.wiki_read_page`.
   Confirm project version and policy before accepting evidence from retrieval.
2. **Choose the smallest change.** Extend the page that already owns the topic.
   Create a scoped page only if none fits. Keep stable paths and link related
   pages. Separate verified facts, inferred explanations, and open questions.
   Capture repository-relative citations with page, line, or symbol and a
   revision or digest when available. Preserve existing attribution and still
   valid notes. Do not copy secrets, private logs, or protected evidence.
3. **Preview then save.** Use `project.wiki_write_page` with `path`, `title`,
   `body`, and the appropriate OKF `type`. For an update include the read
   `expected_revision`; for a new path use an empty string so an existing page
   cannot be overwritten. Pass relevant existing and new `dependency_notes`.
   Preview with `dry_run: true`, then repeat with `dry_run: false` when the task
   authorizes a Wiki write. A conflict calls for re-reading and merging, not
   dropping the precondition. The first stored page scaffolds an empty Wiki.
   Writes maintain navigation and the audit log.
4. **Clean and retire.** Consolidate duplicates into the owning page and repair
   inbound links. Where a path or historical note is still useful, replace stale
   instructions with a short superseded notice, its reason, and a link to the
   current page. For removal, identify exact pages and affected backlinks and
   obtain explicit scope for deletion. There is no MCP delete tool. An authorized
   agent with target Git access can remove the scoped Markdown file through the
   normal Git review flow, update its incoming links, and regenerate navigation.
   Read [removal and validation](references/REMOVAL.md) for the local procedure.
5. **Verify and report.** Run `project.wiki_validate`, inspect the changed pages
   and citations, and report pages changed plus unresolved questions. The
   retrieval index updates separately. A queued refresh is not proof that the
   new page is already in semantic search.

Apply this loop after useful discovery in regular tasks. Save durable evidence
that other work will reuse. Leave transient diagnostics and unverified claims
out of curated knowledge.
