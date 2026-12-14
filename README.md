# Rebuild Filtered Deck Every Day

An Anki desktop add-on that automatically rebuilds your chosen filtered decks
when the study day changes. It reuses each deck's existing search, limits,
ordering, and rescheduling settings.

## Installation

1. In Anki, open **Tools → Add-ons → Install from file**.
2. Select `dist/rebuild_filtered_daily.ankiaddon` from this project.
3. Restart Anki.
4. In **Tools → Add-ons**, select **Rebuild Filtered Deck Every Day** and click
   **Config**. Check the filtered decks you want and click **Save**.

Selections start on the next study day. Cancel discards changes. The list is
refreshed whenever Config opens; ordinary decks are excluded. Settings belong
to each Anki profile and use deck IDs, so renaming a deck preserves its toggle.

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
  and undo handling. Overlapping filters run in deck-name order; cards already
  in another filtered deck follow Anki's usual rebuild rules.

Targets modern Qt 6 Anki desktop (23.10+). AnkiMobile and AnkiDroid do not run
desktop add-ons. The add-on uses `day_did_change` when available (and
`on_day_rollover` on builds that provide it), plus its scheduler-day check.
Anki’s sync finish hook also fires on failure, and status can be cached.
During sync, the add-on temporarily wraps the active collection’s
`sync_collection` and `full_upload_or_download` methods to verify completion.
It removes the wrappers at sync finish or profile close. If it cannot verify
success, linked profiles keep waiting.

## Development

Run `python3 -m unittest discover -s tests -v` for scheduling tests using Anki
adapters. These verify rollover, deduplication, profile isolation, missing and
disabled decks, failures, sync gating, failed/incomplete syncs, and stale
callbacks. Live Anki/Qt behavior needs a manual smoke test:
install, select a filtered deck, reopen Config to confirm persistence, then
cross a study-day boundary and confirm its contents refresh only once after
sync. Also study on a phone, sync the phone, leave desktop unsynced until the
next day, then sync desktop: confirm the rebuild uses the downloaded due dates.
Try a failed/cancelled sync and closing the profile during sync as well.

To rebuild the installation archive:

```sh
python3 build.py
```
