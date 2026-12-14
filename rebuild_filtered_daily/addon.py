from __future__ import annotations

from collections import deque
from datetime import datetime
from functools import wraps

import aqt
from aqt import gui_hooks
from aqt.operations import CollectionOp
from aqt.qt import QAction, QTimer
from aqt.utils import showWarning, tooltip

MODULE = __package__


class StaleBatch(Exception):
    """The queued operation lost authorization before it started."""


class SyncAttempt:
    """Observe this collection only, between Anki's two sync hooks."""

    def __init__(self, col, auth, ready):
        self.auth = auth
        self.ready = ready
        self.col = col
        self.day = col.sched.today
        self.succeeded = False
        self.observers = []

    def observe(self, name, *, full=False):
        original = getattr(self.col, name)
        had_override = name in vars(self.col)

        @wraps(original)
        def observed(*args, **kwargs):
            self.succeeded = False
            result = original(*args, **kwargs)
            # Exceptions (including cancellation) never reach this point.
            # A request for full sync is incomplete until that call returns.
            self.succeeded = full or (
                hasattr(result, "NO_CHANGES")
                and getattr(result, "required", None) == result.NO_CHANGES
            )
            return result

        setattr(self.col, name, observed)
        self.observers.append((name, observed, original, had_override))

    def restore(self):
        for name, observed, original, had_override in self.observers:
            if getattr(self.col, name, None) is observed:
                if had_override:
                    setattr(self.col, name, original)
                else:
                    delattr(self.col, name)
        self.observers.clear()


