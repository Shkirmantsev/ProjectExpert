# Keep the ProjectExpert development harness local

## Why

ProjectExpert's release repository includes the tools and instructions used to
develop ProjectExpert itself. Those tools should remain available in the local
workspace without being included in future release commits.

## Scope

Keep the product implementation and product integrations versioned. Retain the
OpenSpec workflows and specifications, architecture and decision records, and
the structured session history. Exclude the development harness and its agent
configuration, skills, harness-specific knowledge and related development tools.

## Compatibility

The change removes files from future Git trees without deleting the current
workspace copies. Existing Git commits are unchanged. Other checkouts must keep
their own local copies if they need this development harness. Product CI must
run from a fresh checkout without relying on those local files.

## Status

Implementation and clean-checkout acceptance are in progress. This proposal is
not an accepted current specification.
