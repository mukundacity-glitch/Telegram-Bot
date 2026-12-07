# #29 VORTEX market forecast (Telegram and Discord)

Two editions on the supplied white, navy and gold 4320 × 7680 reference
layout: Early Market Odds and Final Market Odds. Same stable visual number,
separate season/GW/edition delivery identities. The current Press Roundup first
and Value Board second are unchanged; they must both finish strictly before
the official FPL deadline minus 90 minutes. The legacy kickoff-relative Value
trigger is not used in this protected flow.

Early: the watcher records when it first sees all previous-gameweek matches
finished in official FPL data. It waits four hours; when the resulting time is
22:00–05:59 Eastern, it uses the first safe slot from 06:00. A long-completed
round is not replayed on rollout. Missing data or no valid deadline means hold.

Final: requires confirmation from both platforms for Press and Value, and can
send only at least 45 minutes after the last confirmed Value receipt. A
receipt without reliable timestamps starts that wait when first observed.
Final cannot send at or after official FPL deadline minus 60 minutes. If a late
Value send leaves no safe slot, skip Final. Example for GW15's 08:30 Eastern
deadline: Value at 06:30, Final no earlier than 07:15 and strictly before
07:30 Eastern. Managers retain at least 60 minutes to make changes.

Reuse The Odds API key, verified fixture joins, bookmaker age and minimum-book
checks, no-vig input and existing Poisson fit / verified two-sided team totals.
Exact score is the modal scoreline from the same unrounded expected goal rates,
and its probability is their joint Poisson probability (not a quoted price).
Fresh Solio Analytics projections cover missing bookmaker markets, labeled S,
not live odds. The exact-score probability uses the same Poisson calculation
from Solio’s published goal rates, while Solio supplies its own clean-sheet
figures. With neither source a fixture shows unavailable; zero coverage holds the
post. Price lanes, ordinary quiet hours, and the shared cooldown retain priority.
Uncertain sends are held and not replayed. There is no X or YouTube delivery.
