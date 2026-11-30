# Repository agent instructions

## Google Stitch design workflow

For any task that creates, changes, reviews, or refactors a user-facing UI (web, mobile, dashboard, landing page, component system, or visual design):

1. Check whether the Google Stitch Skills plugins are installed and whether the Stitch MCP server is authenticated and available.
2. When available, use the relevant official Google Stitch skill(s) from `google-labs-code/stitch-skills`: design generation/editing, code-to-design, design-system extraction/management, and the matching React or React Native build skill as appropriate.
3. Use Stitch as a design and UI workflow aid, then inspect the actual source code and run the repository's existing tests/build/lint checks. Do not treat a generated mockup as proof that the implementation works.
4. Check consistency with the repository's existing design system, responsive behaviour, accessibility, and component conventions.
5. If Stitch plugins or MCP credentials are unavailable, say so clearly and continue with a normal code/UI review. Never claim Stitch was run when it was not.

Do not invoke Stitch for backend-only changes, data pipelines, API-only changes, dependency maintenance, or security scans unless the task also affects the user-facing interface. Stitch Skills are design/build tools, not a general-purpose code or security scanner.

Official source: https://github.com/google-labs-code/stitch-skills

## Cursor plugins — code quality and workflow reliability

For every task changing code, tests, CI/CD, build/release automation, or GitHub Actions:
1. Use official Cursor plugins when installed: **Cursor Team Kit** (`cursor-team-kit`) for `fix-ci`, `loop-on-ci`, `verify-this`, smoke tests, and compiler/type checks; **Thermos** (`thermos`) for security/correctness and maintainability review; **Agent Compatibility** (`agent-compatibility`) for startup, validation, docs, and workflow reliability changes; **CLI for Agents** (`cli-for-agent`) only for CLI work. Do not claim an unavailable plugin ran.
2. Inspect actual repository scripts, workflow YAML, current branch/PR checks, and failed job logs before editing.
3. Fix one proven root cause at a time with the smallest safe change. Preserve triggers, schedules, secrets, permissions, deployments, and branch protections unless expressly authorised.
4. Validate workflow/configuration syntax (use `actionlint` when available) and run repository-defined lint, type-check, tests, smoke tests, and build commands.
5. After pushing, inspect actual GitHub check results and logs, use Team Kit's CI loop/fix skills where available, and re-check the full required check set.
6. Review the final diff with Thermos and verify the claimed fix with repeatable evidence. Never disable tests, skip CI, suppress failures, or fake a green exit code.
7. Disclose unavailable plugins, credentials, runtimes, and checks; perform the closest valid manual checks. Do not promise zero errors or claim success without passing evidence.

Cursor plugins assist the coding agent; they do **not** execute as GitHub Actions jobs themselves. GitHub Actions is the source of truth. When Claude-BugHunter is installed and available, also use it automatically on code-fix requests for applicable security review, investigation, fixes, and verification; ask before sensitive changes.

Official marketplace: https://github.com/cursor/plugins
