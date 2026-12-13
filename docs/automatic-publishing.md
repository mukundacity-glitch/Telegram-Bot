# FPL VORTEX automatic Telegram + Discord publishing

## Automatic schedule

The Telegram workflow has a 24-hour heartbeat at :13, :27, :43, and :58
plus exact checks for fixed editions. Its runtime guard uses
`America/New_York` and allows delivery from **05:00 through 03:59 the next
morning**. No Telegram send or press edit is started during 04:00–05:00 ET.
Advance research may continue during the quiet hour.

Monday Goalkeeper/Striker Watch and Saturday Team Decision Desk now run at
15:30 ET. Wednesday Passing Creators and Saturday Bonus Magnets run at 16:30 ET.
The nominal standing schedule leaves at least 60 minutes between slots,
with an enforced 45-minute Telegram cooldown between new sends. The numbered
editions keep their permanent IDs. Weekly, gameweek, price and press criteria
and source deadlines still apply.

GitHub scheduled runs are best-effort and may arrive late or be dropped. A live
worker with a fresh next-due report within the existing 100-minute polling budget
rechecks at most every 15 minutes, or sooner for a known protected clock.
This bridges the former 65-minute early exit on widely spaced editions every day.
These wakeups do not override source availability, the cooldown, deadlines,
or the quiet hour. A missing cron trigger cannot be repaired by Python if no
runner starts. Missing a specific cron occurrence is recovered at the next run
using the current local time,
eligible edition slots, confirmed FPL evidence, and existing delivery receipts.
The numbered fixture planner retains its 07:00–20:00 nominal grid. Already-due
ordinary numbered editions can recover in the existing 05:00–04:00 transport
window. Press/injury #21 and Decision Desk/Value #17 retain their prior
restricted delivery windows; anchored Odds and price lanes remain unchanged.
No future slot is advanced. After a 45-minute match-traffic grace period an
overdue ordinary edition can recover even on a busy matchday. The shared
45-minute cooldown, source freshness, editorial deadlines, approved one-off
dates, WC/FH preparation requirements, receipt reconciliation and Tuesday
cycle boundary still apply.

`python -m vortex.scheduled_dispatch` is the sole scheduled entrypoint. It
processes time-due autonomous editions, eligible special editions, the verified
news pipeline, one original legacy content slot, and fresh queued outbox assets.

## Delivery proof

Never treat a green GitHub Actions badge or uploaded artifact as proof of a
Telegram or Discord upload. Check the following:

- Workflow publish logs: `SCHEDULED PUBLISH REPORT`.
- The `new_posts` count and `status` in `state/scheduled_dispatch_status.json`.
- Telegram and Discord receipt IDs in `state/chatgpt_deliveries.json`,
  `state/news_deliveries.json`, and `state/deliveries.json`.
- The configured Telegram bot's actual destination is set by the GitHub
  Actions `TELEGRAM_CHAT_ID` secret. Never commit or paste its numeric value.

There is **no** guaranteed posting when no new verified information exists,
when official FPL data is unavailable, or when the publication window is closed.
A held or partial delivery is logged separately. Older unchanged content is
not resent just to make a green run.

## Manual publishing

Actions > FPL VORTEX Telegram Daily > Run workflow > choose an edition.
This is a **different** mode from the scheduled heartbeat: manual publishing
targets exactly one verified edition immediately and does not alter the
scheduled cron expressions. Manual also verifies both destination receipts.

## Troubleshooting

If Telegram's message ID exists but the expected channel is blank, check that
`TELEGRAM_CHAT_ID` points to the *channel* rather than a personal bot chat,
and the bot is a channel administrator with posting permission. A Telegram
API message ID proves acceptance to the configured chat, not which Telegram
chat the user is viewing.

## Telegram sendPhoto ReadTimeout recovery (no duplicate posts)

A Telegram **ReadTimeout** is not a confirmed rejection: the destination may
already display the photo even if GitHub never received its message ID.
Outbound photo requests now allow up to 120 seconds for the Telegram response.
If an upload still times out, the per-edition receipt is fenced with
`telegram_send_pending=true`; the confirmed Discord receipt is preserved and
future scheduled runs do **not** blindly resend that Telegram edition.
The workflow reports a held delivery until the exact Telegram message can be
reconciled by an operator. Do not manually clear this flag just to turn a run
green; first verify whether Telegram accepted the original photo. A deliberate
repost must use fresh verified evidence and a new identity.

The `schedule` triggers, 05:00–04:00 next-day ET guard, active graphics, and
Telegram/Discord destinations are unchanged. Run pull-request tests for a
zero-publish dry check before merging.

## Reconcile an uncertain Telegram outbox photo

A bot's update feed cannot search older outgoing messages. Open the actual
Telegram chat in a signed-in client and check the time around
`telegram_uncertain_at`. Match the exact caption and graphic from the
outbox record at the original commit. A later edition with the same filename
or topic is insufficient evidence.

From **Actions → FPL VORTEX Telegram Daily → Run workflow**, select
`reconcile-telegram`. Enter the exact page key from
`state/chatgpt_deliveries.json` in the `post_id` JSON field, the history check
time including its offset in `history_checked_at`, and one outcome:

- `"outcome": "found"` with the Telegram `message_id` as a number and the
  original `delivered_at` including its offset. This only writes the receipt.
- `"outcome": "absent"` with the original full commit SHA in `revision`
  and the original outbox JSON basename in `outbox_file`. Use only after
  checking the complete relevant history in the channel and confirming it
  is the configured Telegram destination. The workflow validates the original
  edition and graphic before sending it once. Discord is not sent again.

A split Telegram edition has one photo and one separate text message. For a
numbered edition, use its exact key from `state/deliveries.json` as `post_id`
and set `journal` to `numbered`; for a split outbox edition use `outbox`.
Verify the configured channel and match the original graphic and frozen copy:

- `"outcome": "split-found"` records `photo_message_id` and
  `text_message_id` with the text message's actual `delivered_at`. It sends
  nothing and preserves the Discord receipt.
- `"outcome": "split-photo-found"` records a verified `photo_message_id`
  with the photo's `delivered_at`. It is allowed only when the saved
  checkpoint was still on the photo, before the text request. It sends
  nothing; an otherwise eligible same-day numbered slot may finish its
  original copy without repeating the photo. An old slot or an uncertain
  text request is not cleared for automatic replay.

If access to history is missing or the result is inconclusive, keep the record
pending. If the reconciliation send itself fails, check history again before
taking any action. The workflow records the one-time attempt before contacting
Telegram and leaves the receipt unresolved until it has a valid message ID.


### Ordinary production tolerance

The numbered dispatcher may start an ordinary non-deadline edition within 60
minutes before its allocated Eastern slot, provided that it is the same local
date, no earlier due item is waiting, and no known protected opportunity is
within the 35-minute production allowance plus the 45-minute transport gap.
The native render and validated upload run together; there is no second
publishing queue. The +60-minute target is an observability threshold,
not a deletion deadline: delayed ordinary editions remain eligible for
catch-up under the weekly cycle, freshness rules and receipt guards.
Time-sensitive and isolated-preparation routes keep their existing triggers.
The dispatch journal separately records nominal time, actual dispatch start/end,
elapsed seconds, Telegram/Discord acceptance timestamps and tolerance outcome.
A generated image is not evidence of a sent post.

