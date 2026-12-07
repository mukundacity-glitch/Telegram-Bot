# #29 VORTEX market forecast (Telegram and Discord)

Two editions on the supplied white, navy and gold 4320 × 7680 reference
layout: Early Market Odds and Final Market Odds. Same stable visual number,
separate season/GW/edition delivery identities. Press publishes any confirmed
coverage found (including a clearly marked partial report), no later than
2h30m before the official FPL deadline. At that point Value may proceed even
with no Press post. Value has until 1h45m before the deadline; Final Odds may
follow without it if no Value receipt becomes available by then. The legacy
kickoff-relative Value trigger is not used in this protected flow.

Early: the watcher records when it first sees all previous-gameweek matches
finished in official FPL data. It waits four hours; when the resulting time is
22:00–05:59 Eastern, it uses the first safe slot from 06:00. A long-completed
round is not replayed on rollout. Missing data or no valid deadline means hold.

Final: waits at least 45 minutes after confirmed Value when Value was sent.
If no Value receipt exists by its cutoff, the independently verified market
board may go out in the next safe slot. The shared delivery gap still applies
after any real send. Final cannot send at or after official FPL deadline
minus 60 minutes. Example for the 08:30 Eastern GW15 deadline: Press before
06:00, Value before 06:45, Final before 07:30. Managers retain at least one
hour to make changes.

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
