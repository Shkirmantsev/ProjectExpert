# Removing a curated page with target repository access

Use this procedure only when deletion of the specific path is authorized.

1. Review the current page revision and working tree diff. Stop if the page
   changed since review. Resolve repository-local links and replace inbound
   links to the old page with their intended targets. Keep the Git history.
2. Remove only the reviewed Markdown page under `project-knowledge/wiki/`.
   Leave `index.md` and `log.md` in place. Record the removal and its reason
   in the Git change and avoid rewriting existing audit entries.
3. In the target root, using an installed ProjectExpert Python environment,
   regenerate the navigation and validate the bundle.

   ```bash
   python -c "from pathlib import Path; from pi_platform.core.wiki.llm_wiki import LlmWiki; LlmWiki(Path.cwd()).refresh_index()"
   project-intelligence okf-validate --wiki-root project-knowledge/wiki
   ```

4. Review the resulting diff and use `project.wiki_validate` on the same target
   when connected. On a managed workspace, wait for the canonical changes to
   sync. The next local index refresh removes the obsolete page from retrieval.
   Validate any externally visible links before considering the removal complete.

If the MCP client has no target write access, give the operator the exact
paths and link updates for review. Keep a superseded notice if the old URL is
still relied upon.
