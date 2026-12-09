# Official fixture-aware publishing
The Telegram and Discord workflow keeps the existing 32 numbered editions and
their branded renderers. Fixture-aware release starts Tuesday, 8 December 2026
at 07:00 Eastern. The read-only planner artifact remains available during
ordinary runs.

- Official FPL supplies Premier League dates and transfer deadlines. The
  existing FDR calendar collector adds fresh cup and European match windows
  from the approved maintained feed when configured, and the ESPN listings
  used by FDR. Supplemental results never change an FPL deadline. Coverage
  may be incomplete; the Actions report names the available sources.
- The calendar runs Tuesday–Monday, 07:00–20:00 Eastern. On the opening slate
  with four-plus league games it schedules no ordinary boards; on other heavy
  league days it aims for at most one ordinary board plus
  the price pair. Cup/European listings block regular posts during their match windows. Time-sensitive verified items are exceptions. Delayed
  workflow starts, actual platform receipts, match changes and retries are
  checked before native renderers run, with no cross-date partial replay.
- No retired /62 post was re-enabled. #21 adds available verified club press
  notes in the same delivery caption. #17 adds the verified model or clearly
  labeled official-projection XI in the same caption. Both keep their
  existing branded graphics. Unavailable add-ons hold independently.
- #9 and #10 use the original pitch with isolated Thursday/Friday
  preparation. #13 keeps its verified Wednesday research-and-publish path.
  #24 runs only on its approved one-off day. #25 remains reserved.
- #29 keeps its official one-hour deadline floor and uses the first safe
  post-match morning when its early edition falls outside publishing hours.
  Confirmed news, verified data and valid platform receipts are required.


## Missed-slot recovery and source policy

The scheduled publisher keeps the 45-minute Telegram spacing, 07:00–20:00
fixture release window and exact official deadlines. An overdue regular edition
is visible in `fixture_overdue`, remains eligible on the next safe day in its
Tuesday–Monday cycle, and cannot displace an expired editorial deadline or replay
an uncertain delivery. The bounded heartbeat can run up to eight passes within
its existing time budget. A green workflow without a new receipt is not proof of
delivery. Game-state match retrieval prefers ESPN and existing independently
verified fallbacks; live FotMob API calls and credential reads are disabled.
Historical score-verified goal archives remain valid. The existing Odds API
secret bindings and official FPL sources are unchanged.
