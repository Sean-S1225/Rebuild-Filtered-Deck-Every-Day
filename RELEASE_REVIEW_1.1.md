# AnkiWeb release review · 1.1.0

Reviewed [commit 6e5d23b](https://github.com/Sean-S1225/Rebuild-Filtered-Deck-Every-Day/tree/6e5d23b) on December 14, 2026.

**Hold publication.** An earlier desktop sync can authorize a rebuild after another device has uploaded a review. I reproduced a scheduling regression with both Rebuild Now and the default review deferral. This is the release blocker. I would also fix backward rollover handling before the first public upload.

## 1. High · A rebuild can overwrite a more recent review’s scheduling state

[Sync verification and deferral](rebuild_filtered_daily/addon.py#L168-L226) · [Manual requests and eligibility](rebuild_filtered_daily/addon.py#L286-L327) · [Confirmation](rebuild_filtered_daily/options.py#L257-L305)

The add-on verifies a particular sync, then remembers the scheduler day. For the rest of that day and session, the presence of credentials and a matching day are enough. The add-on never asks whether the server changed while the rebuild was waiting. Retry Failed shares this path.

### Reproduction and control

I used two synthetic Anki 26.11 collections, a temporary loopback-only Anki sync server, and the 1.1 controller with the repository’s adapters for GUI callbacks and operations. The backend performed the actual review, rebuild and sync. I ran two scenarios independently, each with and without an extra desktop sync.

1. Give desktop one new card and a filtered deck searching for `is:new`. Successfully sync desktop, then download the collection to the second client.
2. For the manual case, use a newly enabled deck. For the automatic case, make the deck due for rebuilding and keep desktop in review so the default policy defers it.
3. On the second client, answer Easy and sync. Confirm it now has one repetition and one review log entry. Leave desktop open with its earlier copy. Space the writes by more than a second so modification times differ.
4. On desktop, use Rebuild Now or leave review. Sync desktop, then the second client. In each control, sync desktop again immediately before triggering the rebuild.

| Desktop action | Desktop sync after the remote review | Result after both clients synced |
| --- | --- | --- |
| Rebuild Now | No | Both clients had a new card in the filtered deck, zero repetitions and one review log entry. |
| Rebuild Now | Yes | Both retained one repetition, the downloaded due date and one history entry. The card stayed outside the filter. |
| Resume after review | No | Both clients had a new card in the filtered deck, zero repetitions and one review log entry. |
| Resume after review | Yes | Both retained the reviewed card, its due date and one history entry outside the filter. |

The review log survived. The card’s scheduling state reverted. Anki [marks cards modified when rebuilding](https://github.com/ankitects/anki/blob/26.11/rslib/src/scheduler/filtered/mod.rs#L72-L140) and [merges card rows separately from review history](https://github.com/ankitects/anki/blob/26.11/rslib/src/sync/collection/chunks.rs#L168-L194). The prior compatibility test covered a remote review uploaded **before** the desktop sync that authorized rebuilding. The new test reverses that timing.

**Fix direction.** For linked profiles, bind authorization to a specific ready batch and successful collection sync for that profile, collection and account. A manual rebuild or retry should require a fresh sync for the request. If the reviewer delays work, obtain a fresh sync when the work becomes eligible. With current-deck deferral, only the ready subset may consume the first authorization. Avoid a sync loop if leaving review or receiving a sync callback triggers another check. If a fresh sync cannot run, keep the batch pending and show what the user needs to do. A cached status or short timeout alone cannot establish freshness. A review still on an offline phone cannot be downloaded, so keep the phone-first instructions.

**Release test.** Automate the four cases above, plus delayed Retry Failed, cancellation, failed authentication, and a sync that itself crosses rollover. Check both clients’ card type, due date, repetitions, deck membership and review log. A successful callback or an unchanged review count alone is insufficient.

## 2. Medium · Moving the study day backward triggers early and duplicate rebuilds

[Eligibility](rebuild_filtered_daily/addon.py#L302-L327) · [Completion record](rebuild_filtered_daily/addon.py#L391-L402)

The controller asks whether the current day differs from the previous day. It does not check which one is later. In a synthetic 26.11 collection I changed the rollover preference from 0 to 23 and back to 0, without moving the system clock. The scheduler reported days 7 → 6 → 7. An established deck rebuilt on all three checks. I emptied it between checks to make each refill observable. A newly enabled deck on day 7 also rebuilt on day 6, before its promised start.

**Fix direction.** Automatic eligibility should require a day later than both the enabling day and the last successful day when present. Preserve the ability to rebuild manually, but avoid moving the automatic completion marker backward. Handle a restored or replaced collection separately so an old future marker cannot silently block a new collection. Test day sequences 7 → 6 → 7 → 8 for established and newly enabled decks. Include a failed deck and explicit manual requests.

## 3. Medium · Two installation channels can register two schedulers

[Setup](rebuild_filtered_daily/addon.py#L445-L462) · [Manifest](rebuild_filtered_daily/manifest.json)

This is an upgrade risk from source inspection. The file install uses `rebuild_filtered_daily`. Anki’s [download path supplies the numeric AnkiWeb ID](https://github.com/ankitects/anki/blob/26.11/qt/aqt/addons.py#L1214-L1223) and [overrides the package name](https://github.com/ankitects/anki/blob/26.11/qt/aqt/addons.py#L460-L478). Both folders can therefore coexist. Each copy registers a Tools action, hooks and a timer, and reads separate settings. Assigning the controller to the same main-window attribute does not remove the first copy’s hooks. The new copy starts unconfigured. If users configure both, both can run.

**Before publishing.** Document disabling the file-installed copy and recording settings before switching to the AnkiWeb version. Test a numeric-folder install alongside the file version, in both load orders. Prefer a single-controller guard with an actionable warning or a tested conflict and migration plan. Do not delete existing settings automatically.

## 4. Lower priority · Recovery and UI edge cases

- **Intentional logout.** [The persistent sync requirement](rebuild_filtered_daily/addon.py#L114-L135) protects against auth failures but has no supported way back to offline use. I reproduced the indefinite “Waiting for sync” state after logout and reopening. This is documented behavior. At least distinguish “Sign in and sync” from “Waiting for sync.” Keep any offline override explicit and separate from authentication failure.
- **Current-deck mode.** [The queued worker](rebuild_filtered_daily/addon.py#L355-L389) guards entry into review, but a card change within review does not increment the epoch. In a delayed adapter operation, I changed the active card from deck 2 to deck 3 after queuing deck 3. Deck 3 still ran. I have not established that stock Anki permits that transition between two filtered decks in one review session. Verify this before treating it as a live defect. The [confirmation](rebuild_filtered_daily/options.py#L285-L288) also promises a wait until reviewer exit in both modes, while current-deck mode reevaluates the card on every tick.
- **Deleted deck overhead.** [The pending list](rebuild_filtered_daily/addon.py#L309-L334) enumerates and sorts all filtered decks every 30 seconds when even one stale enabled ID remains due. I observed three enumerations on three checks with just a deleted ID. Look up due IDs directly, then sort the survivors. Preserve selections during temporary sync or collection unavailability.

## Verification and publishing checklist

- All 33 unit tests passed. The [existing four-version report](COMPATIBILITY_TESTS.md) covers the 1.1 UI and normal scheduling paths. This review added backend probes on 26.11 and adapter probes. It did not repeat the full Qt matrix or use a personal profile, public AnkiWeb or a physical phone.
- The five root archive files matched source byte for byte. SHA-256 was `8cfe1f98d0d0b88fb06fb7f84310b12deea88810d0324f6ff4458c0dc5412d9c`. The archive layout agrees with [Anki’s sharing guidance](https://docs.ankiweb.net/addons/sharing). Upload acceptance has not been tested.
- Set the AnkiWeb release minimum to 23.10 and state the tested Qt 6 scope. Explain the default review delay, device sync order, and the file-to-AnkiWeb transition in the listing. Recommend one automating desktop per collection.
- After fixing the blocker, rerun the four-version tests on the rebuilt archive. Include the two-client conflict cases and an upgrade with both installation paths.
