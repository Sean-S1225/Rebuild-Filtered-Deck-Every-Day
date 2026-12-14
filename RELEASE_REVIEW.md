# Rebuild Filtered Deck Every Day · release review

**Recommendation — hold the public release of 1.0.1.** The basic daily queue works in the test harness. Two paths can still allow a rebuild against stale desktop cards, despite the mobile-sync safeguard. Fix those first. Then isolate deck failures and make interrupted batches recover predictably. The most useful new feature is a per-deck status display with a safe retry action.

Reviewed December 14, 2026. This covers the working tree, including the uncommitted sync changes beyond `24692f9`. All line numbers below refer to that snapshot of [addon.py](rebuild_filtered_daily/addon.py).

## What I verified

- All 11 [existing tests](tests/test_rollover.py) passed with `python3 -m unittest discover -s tests -v`. Deck ID selection, same-day deduplication, normal profile isolation, and rejection of stale status callbacks are good foundations.
- I ran additional in-memory scenarios using those adapters. The observations below describe controller behavior. I checked the relevant Anki source separately. I did not run live Qt, contact AnkiWeb with an account, or modify a collection. No lost reviews were observed or demonstrated.
- The [archive](dist/rebuild_filtered_daily.ankiaddon) contains exactly the four expected root files, each byte-identical to source. Its layout follows [Anki’s packaging guidance](https://docs.ankiweb.net/addons/sharing). This verifies packaging only.
- The existing tests replace Anki modules, bypass initialization and hook registration, run rebuilds synchronously, and share a mutable config object even when the write is a no-op. The test named `test_mobile_reviews_are_downloaded_before_rebuild` checks ordering against a supplied status. It never downloads or compares a review.

## Bugs and release risks

### 1. High · A failed sync can still unlock rebuilding

**Lines 65–94 and 103–107.** Anki calls its completion handler even on error or cancellation. The add-on then interprets `NO_CHANGES` as proof that the attempt succeeded. With a locally clean collection, Anki can reuse a remote result for up to 300 seconds. A failed attempt can leave the earlier clean result intact. See [Anki’s error path](https://github.com/ankitects/anki/blob/main/qt/aqt/sync.py#L94-L128), [completion hook](https://github.com/ankitects/anki/blob/main/qt/aqt/main.py#L1107-L1118), and status cache in [23.10](https://github.com/ankitects/anki/blob/23.10/rslib/src/backend/sync.rs#L311-L338) and [main](https://github.com/ankitects/anki/blob/main/rslib/src/backend/sync.rs#L312-L348).

For example, desktop syncs at 3:58, the phone uploads a review at 3:59, the study day changes at 4:00, and desktop sync fails at 4:01. The earlier clean response can authorize moving cards whose latest reviews are still on the server. In the adapter, delivering the finish hook with a cached clean response queued both decks. The hook gives the controller no way to distinguish that input from success.

**Fix and test.** Require positive evidence of a completed collection sync for the profile and day. Investigate a supported success signal for each target version. Where the hook cannot provide one, keep the batch pending and offer a clear manual confirmation after a successful sync. Repeating the same status query immediately can hit the same cache. Test a clean cache followed by cancellation, network failure, and finally a successful download. Check actual card due dates and review history on both devices. Qualify the README’s mobile protection claim until verified.

### 2. High · Reopening after an authentication error bypasses the sync requirement

**Lines 44–51, 59–74 and 105–107.** [Anki clears credentials on authentication failure](https://github.com/ankitects/anki/blob/main/qt/aqt/sync.py#L68-L76). The controller remembers the prior login for the rest of that session. Opening the profile again resets the requirement from the now-empty credentials. I extended the existing authentication scenario in memory. Before close, zero calls. After reopening without logging in, both pending decks ran.

**Fix and test.** Persist the requirement per profile once linked. If credentials disappear, show “Sign in and sync” and let users who intentionally disconnected explicitly switch to offline rebuilding. Test a fresh controller reading saved settings after an auth failure, a successful re-login, and a genuinely local profile. Document how existing users with missing credentials choose their mode.

### 3. Medium · One bad deck can stop future checks for every deck

**Lines 120–139, 155–157 and 230–237.** A failing deck allows its healthy sibling to finish today, then stops the shared timer. In an open local profile that relies on polling, healthy decks can miss tomorrow. Conversely, other triggers still call `check()`. A second direct check produced calls **2, 3, 2**, including another warning for deck 2. The promised pause until reopening therefore depends on the trigger. The timer matters because [23.10’s rollover code](https://github.com/ankitects/anki/blob/23.10/qt/aqt/main.py#L508-L525) lacks the newer day hook.

**Fix and test.** Keep polling. Suppress repeat attempts and warnings for each failed deck for the current profile session and day. Clear suppression on explicit retry, reopen, or the next day. Test repeated sync and timer events, then advance a day without reopening. Verify the healthy deck still runs once. Show the underlying error and avoid prescribing search edits for every exception.

### 4. Medium · A batch can cross rollover with yesterday’s authorization

**Lines 100–114 and 120–161.** The status callback checks the day, but the rebuild queue captures it only once. I delayed the first operation, advanced the fake scheduler from day 11 to 12, and completed the queue. Both decks were recorded as day 11 and deck 2 was queued again on the next check. On a linked profile, the second deck could run before day 12’s sync. This mainly affects long or delayed batches near rollover.

**Fix and test.** Recheck the day before dispatching each deck. Stop stale batches and run the normal eligibility check again. For work already submitted, track the actual execution day where possible. If timing is ambiguous, surface that state before repeating a completed mutation. Test both local and linked profiles with delayed operations and a day change between decks.

### 5. Medium · A settings write error can disable all subsequent batches

**Lines 117–163.** Injecting an `OSError` from `writeConfig` after the first success left `busy=True`, skipped the next deck, and blocked even a close/reopen in the same application. [Anki writes the settings file directly](https://github.com/ankitects/anki/blob/main/qt/aqt/addons.py#L348-L352). A full disk or permissions problem can raise here. The deck has already changed when the write fails.

**Fix and test.** Make every exit release the batch safely, including synchronous dispatch errors. Distinguish “rebuilt but could not save” from a rebuild failure. Remember completed work in memory and retry saving without rebuilding. Use a config fake that returns independent copies and only commits successful writes. Verify recovery after restoring write access.

## Features worth adding

| Priority | User need | Suggested behavior |
| --- | --- | --- |
| First release | “Did it run?” | Show each selected deck’s state in Config, including scheduled for tomorrow, waiting for sync, completed, and failed. Include the last error and a Retry failed button that respects sync checks. Keep routine successes silent. |
| First release | “Can I finish studying first?” | Defer automatic changes during an active review and recheck eligibility when the user leaves the reviewer. Test rollover with a question and an answer on screen. |
| Next | “These filters overlap. Which deck gets the cards?” | Explain the current alphabetical order and let users set priority. Explain that cards already held by another filtered deck may remain unavailable. Order alone cannot guarantee ownership. |
| Next | “Can I try this without waiting overnight?” | Offer an explicit Rebuild selected now action with a summary, the same sync safeguards, and a clear indication that success counts for today. |
| Later | “I have dozens of decks.” | Add search, select visible, and clear visible. Preserve hidden selections and show a selected count. |

For accurate status, separate the first eligible day from the last successful rebuild. Config currently records today as a success when a deck is first selected (lines 213–220). That implements the promised delay but would make a “last rebuilt” label misleading. Existing records cannot reliably distinguish the two cases.

## Release checklist

1. Convert findings 1–5 into regression tests. Include a delayed success callback after a new sync starts. The generation guard can discard bookkeeping for a deck that already changed (lines 147–153). Verify whether Anki permits that sequence in the UI before treating it as a confirmed live bug.
2. Install the exact archive in disposable profiles on Qt 6 Anki 23.10 and a current stable release. Test startup, Save, Cancel, rename, delete, sleep through rollover, restart, and opening Config during a batch. Narrow the advertised version range if the oldest supported build fails.
3. Test linked and local profiles separately. Include manual sync, automatic startup sync, cancelled full sync, expired credentials, and shutdown. Use disposable synced data for the two-device test in finding 1. Confirm that the desktop rebuild itself reaches the phone after a subsequent sync.
4. Document that settings and daily completion records are local to each installation and keyed by profile name (lines 30–36). A profile rename loses the association, and two desktops can each rebuild the same synced deck. Recommend enabling automation on one desktop per collection. Test profile rename and name reuse before adding migration behavior.
5. Reduce idle work. Once eligible, every 30-second tick reads configuration and enumerates all decks on the UI thread (lines 38–42, 108–115). First check whether any enabled ID is due, then fetch only those decks and preserve ordering. Measure with a large collection before claiming a performance improvement.
6. Rebuild and compare the archive again after fixes. Include tested versions, sync instructions, recovery steps, and a support link in the listing. Choose a source license if publishing the repository for reuse.