class DailyRebuilder:
    def __init__(self, mw):
        self.mw = mw
        self.busy = False
        self.closing = False
        self.syncing = False
        self.requires_sync = False
        self.sync_generation = 0
        self.attempt = None
        self.failed = {}
        self.requested = {}
        self.manual_targets = None
        self.review_epoch = 0
        self.dialog = None
        # Retain unsaved changes across profile switches in this process.
        self.unsaved = {}
        self.timer = QTimer(mw)
        self.timer.setInterval(30_000)
        self.timer.timeout.connect(self.check)

    def settings(self):
        config = self.mw.addonManager.getConfig(MODULE) or {}
        profiles = config.setdefault("profiles", {})
        settings = profiles.setdefault(self.mw.pm.name, {"enabled": [], "last_rebuilt": {}})
        return config, settings

    def filtered_decks(self, order=(), ids=None):
        decks = self.mw.col.decks
        candidates = (
            decks.all()
            if ids is None
            else (decks.get(int(did), default=False) for did in ids if did.isdecimal())
        )
        rank = {str(did): i for i, did in enumerate(order)}
        return sorted(
            (d for d in candidates if d and d.get("dyn")),
            key=lambda d: (rank.get(str(d["id"]), len(order)), d["name"].casefold(), d["id"]),
        )

    def save_progress(self, profile):
        changes = self.unsaved.get(profile)
        if not changes:
            return
        try:
            config, settings = self.settings()
            if changes.get("requires_sync"):
                settings["requires_sync"] = True
            for key in ("last_rebuilt", "completed_at"):
                settings.setdefault(key, {}).update(changes.get(key, {}))
            self.mw.addonManager.writeConfig(MODULE, config)
        except Exception as error:
            if not changes.get("warned"):
                changes["warned"] = True
                showWarning(
                    "Could not save daily rebuild settings. Completed rebuilds "
                    "will be remembered in this session. Anki will retry saving "
                    "while this profile is open.\n\n" + str(error),
                    parent=self.mw,
                )
        else:
            del self.unsaved[profile]

    def remember_account(self):
        if self.mw.pm.sync_auth() and not self.requires_sync:
            self.requires_sync = True
            profile = self.mw.pm.name
            self.unsaved.setdefault(profile, {})["requires_sync"] = True
            self.save_progress(profile)

    def profile_opened(self):
        self.closing = False
        self.syncing = False
        self.failed.clear()
        self.requested.clear()
        _, settings = self.settings()
        self.requires_sync = bool(
            settings.get("requires_sync")
            or self.unsaved.get(self.mw.pm.name, {}).get("requires_sync")
        )
        self.remember_account()
        self.sync_generation += 1
        self.timer.start()
        QTimer.singleShot(0, self.check)

    def end_attempt(self):
        attempt, self.attempt = self.attempt, None
        if attempt:
            attempt.restore()
        return attempt

    def profile_closed(self):
        self.closing = True
        if self.dialog:
            self.dialog.reject()
        self.end_attempt()
        self.sync_generation += 1
        self.timer.stop()

    def sync_started(self):
        self.end_attempt()
        self.syncing = True
        self.sync_generation += 1
        if self.closing or not self.mw.col or not self.mw.pm.name:
            return
        self.remember_account()
        # Snapshot eligible work before syncing. A request made later or a
        # deck deferred at this point must wait for a new collection sync.
        day = self.mw.col.sched.today
        _, settings = self.settings()
        ready = self.eligible(settings, day)
        if self.manual_targets is not None:
            ready.intersection_update(self.manual_targets)
        self.attempt = SyncAttempt(self.mw.col, self.mw.pm.sync_auth(), ready)
        try:
            self.attempt.observe("sync_collection")
            self.attempt.observe("full_upload_or_download", full=True)
        except (AttributeError, TypeError):
            # An incompatible API must not interrupt Anki's own sync.
            self.end_attempt()

    def sync_finished(self):
        attempt = self.end_attempt()
        self.syncing = False
        if (
            self.closing
            or not attempt
            or not attempt.succeeded
            or self.mw.col is not attempt.col
            or not self.mw.pm.name
        ):
            return
        col, profile = self.mw.col, self.mw.pm.name
        generation = self.sync_generation
        day = col.sched.today
        auth = self.mw.pm.sync_auth()
        if not auth or not self.same_account(auth, attempt.auth) or day != attempt.day:
            return

        def verified(future):
            # Status can be cached. Use it only as a secondary veto.
            try:
                status = future.result()
            except Exception:
                return
            if (
                self.closing
                or self.syncing
                or self.sync_generation != generation
                or self.mw.col is not col
                or self.mw.pm.name != profile
                or col.sched.today != day
            ):
                return
            if status.required == status.NO_CHANGES:
                # Never store a day-long permission. Only this callback can
                # start the subset that was ready when this sync began.
                self.check(only=attempt.ready, verified_auth=auth)

        self.mw.taskman.run_in_background(lambda: col.sync_status(auth), verified)

    def state_changed(self, state, old):
        if state == "review":
            self.review_epoch += 1
        elif old == "review":
            QTimer.singleShot(0, self.review_ended)

    def review_ended(self):
        if self.closing or self.syncing or not self.mw.col or not self.mw.pm.name:
            return
        if self.requires_sync:
            _, settings = self.settings()
            ready = self.eligible(settings, self.mw.col.sched.today)
            if ready and self.filtered_decks(ids=ready):
                tooltip(
                    "Sync to rebuild deferred filtered decks."
                    if self.mw.pm.sync_auth()
                    else "Sign in and sync to rebuild filtered decks.",
                    parent=self.mw,
                )
        else:
            self.check()

    def question_shown(self, card):
        # Invalidate current-deck work queued before this question appeared.
        # The collection worker must not read Qt reviewer state directly.
        self.review_epoch += 1

    def deferred(self, mode):
        """Return a predicate using only a snapshot of the reviewer on the GUI thread."""
        if self.mw.state != "review" or mode == "none":
            return lambda did: False
        if mode == "current":
            card = getattr(self.mw.reviewer, "card", None)
            current = str(card.did if card else self.mw.col.decks.get_current_id())
            return lambda did: did == current
        return lambda did: True

    @staticmethod
    def same_account(left, right):
        # Anki creates a new SyncAuth object on every call. Redirects can
        # change its endpoint, but the account key must remain unchanged.
        return bool(left and right and getattr(left, "hkey", left) == getattr(right, "hkey", right))

    def sync_status_label(self):
        return "Waiting for sync" if self.mw.pm.sync_auth() else "Sign in and sync"

    def progress(self, settings, key):
        saved = dict(settings.get(key, {}))
        saved.update(self.unsaved.get(self.mw.pm.name, {}).get(key, {}))
        return saved

    def error_for(self, did, day):
        failed = self.failed.get(did)
        return failed[1] if failed and failed[0] == day else None

    def statuses(self, settings, selected, mode, day):
        last = self.progress(settings, "last_rebuilt")
        times = self.progress(settings, "completed_at")
        enabled = set(map(str, settings.get("enabled", [])))
        waiting = self.sync_status_label() if self.requires_sync else None
        defer = self.deferred(mode)
        result = {}
        for did in selected:
            if self.requested.get(did) == day:
                status = "Waiting for review" if defer(did) else (waiting or "Queued")
            elif did not in enabled:
                status = "Starts tomorrow"
            elif self.error_for(did, day):
                status = "Failed"
            elif last.get(did) == day:
                status = "Rebuilt today · " + times[did] if times.get(did) else "Scheduled tomorrow"
            elif settings.get("enabled_on", {}).get(did) == day:
                status = "Starts tomorrow"
            elif not self.due(did, day, last, settings.get("enabled_on", {})):
                status = "Waiting for next study day"
            elif defer(did):
                status = "Waiting for review"
            else:
                status = waiting or "Pending"
            result[did] = status
        return result

    def save_options(self, selected, order, mode, *, offline=False):
        if offline and self.mw.pm.sync_auth():
            raise ValueError("This profile is linked. Sign out before enabling offline rebuilds.")
        requires_sync = not offline and (self.requires_sync or bool(self.mw.pm.sync_auth()))
        config, current = self.settings()
        previous = set(map(str, current.get("enabled", [])))
        day = self.mw.col.sched.today
        keep = previous.intersection(selected)
        for key in ("last_rebuilt", "completed_at", "enabled_on"):
            current[key] = {
                did: value for did, value in self.progress(current, key).items() if did in keep
            }
        for did in set(selected) - previous:
            current["enabled_on"][did] = day
        current.update(enabled=selected, order=order, defer=mode, requires_sync=requires_sync)
        self.mw.addonManager.writeConfig(MODULE, config)
        self.requires_sync = requires_sync
        self.unsaved.pop(self.mw.pm.name, None)
        for did in previous - set(selected):
            self.failed.pop(did, None)
            self.requested.pop(did, None)

    def request(self, retry=False):
        """Keep explicit requests until they can run in this profile and study day."""
        _, settings = self.settings()
        day = self.mw.col.sched.today
        targets = {str(did) for did in settings.get("enabled", [])}
        if retry:
            targets = {did for did in targets if self.error_for(did, day)}
        self.requested.update(dict.fromkeys(targets, day))
        self.check(only=targets)
        if not self.requires_sync or not self.mw.pm.sync_auth() or self.syncing:
            return
        ready = self.eligible(settings, day).intersection(targets)
        if not ready:
            return
        if self.mw.media_syncer.is_syncing():
            tooltip("Press Sync when media sync finishes to rebuild.", parent=self.mw)
            return
        # Sync starts synchronously from Anki's button handler. In particular
        # a retry must not pick up unrelated overdue decks on the same sync.
        self.manual_targets = ready
        try:
            self.mw.on_sync_button_clicked()
        finally:
            self.manual_targets = None

    def due(self, did, today, last, starts):
        # A preference or timezone change can move the scheduler backward.
        return (
            last.get(did, -1) < today
            and starts.get(did, -1) < today
            and self.failed.get(did, (-1, ""))[0] < today
        )

    def eligible(self, settings, today):
        last = self.progress(settings, "last_rebuilt")
        starts = settings.get("enabled_on", {})
        defer = self.deferred(settings.get("defer", "all"))
        return {
            did
            for did in map(str, settings.get("enabled", []))
            if not defer(did)
            and (self.requested.get(did) == today or self.due(did, today, last, starts))
        }

    def check(self, *_args, only=None, verified_auth=None):
        if self.busy or self.closing or self.syncing or not self.mw.col or not self.mw.pm.name:
            return
        col = self.mw.col
        profile = self.mw.pm.name
        generation = self.sync_generation
        today = col.sched.today
        self.requested = {did: day for did, day in self.requested.items() if day == today}
        self.save_progress(profile)
        self.remember_account()
        if self.requires_sync and not self.same_account(verified_auth, self.mw.pm.sync_auth()):
            return
        _, settings = self.settings()
        mode = settings.get("defer", "all")
        due = self.eligible(settings, today)
        if only is not None:
            due.intersection_update(only)
        if not due:
            return
        pending = deque(
            (d["id"], d["name"]) for d in self.filtered_decks(settings.get("order", []), due)
        )
        if not pending:
            return
        previous = self.progress(settings, "last_rebuilt")
        self.busy = True
        errors = []

        def authorized():
            return not self.closing and not self.syncing and self.sync_generation == generation

        def active():
            return (
                authorized()
                and self.mw.col is col
                and self.mw.pm.name == profile
                and (
                    not self.requires_sync
                    or self.same_account(verified_auth, self.mw.pm.sync_auth())
                )
            )

        def finish():
            self.busy = False
            if errors and active():
                showWarning(
                    "Some filtered decks could not be rebuilt:\n\n"
                    + "\n".join(errors)
                    + "\n\nAfter fixing the problem, open Tools → Rebuild Filtered Deck Every Day "
                    "and choose Retry Failed.",
                    parent=self.mw,
                )

        def advance():
            try:
                while pending and active():
                    if col.sched.today != today:
                        break
                    did, name = pending.popleft()
                    _, current = self.settings()
                    deck = col.decks.get(did, default=False)
                    if (
                        str(did) in {str(i) for i in current.get("enabled", [])}
                        and not self.deferred(current.get("defer", "all"))(str(did))
                        and deck
                        and deck.get("dyn")
                    ):
                        dispatch(did, name)
                        return
            except Exception:
                self.busy = False
                raise
            finish()

        def dispatch(did, name):
            epoch = self.review_epoch

            def run(collection):
                # CollectionOp resolves the collection on its worker. Recheck
                # eligibility here in case the queue waited across rollover.
                if (
                    collection is not col
                    or not authorized()
                    or collection.sched.today != today
                    or (mode != "none" and epoch != self.review_epoch)
                ):
                    raise StaleBatch()
                return collection.sched.rebuild_filtered_deck(did)

            def success(_result):
                # A successful mutation still counts if a sync began while
                # its callback was waiting on the main thread.
                progress = self.unsaved.setdefault(profile, {})
                if previous.get(str(did), -1) <= today:
                    progress.setdefault("last_rebuilt", {})[str(did)] = today
                    progress.setdefault("completed_at", {})[str(did)] = datetime.now().strftime(
                        "%H:%M"
                    )
                if self.mw.pm.name == profile and self.mw.col is col:
                    self.failed.pop(str(did), None)
                    self.requested.pop(str(did), None)
                if not self.closing and self.mw.col is col and self.mw.pm.name == profile:
                    self.save_progress(profile)
                advance()

            def failure(error):
                if isinstance(error, StaleBatch) or not active():
                    finish()
                    return
                self.requested.pop(str(did), None)
                self.failed[str(did)] = (today, str(error) or type(error).__name__)
                errors.append(f"{name}: {error}")
                advance()

            try:
                CollectionOp(self.mw, run).success(success).failure(failure).run_in_background()
            except Exception as error:
                failure(error)

        advance()

    def configure(self):
        from .options import Options

        if not self.mw.col or self.closing or self.syncing:
            showWarning(
                "Open a profile and finish syncing before configuring decks.", parent=self.mw
            )
            return
        if self.dialog:
            self.dialog.raise_()
            return
        self.dialog = Options(self)
        try:
            if not self.dialog.exec():
                return
            action = self.dialog.action
        finally:
            self.dialog.deleteLater()
            self.dialog = None
        if action:
            self.request(retry=action == "retry")
        else:
            QTimer.singleShot(0, self.check)


