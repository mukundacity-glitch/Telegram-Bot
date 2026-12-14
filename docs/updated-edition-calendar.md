# Telegram and Discord: numbered series only

The permanent catalogue remains 1/32 through 32/32. #12 is retired, leaving
31 distinct active categories. Daily #11, verified transfer batches and
early/final #29 may repeat; physical delivery volume is not category coverage.

**Production policy:** at least 32 distinct successful Telegram publications
per complete Sunday–Saturday week, not a cap. Never suppress valid posts once
32 is reached. Count a logical completed publication once (including a split
photo/text pair or album), with positive Telegram acceptance receipts; aliases,
retired editions, pending sends, and missing receipts do not count. Discord
coverage remains independently audited. A closed week below 32 is a policy
breach, not a reason to fabricate content or replay an uncertain send.
The minimum is measured by actual acceptance dates in Eastern time. The
five-day migration period and historical Tuesday weeks are reported but not
judged against the new seven-day floor.

## Weekly scheduling (Eastern)

From Sunday December 20, 2026, the accounting window is Sunday 00:00 through
Saturday 23:59:59 ET. The December 15 transition cycle closes on December 20
instead of running into the next accounting week. Historical receipts retain
their original dates and IDs.

Preferred weekday placements (not unconditional release times):

- Sunday: #32.
- Monday: #1, #2, #14, #27.
- Tuesday: #3, #4, #5, #6, #7.
- Wednesday: #8, #9 Wildcard, #13, #15, #16, #30.
- Thursday: #10 Free Hit, #18, #19, #20, #22, #26.
- Friday: #23, #24, #25.
- Saturday: #28 verified transfer status catch-up when required.
- Daily: #11 confirmed price changes, official evidence only.
- Deadline-relative: #17 Value Board, #21 Press, #31 suspension watch, #29
  early/final odds, with evidence and deadline guards.

The fixture planner allocates safe slots with 45-minute separation and heavy
match-day throttling. Chip preparation cron follows the earlier Wednesday and
Thursday slots. Actual sending retains independent Telegram/Discord receipts,
source freshness and rendering prerequisites. The 31-category audit is independent of the receipt-based weekly publication
floor. Each publishing run reports current and previous full-week attainment
in its job summary. The read-only command
`python -m vortex.edition_audit --require-closed-floor` exits nonzero if the
latest full closed week has not met the minimum (or no eligible closed week
exists). The planner audit independently checks at least 32 timed opportunities;
capacity is not proof of completion. Unmet targets remain visible without
blocking valid current-week sends. Missing or ambiguous platform acceptance must
remain visible and must not be retried blindly. No historic message is replayed.

## Recovery hardening

The live #13 rotation planner keeps its Wednesday identity through the same
Sunday–Saturday cycle. Missed research can be completed later with current
official evidence, but publication still requires three elapsed research hours
and stops one hour before the official deadline. Confirmed rejections can
retry after 20 minutes (three attempts per local day); ambiguous acceptance
requires reconciliation, not replay. A completed rotation no longer holds the
ordinary fixture dispatcher. Independent verified daily #11 editions may have
identical captions on consecutive dates; same-day aliases still deduplicate.
Cooldown recovery also reads the market and confirmed-transfer receipts.

The daily confirmed-price board retains 07:00 ET as its preferred live slot,
with verified same-date recovery until 18:00 ET or the official price cutoff,
whichever is earlier. Late recovery yields to protected slots and no
repeated uncertain/failed partial result can reserve the ordinary queue.
Round-specific receipts distinguish midweek and weekend protected editions.
Stale market art with no platform receipt may be refreshed before its cutoff;
accepted or uncertain art is never replaced.

Production Actions preparation, sending and receipt persistence are restricted
to main. Manual due-queue runs also prepare the existing FDR browser runtime
when #1 is selected. No new cron or transport credentials are required.
