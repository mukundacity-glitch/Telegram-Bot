# FPL VORTEX Telegram and Discord

This repository publishes the refreshed 32-edition FPL VORTEX series only.
See [the calendar](docs/updated-edition-calendar.md) for the permanent slots
and event-driven editions. Each edition keeps its number from `1/32` to
`32/32` regardless of retries, rescheduling or skipped data.

The **FPL VORTEX Telegram Daily** workflow runs the live-data due queue from
the default branch. The **due-queue** manual action uses the same
publishing window and duplicate protection; **reconcile-telegram** only
reconciles verified existing receipts. No old static queue, unnumbered post,
TikTok or YouTube workflow is used to publish from this repository.

Publishing requires verified source data and configured Telegram and Discord
destinations. Historical receipts are kept for duplicate prevention.
The dedicated validation and graphic previews do not publish.

```sh
python -m pip install -r requirements.txt
python -m pytest -q
```
