# #28 — Confirmed Premier League Transfer Desk

The existing bot watches FotMob's public Premier League **Confirmed** transfer
list year-round. It checks roughly every 15 minutes in UK daytime during the
winter and summer activity months and less frequently outside them. Summer
registration dates do not need to be guessed or hardcoded. Announcements outside
the windows can still be covered if they're new, confirmed English Premier
League moves. The dates on the cards are not a claim about registration or
eligibility. GitHub start times can vary.

FotMob confirmation is sufficient; there is no wait for club cross-checks or
FPL's roster update. The club filter uses the FotMob Premier League table rather
than a fixed 20-team list. Rumours, contract extensions without moves,
non-Premier-League transfers, and stale or already-seen announcements are
excluded. Fees are those explicitly listed by FotMob. Estimated euro figures
and market values are excluded; missing fees/expiry terms show Not disclosed.
FPL data supplies only presentation assets and deadline timing.

Telegram and Discord only, 08:00–19:00 London, with the existing Eastern quiet
hour, 45-minute send spacing, and priority for price/press/deadline posts.
Transfers are held briefly to batch nearby confirmations on one native 8K
board (maximum six); overflow stays queued. Preserves platform receipts and
never blindly repeats an uncertain send. No transfer means no post.