def setup():
    mw = aqt.mw
    existing = getattr(mw, "_rebuild_filtered_daily", None)
    if existing is not None:
        mw.addonManager.setConfigAction(MODULE, existing.configure)
        QTimer.singleShot(
            0,
            lambda: showWarning(
                "Two copies of Rebuild Filtered Deck Every Day are enabled. Only the first "
                "was started. Disable the extra copy in Tools → Add-ons and restart Anki. "
                "Check your selections in the remaining copy.",
                parent=mw,
            ),
        )
        return
    controller = DailyRebuilder(mw)
    # Keep the controller and its timer alive for the application's lifetime.
    mw._rebuild_filtered_daily = controller
    mw.addonManager.setConfigAction(MODULE, controller.configure)
    action = QAction("Rebuild Filtered Deck Every Day…", mw)
    action.triggered.connect(controller.configure)
    mw.form.menuTools.addAction(action)
    gui_hooks.reviewer_did_show_question.append(controller.question_shown)
    gui_hooks.state_did_change.append(controller.state_changed)
    gui_hooks.profile_did_open.append(controller.profile_opened)
    gui_hooks.profile_will_close.append(controller.profile_closed)
    gui_hooks.sync_will_start.append(controller.sync_started)
    gui_hooks.sync_did_finish.append(controller.sync_finished)
    for hook_name in ("day_did_change", "on_day_rollover"):
        rollover = getattr(gui_hooks, hook_name, None)
        if rollover is not None:
            rollover.append(controller.check)
