# Design

Git ignore rules define the local development boundary. Remove existing files
from the Git index while retaining their working-tree contents. Keep OpenSpec
skills and documentation, product code and integrations, product Wiki, architecture and ADRs,
and session history under version control. Preserve local Make targets in an
ignored include file, while the tracked Makefile retains product commands.

Release verification invokes OpenSpec, product tests, the production inventory
gate and the artifact manifest directly. The manifest contains only release
files. Validate the resulting tree in an isolated checkout and compare the
selected removals against local filesystem contents before committing.
