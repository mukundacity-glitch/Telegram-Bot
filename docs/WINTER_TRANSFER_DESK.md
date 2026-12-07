# #28 — Confirmed Premier League Transfer Desk

Event-driven Telegram and Discord only. The Premier League confirmed the January
2027 window opens January 1 and closes February 1 at 23:00 GMT. The desk watches
through February 2 to carry late confirmations into the last morning. It posts
08:00–19:00 London time, subject to the existing 04:00–05:00 Eastern quiet hour
and shared 45-minute delivery spacing. The existing serialized heartbeat polls
roughly every 15 minutes in the UK daytime, hourly at night; GitHub start times
can slip. A batch waits at least 12 minutes and packs up to six verified moves on
one 8K board; overflow remains queued. No packet, no post.

The official Premier League Transfer Centre playlist is the confirmation
source and includes linked club announcements. PL publish time dates official
evidence, not when clubs privately agreed or registered the transaction. Both
directions are supported when a Premier League team is involved. A release
without a named destination is not a transfer alert. Club/Site-listed loans use
the official tag, with permanent/free recorded only when explicitly identified.
Fees and terms come from explicit official club text or read Not disclosed.
FotMob can be a manual discovery/cross-check but is not the confirmation
authority. FPL roster/portraits enrich styling; fantasy-manager transfer
activity is never transaction evidence.

The winter tracker is discovered from the Premier League site or an optional
reviewed official `FPL_PL_WINTER_TRACKER_URL` repository variable. It must identify
the correct winter season and cover the 20 club playlists. A missing or partial
feed must not generate news. PR QA uses the real summer archive, labelled as old
news, never a channel send. Its success does not prove the unpublished January
source is ready.

Matchday press and the daily price lane run first. A new transfer batch uses the
next safe delivery opportunity before regular editions, leaving the ordinary
queue to catch up; it cannot consume the protected predeadline period. Frozen
batch IDs and independent platform receipts suppress repeat dispatches, and
uncertain deliveries need reconciliation instead of replay.
