"""Exercise scheduling with lightweight Anki adapters; no collection is touched."""
import importlib.util
from concurrent.futures import Future
from copy import deepcopy
from unittest.mock import Mock, patch
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest


def load_addon():
    for name in ("aqt", "aqt.operations", "aqt.operations.scheduling", "aqt.qt", "aqt.utils"):
        sys.modules[name] = ModuleType(name)
    sys.modules["aqt"].gui_hooks = SimpleNamespace()
    sys.modules["aqt.operations"].CollectionOp = None
    for name in (
        "QAction",
        "QDialogButtonBox",
        "QLabel",
        "QListWidget",
        "QListWidgetItem",
        "QTimer",
        "QVBoxLayout",
        "Qt",
    ):
        setattr(sys.modules["aqt.qt"], name, object)
    sys.modules["aqt.utils"].tooltip = Mock()
    sys.modules["aqt.utils"].showWarning = lambda *args, **kwargs: None
    path = Path(__file__).resolve().parents[1] / "rebuild_filtered_daily" / "addon.py"
    spec = importlib.util.spec_from_file_location("daily_addon", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


addon = load_addon()


class RolloverTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "profiles": {"A": {"enabled": ["2", "3", "99"], "last_rebuilt": {"2": 10, "3": 10}}}
        }
        self.decks = [
            {"id": 1, "name": "Normal", "dyn": 0},
            {"id": 2, "name": "Backlog", "dyn": 1},
            {"id": 3, "name": "Recent", "dyn": 1},
            {"id": 4, "name": "Disabled", "dyn": 1},
        ]
        self.calls = []
        self.fail = set()
        self.warnings = []
        addon.showWarning = lambda message, parent: self.warnings.append(message)
        addon.QTimer = Mock(side_effect=lambda mw: Mock())
        addon.QTimer.singleShot.side_effect = lambda delay, callback: callback()
        self.queued = []
        self.delay = False
        self.write_error = False
        self.dispatch_error = False
        self.auth = None
        self.sync_status = SimpleNamespace(required=0, NO_CHANGES=0)
        self.sync_callbacks = []
        self.mw = SimpleNamespace(
            state="deckBrowser",
            media_syncer=SimpleNamespace(is_syncing=lambda: False),
            on_sync_button_clicked=Mock(),
            pm=SimpleNamespace(name="A", sync_auth=lambda: self.auth),
            col=SimpleNamespace(
                sync_status=lambda auth: self.sync_status,
                sync_collection=Mock(return_value=SimpleNamespace(required=0, NO_CHANGES=0)),
                full_upload_or_download=Mock(return_value=None),
                sched=SimpleNamespace(today=11, rebuild_filtered_deck=self.rebuild),
                decks=SimpleNamespace(
                    all=lambda: self.decks,
                    get=lambda did, default: next((d for d in self.decks if d["id"] == did), None),
                ),
            ),
            addonManager=SimpleNamespace(
                getConfig=lambda _: deepcopy(self.config), writeConfig=self.write_config,
            ),
            taskman=SimpleNamespace(run_in_background=self.queue_status_check),
        )
        outer = self

        class Operation:
            def __init__(self, parent, run):
                self.run = run

            def success(self, callback):
                self.ok = callback
                return self

            def failure(self, callback):
                self.error = callback
                return self

            def run_in_background(self):
                if outer.dispatch_error:
                    outer.dispatch_error = False
                    raise RuntimeError("cannot dispatch")
                if outer.delay:
                    outer.queued.append(self)
                else:
                    self.execute()

            def execute(self):
                try:
                    result = self.run(outer.mw.col)
                except Exception as error:
                    self.error(error)
                else:
                    self.ok(result)

        addon.CollectionOp = Operation
        self.controller = addon.DailyRebuilder(self.mw)

    def write_config(self, module, config):
        if self.write_error:
            raise OSError("disk full")
        self.config = deepcopy(config)

    def rebuild(self, did):
        self.calls.append(did)
        if did in self.fail:
            raise ValueError("Invalid search")

    def finish_sync(self):
        self.mw.col.sync_collection(self.auth, True)
        self.controller.sync_finished()

    def successful_sync(self):
        self.controller.sync_started()
        self.finish_sync()
        self.finish_status_check()

    def queue_status_check(self, task, callback):
        self.sync_callbacks.append((task, callback))

    def finish_status_check(self, error=None):
        task, callback = self.sync_callbacks.pop(0)
        future = Future()
        if error:
            future.set_exception(error)
        else:
            future.set_result(task())
        callback(future)

    def test_linked_profile_waits_for_sync_and_clean_status(self):
        self.auth = object()
        self.controller.check()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.config["profiles"]["A"]["last_rebuilt"]["2"], 10)
        self.controller.sync_started()
        self.controller.check()
        self.assertEqual(self.calls, [])
        self.finish_sync()
        self.assertEqual(self.calls, [])
        self.finish_status_check()
        self.assertEqual(self.calls, [2, 3])
        self.controller.check()
        self.assertEqual(self.calls, [2, 3])
        self.controller.mw.col.sched.today = 12
        self.controller.check()
        self.assertEqual(self.calls, [2, 3])
        self.controller.sync_started()
        self.finish_sync()
        self.finish_status_check()
        self.assertEqual(self.calls, [2, 3, 2, 3])

    def test_failed_or_incomplete_sync_leaves_rebuild_pending(self):
        self.auth = object()
        for status in (1, 2):
            self.sync_status.required = status
            self.controller.sync_started()
            self.finish_sync()
            self.finish_status_check()
            self.controller.check()
            self.assertEqual(self.calls, [])
        self.controller.sync_started()
        self.finish_sync()
        self.finish_status_check(error=RuntimeError("Offline"))
        self.controller.check()
        self.assertEqual(self.calls, [])
        self.sync_status.required = 0
        self.controller.sync_started()
        self.finish_sync()
        self.finish_status_check()
        self.assertEqual(self.calls, [2, 3])

    def test_sync_status_callbacks_cannot_cross_sessions_or_days(self):
        self.auth = object()
        for invalidate in (
            lambda: self.controller.profile_closed(),
            lambda: setattr(self.controller.mw.pm, "name", "B"),
            lambda: setattr(self.controller.mw.col.sched, "today", 12),
            lambda: self.controller.sync_started(),
        ):
            self.controller.closing = False
            self.controller.mw.pm.name = "A"
            self.controller.mw.col.sched.today = 11
            self.controller.sync_started()
            self.finish_sync()
            invalidate()
            self.finish_status_check()
            self.assertEqual(self.calls, [])

    def test_shutdown_sync_does_not_rebuild(self):
        self.auth = object()
        self.controller.profile_closed()
        self.controller.sync_started()
        self.controller.sync_finished()
        self.assertEqual(self.sync_callbacks, [])
        self.assertEqual(self.calls, [])

    def test_auth_failure_does_not_enable_offline_rebuild(self):
        self.auth = object()
        self.controller.sync_started()
        self.auth = None  # Anki clears credentials on an authentication error.
        self.controller.sync_finished()
        self.controller.check()
        self.assertEqual(self.calls, [])

    def test_subsequent_same_day_sync_does_not_repeat_rebuild(self):
        self.auth = object()
        for _ in range(2):
            self.controller.sync_started()
            self.finish_sync()
            self.finish_status_check()
        self.assertEqual(self.calls, [2, 3])

    def test_cached_clean_status_cannot_authorize_failed_or_cancelled_sync(self):
        self.auth = object()
        col = self.mw.col
        original = col.sync_collection
        for error in (OSError("offline"), InterruptedError("cancelled")):
            original.side_effect = error
            self.controller.sync_started()
            with self.assertRaises(type(error)):
                col.sync_collection(self.auth, True)
            self.controller.sync_finished()
            self.assertIs(col.sync_collection, original)
            self.assertEqual(self.sync_callbacks, [])
            self.controller.check()
            self.assertEqual(self.calls, [])
        original.side_effect = None
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])

    def test_profile_close_restores_class_methods_and_invalidates_attempt(self):
        class Collection:
            sched = self.mw.col.sched

            def sync_collection(self, auth, sync_media):
                return SimpleNamespace(required=0, NO_CHANGES=0)

            def full_upload_or_download(self, **kwargs):
                pass

        self.auth = object()
        col = self.mw.col = Collection()
        self.controller.sync_started()
        self.assertIn("sync_collection", vars(col))
        col.sync_collection(self.auth, True)
        self.controller.profile_closed()
        self.assertEqual(vars(col), {})
        self.controller.sync_finished()
        self.assertEqual(self.sync_callbacks, [])

    def test_sync_spanning_rollover_does_not_authorize_next_day(self):
        self.auth = object()
        self.controller.sync_started()
        self.mw.col.sched.today += 1
        self.finish_sync()
        self.assertEqual(self.sync_callbacks, [])
        self.controller.check()
        self.assertEqual(self.calls, [])
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])

    def test_sync_between_mutation_and_callback_preserves_completed_deck(self):
        self.delay = True
        self.controller.check()
        op = self.queued.pop()
        result = op.run(self.mw.col)
        self.auth = object()
        self.controller.sync_started()
        op.ok(result)
        self.assertFalse(self.controller.busy)
        self.assertEqual(self.queued, [])
        self.delay = False
        self.finish_sync()
        self.finish_status_check()
        self.assertEqual(self.calls, [2, 3])

    def test_full_sync_requires_completed_transfer(self):
        self.auth = object()
        col = self.mw.col
        col.sync_collection.return_value.required = 2
        self.controller.sync_started()
        self.finish_sync()  # cancelled at the upload/download prompt
        self.assertEqual(self.sync_callbacks, [])
        for upload in (True, False):
            col.full_upload_or_download.side_effect = InterruptedError()
            self.controller.sync_started()
            col.sync_collection(self.auth, True)
            with self.assertRaises(InterruptedError):
                col.full_upload_or_download(auth=self.auth, upload=upload)
            self.controller.sync_finished()
            self.assertEqual(self.sync_callbacks, [])
        col.full_upload_or_download.side_effect = None
        self.controller.sync_started()
        col.sync_collection(self.auth, True)
        col.full_upload_or_download(auth=self.auth, upload=False)
        self.controller.sync_finished()
        self.finish_status_check()
        self.assertEqual(self.calls, [2, 3])

    def test_auth_requirement_survives_restart_and_is_profile_local(self):
        self.auth = object()
        self.controller.profile_opened()
        self.controller.sync_started()
        self.auth = None
        self.controller.sync_finished()
        self.controller.profile_closed()
        self.controller = addon.DailyRebuilder(self.mw)
        self.controller.profile_opened()
        self.assertEqual(self.calls, [])
        self.auth = object()
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])
        self.controller.profile_closed()
        self.mw.pm.name = "B"
        self.auth = None
        self.config["profiles"]["B"] = {"enabled": ["4"]}
        self.controller.profile_opened()
        self.assertEqual(self.calls, [2, 3, 4])

    def test_failure_suppression_is_per_deck_and_day(self):
        self.fail.add(2)
        self.controller.profile_opened()
        self.controller.check()
        self.controller.timer.stop.assert_not_called()
        self.assertEqual(self.calls, [2, 3])
        self.assertEqual(len(self.warnings), 1)
        self.mw.col.sched.today += 1
        self.controller.check()
        self.assertEqual(self.calls, [2, 3, 2, 3])
        self.fail.clear()
        self.controller.profile_closed()
        self.controller.profile_opened()
        self.assertEqual(self.calls, [2, 3, 2, 3, 2])

    def test_sync_does_not_retry_failed_deck_same_day(self):
        self.auth = object()
        self.fail.add(2)
        self.successful_sync()
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])
        self.assertEqual(len(self.warnings), 1)

    def test_linked_queued_rebuild_rechecks_day_before_mutation(self):
        self.auth = object()
        self.delay = True
        self.successful_sync()
        self.mw.col.sched.today += 1
        self.queued.pop().execute()
        self.assertFalse(self.controller.busy)
        self.controller.check()
        self.assertEqual(self.queued, [])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.warnings, [])
        self.delay = False
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])

    def test_rollover_between_execution_and_callback_stops_old_queue(self):
        self.delay = True
        self.controller.check()
        op = self.queued.pop()
        result = op.run(self.mw.col)
        self.mw.col.sched.today += 1
        op.ok(result)
        self.assertEqual(self.queued, [])
        self.assertEqual(self.config["profiles"]["A"]["last_rebuilt"], {"2": 11, "3": 10})
        self.delay = False
        self.controller.check()
        self.controller.check()
        self.assertEqual(self.calls, [2, 2, 3])

    def test_write_failure_retries_only_persistence_across_reopen(self):
        self.write_error = True
        self.controller.check()
        self.assertFalse(self.controller.busy)
        self.controller.profile_closed()
        self.controller.profile_opened()
        self.assertEqual(self.config["profiles"]["A"]["last_rebuilt"], {"2": 10, "3": 10})
        self.assertEqual(len(self.warnings), 1)
        self.write_error = False
        self.controller.check()
        self.assertEqual(self.config["profiles"]["A"]["last_rebuilt"], {"2": 11, "3": 11})
        self.assertEqual(self.calls, [2, 3])
        self.mw.col.sched.today += 1
        self.controller.check()
        self.assertEqual(self.calls, [2, 3, 2, 3])

    def test_dispatch_failure_releases_batch_and_runs_sibling(self):
        self.dispatch_error = True
        self.controller.check()
        self.assertFalse(self.controller.busy)
        self.assertEqual(self.calls, [3])
        self.assertIn("cannot dispatch", self.warnings[0])

    def test_rollover_rebuilds_only_enabled_existing_filtered_decks_once(self):
        self.controller.check()
        self.controller.check()
        self.assertEqual(self.calls, [2, 3])
        self.controller.mw.col.sched.today = 12
        self.controller.check()
        self.assertEqual(self.calls, [2, 3, 2, 3])

    def test_same_day_does_nothing(self):
        self.controller.mw.col.sched.today = 10
        self.controller.check()
        self.assertEqual(self.calls, [])

    def test_failure_does_not_mark_success_or_prevent_other_decks(self):
        self.fail.add(2)
        self.controller.check()
        self.assertEqual(self.calls, [2, 3])
        self.assertEqual(self.config["profiles"]["A"]["last_rebuilt"], {"2": 10, "3": 11})
        self.assertFalse(self.controller.busy)

    def test_profiles_are_isolated(self):
        self.controller.mw.pm.name = "B"
        self.controller.check()
        self.assertEqual(self.calls, [])

    def test_status_distinguishes_first_schedule_failure_and_completion(self):
        c = self.controller
        c.save_options(["2", "3", "4"], ["2", "3", "4"], "all")

        def status():
            _, settings = c.settings()
            return c.statuses(settings, settings["enabled"], "all", 11)

        self.assertEqual(status(), {"2": "Pending", "3": "Pending", "4": "Starts tomorrow"})
        self.fail.add(2)
        c.check()
        self.assertEqual(status()["2"], "Failed")
        self.assertIn("Invalid search", c.error_for("2", 11))
        self.assertRegex(status()["3"], r"^Rebuilt today · \d\d:\d\d$")
        self.assertEqual(status()["4"], "Starts tomorrow")
        self.assertEqual(self.calls, [2, 3])

    def test_legacy_same_day_marker_is_not_reported_as_confirmed_success(self):
        _, settings = self.controller.settings()
        states = self.controller.statuses(settings, ["2"], "all", 10)
        self.assertEqual(states["2"], "Scheduled tomorrow")

    def test_failed_retry_is_explicit_and_excludes_success_and_newly_due(self):
        c = self.controller
        self.fail.add(2)
        c.check()
        self.fail.clear()
        c.check()
        self.assertEqual(self.calls, [2, 3])
        self.config["profiles"]["A"]["enabled"].append("4")
        c.request(retry=True)
        self.assertEqual(self.calls, [2, 3, 2])
        self.assertFalse(c.failed)
        c.request(retry=True)
        self.assertEqual(self.calls, [2, 3, 2])

    def test_manual_rebuild_overrides_schedule_and_counts_for_today(self):
        c = self.controller
        c.save_options(["4"], ["4"], "all")
        c.check()
        self.assertEqual(self.calls, [])
        c.request()
        c.check()
        self.assertEqual(self.calls, [4])
        c.request()
        c.check()
        self.assertEqual(self.calls, [4, 4])
        self.mw.col.sched.today += 1
        c.check()
        self.assertEqual(self.calls, [4, 4, 4])

    def test_manual_and_retry_cannot_bypass_sync(self):
        self.auth = object()
        c = self.controller
        c.failed["2"] = (11, "bad search")
        c.request(retry=True)
        c.request()
        self.assertEqual(self.calls, [])
        self.assertEqual(c.statuses(c.settings()[1], ["2"], "all", 11)["2"], "Waiting for sync")
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])

    def test_default_defers_all_and_resumes_on_review_exit(self):
        self.mw.state = "review"
        self.controller.check()
        self.assertEqual(self.calls, [])
        self.mw.state = "overview"
        self.controller.state_changed("overview", "review")
        self.assertEqual(self.calls, [2, 3])

    def test_deferred_manual_request_survives_same_day_deduplication(self):
        c = self.controller
        c.check()
        self.mw.state = "review"
        self.mw.reviewer = SimpleNamespace(card=SimpleNamespace(did=2))
        c.save_options(["2", "3"], ["2", "3"], "current")
        c.request()
        self.assertEqual(self.calls, [2, 3, 3])
        self.mw.state = "deckBrowser"
        c.state_changed("deckBrowser", "review")
        c.check()
        self.assertEqual(self.calls, [2, 3, 3, 2])

    def test_review_begins_after_dispatch_before_execution(self):
        self.delay = True
        c = self.controller
        c.check()
        self.mw.state = "review"
        c.state_changed("review", "deckBrowser")
        self.queued.pop().execute()
        self.assertFalse(c.busy)
        self.assertFalse(self.calls)
        self.assertFalse(self.warnings)
        self.delay = False
        self.mw.state = "deckBrowser"
        c.state_changed("deckBrowser", "review")
        self.assertEqual(self.calls, [2, 3])

    def test_no_deferral_runs_during_review(self):
        self.mw.state = "review"
        self.config["profiles"]["A"]["defer"] = "none"
        self.controller.check()
        self.assertEqual(self.calls, [2, 3])

    def test_order_survives_rename_and_skips_disabled_and_deleted(self):
        c = self.controller
        c.save_options(["2", "3", "99"], ["4", "3", "99", "2"], "all")
        self.decks[2]["name"] = "Z"
        c.check()
        self.assertEqual(self.calls, [3, 2])

    def test_sync_permission_is_consumed_even_if_nothing_was_due(self):
        self.auth = object()
        self.mw.col.sched.today = 10
        self.successful_sync()
        self.controller.request()
        self.assertEqual(self.calls, [])
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])
        self.controller.request()
        self.assertEqual(self.calls, [2, 3])

    def test_manual_retry_sync_cannot_run_unrelated_due_decks(self):
        self.auth = object()
        self.mw.on_sync_button_clicked = self.successful_sync
        self.controller.failed["2"] = (11, "bad search")
        self.controller.request(retry=True)
        self.assertEqual(self.calls, [2])
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])

    def test_media_sync_does_not_authorize_or_launch_collection_sync(self):
        self.auth = object()
        self.mw.media_syncer.is_syncing = lambda: True
        self.controller.request()
        self.mw.on_sync_button_clicked.assert_not_called()
        self.assertFalse(self.calls)
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])

    def test_delayed_retry_requires_its_own_sync(self):
        self.auth = object()
        self.fail.add(2)
        self.successful_sync()
        self.fail.clear()
        self.controller.request(retry=True)
        self.assertEqual(self.calls, [2, 3])
        self.controller.sync_started()
        self.controller.sync_finished()  # cancelled
        self.controller.check()
        self.assertEqual(self.calls, [2, 3])
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3, 2])

    def test_deferred_subset_waits_for_sync_after_review(self):
        self.auth = object()
        self.mw.state = "review"
        self.mw.reviewer = SimpleNamespace(card=SimpleNamespace(did=2))
        self.config["profiles"]["A"]["defer"] = "current"
        self.successful_sync()
        self.assertEqual(self.calls, [3])
        self.mw.state = "deckBrowser"
        self.controller.state_changed("deckBrowser", "review")
        self.controller.check()
        self.assertEqual(self.calls, [3])
        self.successful_sync()
        self.assertEqual(self.calls, [3, 2])

    def test_review_ends_during_status_verification(self):
        self.auth = object()
        self.mw.state = "review"
        self.controller.sync_started()
        self.finish_sync()
        self.mw.state = "overview"
        self.controller.state_changed("overview", "review")
        self.finish_status_check()
        self.assertEqual(self.calls, [])
        self.successful_sync()
        self.assertEqual(self.calls, [2, 3])

    def test_different_account_cannot_use_sync_callback(self):
        self.auth = SimpleNamespace(hkey="first")
        self.controller.sync_started()
        self.finish_sync()
        self.auth = SimpleNamespace(hkey="second")
        self.finish_status_check()
        self.assertEqual(self.calls, [])

    def test_rollback_does_not_rebuild_or_lower_completion_marker(self):
        self.controller.check()
        self.mw.col.sched.today = 10
        self.controller.check()
        self.assertEqual(self.calls, [2, 3])
        self.controller.request()
        self.assertEqual(self.calls, [2, 3, 2, 3])
        self.assertEqual(self.config["profiles"]["A"]["last_rebuilt"], {"2": 11, "3": 11})
        for day in (11, 12):
            self.mw.col.sched.today = day
            self.controller.check()
        self.assertEqual(self.calls, [2, 3, 2, 3, 2, 3])

    def test_rollback_respects_start_day_and_failed_day(self):
        self.controller.save_options(["2", "4"], ["2", "4"], "all")
        self.fail.add(2)
        for day in (11, 9, 11, 12):
            self.mw.col.sched.today = day
            self.controller.check()
        self.assertEqual(self.calls, [2, 2, 4])

    def test_logout_requires_explicit_offline_choice_and_relink_restores_gate(self):
        c = self.controller
        self.auth = object()
        c.profile_opened()
        with self.assertRaises(ValueError):
            c.save_options(["2"], ["2"], "all", offline=True)
        self.auth = None
        c.profile_closed()
        c.profile_opened()
        self.assertEqual(c.statuses(c.settings()[1], ["2"], "all", 11)["2"], "Sign in and sync")
        c.save_options(["2"], ["2"], "all")
        c.check()
        self.assertEqual(self.calls, [])
        c.save_options(["2"], ["2"], "all", offline=True)
        c.profile_closed()
        c.profile_opened()
        self.assertEqual(self.calls, [2])
        self.auth = object()
        self.mw.col.sched.today = 12
        c.check()
        self.assertEqual(self.calls, [2])
        self.successful_sync()
        self.assertEqual(self.calls, [2, 2])

    def test_changed_question_invalidates_queued_current_deck(self):
        self.delay = True
        self.mw.state = "review"
        self.mw.reviewer = SimpleNamespace(card=SimpleNamespace(did=2))
        self.config["profiles"]["A"]["defer"] = "current"
        self.controller.check()
        self.mw.reviewer.card.did = 3
        self.controller.question_shown(self.mw.reviewer.card)
        self.queued.pop().execute()
        self.assertFalse(self.calls)
        self.assertFalse(self.controller.busy)
        self.delay = False
        self.controller.check()
        self.assertEqual(self.calls, [2])

    def test_deleted_id_never_triggers_full_listing_and_can_return(self):
        self.mw.col.decks.all = Mock(side_effect=AssertionError("full listing"))
        self.controller.check()
        self.controller.check()
        self.assertFalse(self.controller.busy)
        self.decks.append({"id": 99, "name": "Restored", "dyn": 1})
        self.controller.check()
        self.assertEqual(self.calls, [2, 3, 99])

    def test_duplicate_install_registers_one_controller_in_either_order(self):
        for first, second in (
            ("12345", "rebuild_filtered_daily"),
            ("rebuild_filtered_daily", "12345"),
        ):
            hooks = SimpleNamespace(
                **{
                    name: []
                    for name in (
                        "profile_did_open",
                        "profile_will_close",
                        "sync_will_start",
                        "sync_did_finish",
                        "state_did_change",
                        "reviewer_did_show_question",
                        "day_did_change",
                    )
                }
            )
            mw = SimpleNamespace(form=Mock(), addonManager=Mock())
            with patch.object(addon.aqt, "mw", mw, create=True), patch.object(
                addon, "gui_hooks", hooks
            ), patch.object(addon, "QAction", Mock()), patch.object(addon, "MODULE", first):
                addon.setup()
                controller = mw._rebuild_filtered_daily
                addon.MODULE = second
                addon.setup()
                self.assertIs(controller, mw._rebuild_filtered_daily)
                mw.form.menuTools.addAction.assert_called_once()
                self.assertTrue(all(len(hook) == 1 for hook in vars(hooks).values()))
                self.assertIn("Two copies", self.warnings[-1])

    def test_closed_collection_and_overlapping_checks_are_ignored(self):
        self.controller.busy = True
        self.controller.check()
        self.controller.busy = False
        self.controller.mw.col = None
        self.controller.check()
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
