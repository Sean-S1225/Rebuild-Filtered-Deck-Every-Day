# Rebuild Filtered Deck Every Day

An Anki desktop add-on that automatically rebuilds your chosen filtered decks
when the study day changes. It reuses each deck's existing search, limits,
ordering, and rescheduling settings.

## Installation

1. In Anki, open **Tools → Add-ons → Install from file**.
2. Select `dist/rebuild_filtered_daily.ankiaddon` from this project.
3. Restart Anki.
4. Open **Tools → Rebuild Filtered Deck Every Day…**, check the decks you
   want, and click **Save**. The add-on’s **Config** button opens the same window.

![Daily rebuild settings in Anki 26.11](docs/settings.png)

## Choosing decks and timing

- New selections start the next study day. **Cancel** discards edits. Only
  filtered decks appear. Settings are local to this installation and profile
  name. Deck IDs preserve selections and order when you rename a deck.
- Search by deck name. While searching, **Select visible** and **Clear visible**
  leave hidden selections alone. The count includes all checked decks.
- Clear the search, select a row, then use **Move up** or **Move down**.
  Checked decks run from top to bottom. The initial list is alphabetical.
  Anki can only place a card in one filtered deck at a time. The add-on
  rebuilds each deck individually and never empties the entire list first.
  A card held by another filtered deck may still be unavailable.
- **While reviewing** defaults to deferring all rebuilds until you leave the
  reviewer. This includes leaving a question open overnight. You can instead
  defer just the current card’s deck, or rebuild without waiting. The same
  setting applies to automatic and manual actions.

## Status and manual actions

The status column shows which decks are disabled, scheduled, waiting for
sync or review, failed, or rebuilt today. Successful runs show local time.
After upgrading, an older same-day record without a timestamp shows
**Scheduled tomorrow** until the next successful rebuild.

- **Rebuild Now** runs all checked decks, including those hidden by search
  or already rebuilt today. Use it to start immediately after installation.
- **Retry Failed** runs only checked decks that failed this study day in the
  current session. Select a failed row for error details. Close the dialog,
  fix the search in Anki, then return to Tools and retry. The initial warning
  gives you time to fix the problem. There is no immediate automatic retry.
- Both actions ask for confirmation and save your settings. Sync first if
  prompted. Successful manual rebuilds count for today. Deferred manual
  requests expire when the profile closes or the study day changes.

## Behavior

- Uses Anki's scheduler day, including your configured rollover hour.
- Checks every 30 seconds while a profile is open, including after sleep.
- Sync your phone first so its reviews reach AnkiWeb. Linked profiles wait
  for a successful desktop collection sync in the current study day and
  session. Enable startup auto-sync or press Sync. If sync spans rollover,
  sync again. Shutdown syncs do not trigger rebuilds.
- Failed or cancelled syncs, failed status checks, and outstanding sync
  requirements leave rebuilds pending. After a login error, sign back in
  and sync. The add-on remembers a linked profile even after logout or
  restart. This also applies to intentional logout. Profiles the add-on
  has never seen linked can rebuild offline.
- Catches up on profile open if Anki was closed at rollover. It rebuilds once
  for the current day, without replaying every missed day.
- Records successful rebuilds so reopening Anki does not repeat them that day.
  If saving fails, the add-on remembers completed rebuilds in memory and
  retries saving while the profile is open. Restarting before a successful
  save can lose that progress.
- Skips deleted decks. A failed deck is skipped for the rest of the study
  day while other selected decks continue. Reopen the profile to retry sooner.
- Uses Anki's background collection operations, including normal UI refresh
  and undo handling.

Targets modern Qt 6 Anki desktop (23.10+). AnkiMobile and AnkiDroid do not run
desktop add-ons. The add-on uses `day_did_change` when available (and
`on_day_rollover` on builds that provide it), plus its scheduler-day check.
Anki’s sync finish hook also fires on failure, and status can be cached.
During sync, the add-on temporarily wraps the active collection’s
`sync_collection` and `full_upload_or_download` methods to verify completion.
It removes the wrappers at sync finish or profile close. If it cannot verify
success, linked profiles keep waiting.

## Development

Run `python3 -m unittest discover -s tests -v` for scheduler regression tests.
Build the installation archive with `python3 build.py`. With Anki desktop
Python packages installed in a dedicated environment, run
`python3 tests/anki_smoke.py` to test the archive in a disposable profile.
It uses offscreen Qt and synthetic cards, including a deliberately invalid
search and a real 30-second timer tick. See [compatibility results](COMPATIBILITY_TESTS.md)
for the tested versions and scope.
