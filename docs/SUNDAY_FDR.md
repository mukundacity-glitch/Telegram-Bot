# Sunday All Competitions FDR, edition 1

Only edition 1 is replaced. It is queued from 06:00 Sunday in
America/New_York and uses normal Telegram/Discord receipts, with no other
Sunday slot moved. If the 05:30 edition posts, the shared 45-minute cooldown
makes 06:15 the earliest possible send. GitHub and fresh-source checks can
delay it further. No YouTube, X, or Drive publication.

The local implementation copies the reference
[FPL-FDR engine and design](https://github.com/mukundacity-glitch/FPL-VORTEX-YOUTUBE-POST/tree/064c27981320b3cc86d8436c0cecea6f5e2d56b5/fpl_fdr)
and preserves its approved, checksum-pinned background, fixture and cup
grid, rest chips, ranking, metrics and footer. The supported data inputs are
the official FPL API, the reference's checksum-verified baseline, FPL Core,
and the existing optional odds or approved schedule feed. Its date window
advances on each independent rebuild. The active FPL-FDR/Drive job need not
run. No unverified model is promoted and missing cup coverage is labelled.

Send one untouched 7680×4320 PNG as an original document on Telegram and
the same attachment on Discord. Club crests appear in the first column only;
fixture cells keep the approved reference design without team logos. The heading reads its number from the shared catalog. The same
photo and three-hashtag caption, with the follow link for @FPLVORTEXM, go to
both destinations. A private local preview is available with
`python -m vortex.sunday_fdr --preview output/sunday-fdr-preview.png`
(Playwright Chromium required); previews never deliver.
