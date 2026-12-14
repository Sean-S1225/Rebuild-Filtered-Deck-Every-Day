# Anki desktop compatibility tests

## Version 1.1.0 · December 14, 2026

[Packaged build](dist/rebuild_filtered_daily.ankiaddon) SHA-256
`8cfe1f98d0d0b88fb06fb7f84310b12deea88810d0324f6ff4458c0dc5412d9c`.

| Anki desktop | Tools, search and selection | Status and retry | Manual rebuild and order | Review modes | Local sync |
| --- | --- | --- | --- | --- | --- |
| 23.10 | Pass | Pass | Pass | Pass | Pass |
| 24.11 | Pass | Pass | Pass | Pass | Pass |
| 25.07 | Pass | Pass | Pass | Pass | Pass |
| 26.11 | Pass | Pass | Pass | Pass | Pass |

All 33 unit tests passed. The [desktop regression test](tests/anki_smoke.py)
ran against the packaged code on Apple Silicon macOS 14.3.1 with Python 3.11,
PyQt 6.8.0 and Qt 6.8.1. Each run created an isolated home and profile. The
test drove the real Tools action, Qt controls, scheduler, and background
operations. It intercepted confirmation and warning dialogs to check their
messages and control the answers.

- Search and bulk changes preserved hidden selections. Save and Cancel
  worked, including declining a manual rebuild.
- Two filters competed for a shared card. Moving the second filter up gave
  it the available card. Rebuild Now overrode the initial delay and updated
  the time and status. A subsequent daily check skipped completed decks.
- An unmatched parenthesis in a filter produced a failure. After repairing
  it, Retry Failed rebuilt only that deck. An intentionally emptied successful
  sibling stayed empty.
- Changing the synthetic profile’s rollover hour advanced its scheduler day.
  With a question open, the default held both decks through a timer tick.
  Current-deck mode let the other deck run, then leaving review released
  the deferred deck. No deferral allowed manual rebuilding during review.
- A separate run on each release used a private loopback Anki 26.11 sync
  server with temporary credentials. Rebuild Now was blocked before sync.
  The status showed the wait, then a successful sync allowed automatic
  rebuilding in the saved order and a subsequent manual rebuild.

This matrix covers offscreen desktop packages. It excludes the installer
UI, public AnkiWeb, real mobile devices, other operating systems, overnight
sleep and other add-ons. The two-collection review history check below was
performed on 1.0.1.

## Version 1.0.1 · historical baseline

Tested December 14, 2026 with the packaged [Rebuild Filtered Deck Every Day 1.0.1](https://github.com/Sean-S1225/Rebuild-Filtered-Deck-Every-Day/blob/91178f8/dist/rebuild_filtered_daily.ankiaddon). Archive SHA-256 was `db055686e64b7308e44992ccd367ac550cdd49d616029cf297b8e577aa8ba5d0`.

## Scope

Each release ran its own Anki desktop Python packages (`aqt` and `anki`) on Apple Silicon, macOS 14.3.1, Python 3.11.0 and Qt 6.8.1 with offscreen rendering. The default Qt 6.12.1 could not load on this macOS version. These runs used Anki’s real main window, add-on loader, profile manager, scheduler, collection operations, Qt event loop and sync code. Each had a temporary home and explicit Anki base folder. The harness disabled single-instance forwarding, startup update checks and sound setup. It extracted the archive into each disposable add-ons folder and generated synthetic notes and decks.

| Desktop version | Native day hook available | Deck browser polling | Reviewer polling | Restart after three days | Local sync and remote review |
| --- | --- | --- | --- | --- | --- |
| 23.10 | No | Pass | Pass | Pass | Pass |
| 24.11 | No | Pass | Pass | Pass | Pass |
| 25.07 | Yes | Pass | Pass | Pass | Pass |
| 26.11 | Yes | Pass | Pass | Pass | Pass |

## Checks and observations

- **Configuration.** The dialog listed only the two filtered decks. Saving one selection, reopening the dialog and cancelling a change preserved the original selection. Neither deck rebuilt on the selection day.
- **Rollover.** Changing the disposable collection’s rollover preference from 23 to 0 advanced the scheduler from day 6 to 7 without touching the system clock. The add-on’s unmodified 30-second timer moved the selected card after about 30 seconds on the deck browser and 29.6 seconds in the reviewer. The other card remained in its home deck. Emptying the selected deck and triggering another check, including the day hook where available, did not refill it that day.
- **Reviewer rendering.** The first 25.07 run logged a JavaScript error about `showQuestion` before the rebuild. I repeated the test on all versions with time for the webview to load. All four displayed the synthetic question before and after rebuilding, stayed in review, and logged no repeat of that error. Its cause remains unconfirmed.
- **Restart.** An initial attempt to simulate reopening by calling hooks after editing the open collection’s creation timestamp timed out on all four versions. That was an inadequate substitute for a real restart. Relaunching each test profile in a new process read the stored day 7 completion, saw scheduler day 10, and rebuilt the selected deck for day 10.
- **Sync.** Each desktop used a private Anki 26.11 sync server bound to loopback with temporary credentials and media sync disabled. The harness accepted the initial upload to the empty server. After rollover, rebuilding waited for sync. A successful incremental sync allowed the rebuild, and a repeated sync did not repeat it.
- **Second collection.** A second Anki collection downloaded the synthetic data, answered one new card Easy and synced the review. The desktop still had the old card. A deliberately invalid local sync key caused authentication failure and the rebuild stayed pending. After restoring the test credentials and syncing, the desktop retained the new due date, one repetition and one review history entry. Only the untouched matching card entered the filtered deck using the new-card search.
- **Regression suite.** All 23 automated tests passed separately.

## Limits

These results apply to the four tested Anki and Qt combinations. The installer UI, other operating systems, different bundled Qt builds, a real overnight sleep/wake cycle, public AnkiWeb, mobile clients and interaction with other add-ons were outside this test. No personal Anki data or account was used.
