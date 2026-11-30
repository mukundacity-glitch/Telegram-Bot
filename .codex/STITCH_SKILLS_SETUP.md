# Google Stitch Skills integration

For relevant UI/design work, this repository expects the Google Stitch Skills plugins when available.

One-time Codex CLI setup on your computer:

```bash
codex plugin marketplace add google-labs-code/stitch-skills --ref main \
  --sparse .agents/plugins \
  --sparse plugins/stitch-design \
  --sparse plugins/stitch-build \
  --sparse plugins/stitch-utilities
```

Then install `stitch-design`, `stitch-build`, and `stitch-utilities` from the marketplace and complete Stitch MCP authentication: https://stitch.withgoogle.com/docs/mcp/setup/

Repository instructions cannot install the marketplace in your local Codex environment or supply credentials. Until setup is complete, report Stitch as unavailable and use the normal review workflow. Use these skills for UI/design tasks only.

Official Apache-2.0 source: https://github.com/google-labs-code/stitch-skills
