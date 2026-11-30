# Cursor plugins for this repository

Official marketplace: https://github.com/cursor/plugins

Install these at **User** scope in Cursor so they are available across all repositories:
- `cursor-team-kit` — CI diagnosis/repair, CI monitoring, smoke tests, compiler/type checks, and verification.
- `thermos` — security/correctness and maintainability review.
- `agent-compatibility` — repository startup, validation, and documentation reliability.

Install `cli-for-agent` only when building/refactoring CLI tools. In Cursor, open **Customize → Plugins / Marketplace**, search by exact plugin ID, choose **Install**, and select **User** scope. Cursor Agent also supports `/add-plugin <plugin-id>`.

The always-on rule in `.cursor/rules/workflow-quality.mdc` and `AGENTS.md` describe the CI-quality loop. Cursor plugins are coding-agent tools, not GitHub Actions jobs; actual workflow status must be verified from GitHub Actions. No tool guarantees zero future failures.

Docs: https://cursor.com/docs/plugins
