from __future__ import annotations

from collections import deque
from functools import wraps

import aqt
from aqt import gui_hooks
from aqt.operations import CollectionOp
from aqt.qt import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QTimer,
    QVBoxLayout,
    Qt,
)
from aqt.utils import showWarning

MODULE = __package__


class StaleBatch(Exception):
    """The queued operation lost authorization before it started."""


class SyncAttempt:
    """Observe this collection only, between Anki's two sync hooks."""

    def __init__(self, col):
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
        self.synced_day = None
        self.requires_sync = False
        self.sync_generation = 0
        self.attempt = None
        self.failed = {}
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

    def filtered_decks(self):
        return sorted(
            (d for d in self.mw.col.decks.all() if d.get("dyn")),
            key=lambda d: (d["name"].casefold(), d["id"]),
        )

    def save_progress(self, profile):
        changes = self.unsaved.get(profile)
        if not changes:
            return
        try:
            config, settings = self.settings()
            if changes.get("requires_sync"):
                settings["requires_sync"] = True
            settings.setdefault("last_rebuilt", {}).update(changes.get("last_rebuilt", {}))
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
        self.synced_day = None
        self.failed.clear()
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
        self.end_attempt()
        self.synced_day = None
        self.sync_generation += 1
        self.timer.stop()

    def sync_started(self):
        self.end_attempt()
        self.syncing = True
        self.synced_day = None
        self.sync_generation += 1
        if self.closing or not self.mw.col or not self.mw.pm.name:
            return
        self.remember_account()
        self.attempt = SyncAttempt(self.mw.col)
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
        if not auth or day != attempt.day:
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
                self.synced_day = day
                self.check()

        self.mw.taskman.run_in_background(lambda: col.sync_status(auth), verified)

    def check(self, *_args):
        if self.busy or self.closing or self.syncing or not self.mw.col or not self.mw.pm.name:
            return
        col = self.mw.col
        profile = self.mw.pm.name
        generation = self.sync_generation
        today = col.sched.today
        self.save_progress(profile)
        self.remember_account()
        if self.requires_sync and (self.synced_day != today or not self.mw.pm.sync_auth()):
            return
        _, settings = self.settings()
        enabled = {str(did) for did in settings.get("enabled", [])}
        last = dict(settings.get("last_rebuilt", {}))
        last.update(self.unsaved.get(profile, {}).get("last_rebuilt", {}))
        due = {did for did in enabled if last.get(did) != today and self.failed.get(did) != today}
        if not due:
            return
        pending = deque((d["id"], d["name"]) for d in self.filtered_decks() if str(d["id"]) in due)
        self.busy = True
        errors = []

        def authorized():
            return not self.closing and not self.syncing and self.sync_generation == generation

        def active():
            return authorized() and self.mw.col is col and self.mw.pm.name == profile

        def finish():
            self.busy = False
            if errors and active():
                showWarning(
                    "Some filtered decks could not be rebuilt:\n\n"
                    + "\n".join(errors)
                    + "\n\nReopen the profile to retry, or wait until the next study day.",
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
            def run(collection):
                # CollectionOp resolves the collection on its worker. Recheck
                # eligibility here in case the queue waited across rollover.
                if collection is not col or not authorized() or collection.sched.today != today:
                    raise StaleBatch()
                return collection.sched.rebuild_filtered_deck(did)

            def success(_result):
                # A successful mutation still counts if a sync began while
                # its callback was waiting on the main thread.
                self.unsaved.setdefault(profile, {}).setdefault("last_rebuilt", {})[
                    str(did)
                ] = today
                if not self.closing and self.mw.col is col and self.mw.pm.name == profile:
                    self.save_progress(profile)
                advance()

            def failure(error):
                if isinstance(error, StaleBatch) or not active():
                    finish()
                    return
                self.failed[str(did)] = today
                errors.append(f"{name}: {error}")
                advance()

            try:
                CollectionOp(self.mw, run).success(success).failure(failure).run_in_background()
            except Exception as error:
                failure(error)

        advance()

    def configure(self):
        if not self.mw.col:
            showWarning("Open a profile before configuring filtered decks.", parent=self.mw)
            return
        col = self.mw.col
        profile = self.mw.pm.name
        _, settings = self.settings()
        enabled = {str(did) for did in settings.get("enabled", [])}
        dialog = QDialog(self.mw)
        dialog.setWindowTitle("Rebuild Filtered Deck Every Day")
        dialog.resize(500, 400)
        layout = QVBoxLayout(dialog)
        label = QLabel(
            "Choose the filtered decks to rebuild each study day.\n"
            "Uses your rollover time in Anki Preferences.\n"
            "Profiles linked to AnkiWeb wait for a sync each day.\n"
            "New selections start rebuilding on the next study day."
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        listing = QListWidget()
        layout.addWidget(listing)
        decks = self.filtered_decks()
        if not decks:
            layout.addWidget(QLabel("No filtered decks yet. Create one in Anki first."))
        for deck in decks:
            item = QListWidgetItem(deck["name"], listing)
            item.setData(Qt.ItemDataRole.UserRole, str(deck["id"]))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if str(deck["id"]) in enabled else Qt.CheckState.Unchecked
            )
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if not dialog.exec():
            return
        if self.mw.col is not col or self.mw.pm.name != profile:
            return
        selected = [
            listing.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(listing.count())
            if listing.item(i).checkState() == Qt.CheckState.Checked
        ]
        config, current = self.settings()
        last = dict(current.get("last_rebuilt", {}))
        last.update(self.unsaved.get(profile, {}).get("last_rebuilt", {}))
        if self.requires_sync:
            current["requires_sync"] = True
        today = col.sched.today
        current["enabled"] = selected
        current["last_rebuilt"] = {
            did: last.get(did, today) if did in enabled else today for did in selected
        }
        try:
            self.mw.addonManager.writeConfig(MODULE, config)
        except Exception as error:
            showWarning(f"Could not save deck selections.\n\n{error}", parent=self.mw)
        else:
            self.unsaved.pop(profile, None)


def setup():
    mw = aqt.mw
    controller = DailyRebuilder(mw)
    # Keep the controller and its timer alive for the application's lifetime.
    mw._rebuild_filtered_daily = controller
    mw.addonManager.setConfigAction(MODULE, controller.configure)
    gui_hooks.profile_did_open.append(controller.profile_opened)
    gui_hooks.profile_will_close.append(controller.profile_closed)
    gui_hooks.sync_will_start.append(controller.sync_started)
    gui_hooks.sync_did_finish.append(controller.sync_finished)
    for hook_name in ("day_did_change", "on_day_rollover"):
        rollover = getattr(gui_hooks, hook_name, None)
        if rollover is not None:
            rollover.append(controller.check)
