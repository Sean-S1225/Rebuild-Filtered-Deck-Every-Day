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

If switching to an AnkiWeb installation, record your selections first.
The upload package declares a conflict with the file-installed copy so
Anki can disable it. Restart and reselect your decks in the new copy.
The old settings remain in the original add-on folder. If Anki reports
two active copies, disable the extra copy under **Tools → Add-ons**.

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
  defer just the current card’s deck, or rebuild without waiting. If the
  current deck changes before queued work starts, Anki checks eligibility
  again on the next pass. The same setting applies to automatic and manual
  actions. Linked profiles need a new sync once a deferred deck is ready.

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
- Both actions ask for confirmation and save your settings. For linked
  profiles, they start a fresh sync for ready decks. If media sync is still
  running, press **Sync** once it finishes. Successful manual rebuilds count
  for today. Pending requests expire on profile close or study-day change.

## Behavior

- Follows **Next day starts at** in Anki Preferences. The scheduler supplies
  the study day. Moving it backward does not reset the latest successful day
  or trigger an early rebuild. After replacing a collection with an older
  one, you can reset a deck’s schedule by unchecking it, saving, and enabling
  it again.
- Checks every 30 seconds while a profile is open, including after sleep.
- **Sync your phone first** so its reviews reach the server. A successful
  desktop sync authorizes only the decks ready for that batch. Enable
  startup auto-sync or press **Sync**. If sync spans rollover or if a deck
  was deferred, sync again when the deck is ready. Shutdown syncs never
  trigger rebuilds. Sync desktop again to send the rebuilt decks to your
  other devices. Use automation on one desktop per collection.
- Failed or cancelled syncs and failed or incomplete status checks leave the
  work pending. After a login error, sign back in and sync.
- Profiles that have never been linked can rebuild offline. If you permanently
  stopped syncing, sign out, open this add-on’s settings, select the offline
  checkbox, and confirm when saving. Doing so can overwrite newer reviews
  if you continue studying elsewhere. Signing back in restores sync protection.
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
Build both packages with `python3 build.py`. Use
`dist/rebuild_filtered_daily.ankiaddon` for file installs and
`dist/ankiweb-upload.ankiaddon` for submission to AnkiWeb. The upload
manifest includes the file-install conflict. The Python code is identical.

Run the following in a dedicated Python environment containing desktop Anki.
For the second command, supply the Python executable from an environment
with the Anki 26.11 sync server.

```sh
python3 tests/anki_smoke.py
python3 tests/anki_smoke.py --server-python /path/to/anki-26.11/bin/python
```

The offscreen tests create temporary profiles and synthetic cards. The
two-client tests start a private server on loopback. See the
[compatibility results](COMPATIBILITY_TESTS.md) for coverage and limits.

## License

This add-on is licensed under the [GNU Affero General Public License, version 3 only](LICENSE) (AGPL-3.0-only).
