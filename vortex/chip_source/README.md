# Wildcard and Free Hit editorial stills

This is the independent Telegram-Bot port of the **production** WC/FH notebook selected by the read-only `wc-fh.yml` workflow, not the alternative `standalone.py` model. `origin.json` identifies the source Git commit, exact notebook bytes, upstream model and each extracted Python unit. `production-source.zip` contains the local model / scene setup and checksum-pinned original Remotion projects, without saved notebook outputs, stored rosters, delivered videos or OAuth tokens. The two logo crops match the production workflow's approved branding fallback.

- Wildcard: the source six-gameweek squad algorithm, its selected opening XI and bench, and the first week’s fully settled Wildcard Masterplan pitch.
- Free Hit: the source activation-week optimizer and the fully revealed Free Hit Squad summary pitch.
- Both: native 3840×2160 landscape still, source pitch geometry and cards. Remotion Player renders the unmodified original React scene at its settled animation frame from local files (no HTTP server or network-adapter discovery). It does not invoke speech synthesis, video generation, Drive or YouTube.
- Source snapshots must pass the original strict fixture/FDR checks. Official player IDs, clubs, prices, next deadline, legal 15-player roster, captain/vice and player portraits are checked before returning. No cached edition, old screenshot, fallback optimizer, or past gameweek is published if inputs fail. The original Wildcard Masterplan needs six consecutive upcoming gameweeks; do not substitute a shorter-horizon draft when fewer remain in the season.

Python 3.12 and Node 22 are recommended. Install `requirements.txt` from this directory and `python -m playwright install --with-deps chromium`. The renderer uses the source package lock with `npm ci`. Official data, the third-party FPL-Core historical archive, ESPN, PL badges/portraits, and the npm package registry are runtime inputs. The YouTube repo and the source Drive notebook are **not** runtime inputs. A manually configured Chromium executable is optional.

API: `vortex.chip_pitch.render_pitch("wildcard" | "free_hit", output_dir, expected_gameweek=gw)` returns `(png_path, metadata)`. A dedicated interpreter may be supplied as `FPL_CHIP_PYTHON`. There is no social publisher in this module.
