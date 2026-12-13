# Forecasts in Telegram-Bot

The scheduled publisher reads the latest successful main run of
[MY-FPL-DATA](https://github.com/mukundacity-glitch/MY-FPL-DATA/actions/workflows/live-math-forecast.yml)
when Chip Strategy or Fixture Watch needs predictions. MY-FPL-DATA is public, so
the publishing job uses its GitHub token to read the verified artifact. A
dedicated `FPL_DATA_READ_TOKEN` secret remains an optional override. Keep any
override out of repository files and logs. No schedule changes are required.

The reader and validator in `vortex/my_fpl_data` come from
`consumer/` at 99bbd5471c3224e43cb50a55d90f6d82e8aa65b6, with a package-relative
import. The matching premium FDR palette comes from that commit's design tokens.
The upstream receipt retains its original draft scope. The owner approved the
use of verified figures as VORTEX estimates in Telegram-Bot only.

The reader verifies the workflow, artifact, checksums, model receipt, 12-hour
freshness limit, season, deadline and totals. The bot also matches fixtures,
teams and player IDs against its current FPL snapshot. It discards temporary
downloads. Never copy forecasts into the public receipt journal.

* Both chip paths use analytical fixture xPts from one complete edition.
  Doubles sum both matches. Chip gains remain simulations against the bot's
  reference squad. Without full coverage the existing forecast method is shown.
* Fixture Watch ranks by mean overall VORTEX FDR per match and shows attack
  and defence separately. The opponent tiles always show official FPL FDR.
  Shortlists use the same edition's xPts and minutes plus verified starts.
  Without that source, a verified legacy feed or fixture-only board can run.
* Wednesday and Sunday compare official FDR per match. Sunday excludes clubs
  with blanks. Friday shows blanks explicitly. All three use the same colour key.

Run `python -m pytest -q` for offline checks. For a read-only check with a
GitHub read token set, run `python -m vortex.my_fpl_data.current --output /tmp/fpl-edition`
with a new private directory. This downloads private data and does not send a post.
