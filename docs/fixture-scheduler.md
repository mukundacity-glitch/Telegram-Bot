# Fixture-aware scheduling (read-only rollout)

The numbered catalogue remains unchanged. The fixture planner runs in
shadow alongside the existing publisher. It does not claim receipts,
change live posting time, generate a post or call either platform.
The current publisher continues unchanged until the forecast and
delivery integrations are proved.

Each heartbeat can write `output/fixture-plan.json`. The ordinary
workflow artifacts include this JSON; its short summary is also printed
in the workflow log.
To reproduce a preview directly from official FPL data:

```sh
python -m vortex.fixture_schedule --week-of 2026-12-08
```

- Tuesday through Monday, 07:00–20:00 America/New_York; retain the
  actual timezone, league deadlines and first kickoffs, not fixed UTC offsets.
- Four-plus fixture days: no regular boards on opening day; at most
  one on a subsequent heavy day. One-match days avoid the match window,
  not the whole day. Kickoff moves are recalculated from fresh official data.
- Verified priority reports, exact price warnings, Final/Early Odds and
  confirmed transfer batches reserve real slots before regular assignment.
  The early edition needs a witnessed round close, not just the last kickoff.
- A protected slot is not authority to publish unverified data. #25
  is held; #24 is only its approved one-off. The planner accounts for
  every catalogue ID, even when a report has no verified send opportunity.
- The long-term release must wire real verified event/receipt inputs to the
  planner, combine Press with #21 and Value with #17, and switch the live
  dispatch to the planned slots. No extra numbered IDs are needed.
