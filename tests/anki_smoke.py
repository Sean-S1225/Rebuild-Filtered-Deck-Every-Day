"""Run with a desktop Anki Python environment. No existing profile is opened."""
import importlib
import os
import secrets
import socket
from contextlib import contextmanager
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from zipfile import ZipFile

archive = Path(__file__).resolve().parents[1] / "dist" / "rebuild_filtered_daily.ankiaddon"


@contextmanager
def server(home, python, env):
    """Serve an empty collection on loopback only, never on a public interface."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    token = secrets.token_hex(16)
    env.update(TEST_PORT=str(port), TEST_TOKEN=token)
    server_env = {k: v for k, v in env.items() if not k.startswith("SYNC_")}
    server_env.update(
        SYNC_BASE=str(home / "server"),
        SYNC_USER1="test:" + token,
        SYNC_HOST="127.0.0.1",
        SYNC_PORT=str(port),
    )
    process = subprocess.Popen([python, "-I", "-m", "anki.syncserver"], env=server_env, cwd=home)
    try:
        for _ in range(100):
            assert process.poll() is None
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("Local server failed to start")
        yield
    finally:
        process.terminate()
        process.wait(5)


def run(scenario, python=None):
    with tempfile.TemporaryDirectory(prefix="daily-smoke-") as folder:
        home = Path(folder).resolve()
        env = dict(
            os.environ,
            TZ="UTC" if time.gmtime().tm_hour != 23 else "Etc/GMT+5",
            HOME=str(home),
            CFFIXED_USER_HOME=str(home),
            ANKI_BASE=str(home / "base"),
            TMPDIR=str(home),
            QT_QPA_PLATFORM="offscreen",
            QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu",
            LANG="en_US.UTF-8",
            LC_ALL="en_US.UTF-8",
        )

        def launch():
            subprocess.run(
                [sys.executable, "-I", "-u", str(Path(__file__).resolve()), "--child", scenario],
                cwd=home,
                env=env,
                check=True,
                timeout=100,
            )

        if python:
            with server(home, python, env):
                launch()
        else:
            launch()


def exercise(scenario):
    home = Path.cwd()
    base = home / "base"
    assert home.name.startswith("daily-smoke-") and home == Path.home() and not base.exists()
    # Exercise both a file install and the numeric folder used by AnkiWeb.
    linked = scenario in ("manual", "retry", "deferred")
    module = "123456789" if linked else "rebuild_filtered_daily"
    build = archive.with_name("ankiweb-upload.ankiaddon") if linked else archive
    dest = base / "addons21" / module
    dest.mkdir(parents=True)
    with ZipFile(build) as package:
        assert sorted(package.namelist()) == [
            "__init__.py",
            "addon.py",
            "config.json",
            "manifest.json",
            "options.py",
        ]
        package.extractall(dest)

    import aqt
    import aqt.main
    from aqt.qt import QTimer, QDialogButtonBox

    def fail(*args):
        traceback.print_exception(*args, file=sys.__stderr__)
        os._exit(1)

    aqt.AnkiApp.secondInstance = lambda self: False
    aqt.ProfileManager.setDefaultLang = lambda self, idx: self.setLang("en_US")
    aqt.main.AnkiQt.setupErrorHandler = lambda self: None
    aqt.main.AnkiQt.maybe_check_for_addon_updates = lambda *args: None
    aqt.main.AnkiQt.setup_sound = lambda self: None
    app = aqt._run(["anki", "-b", str(base), "-l", "en_US"], exec=False)
    sys.excepthook = fail
    mw = aqt.mw

    def wait(pred, seconds=10):
        end = time.monotonic() + seconds
        while not pred():
            assert time.monotonic() < end, "wait timed out"
            app.processEvents()
            time.sleep(0.01)

    def settle(seconds=0.2):
        until = time.monotonic() + seconds
        wait(lambda: time.monotonic() >= until)

    wait(lambda: mw.col and mw.state != "startup")
    col = mw.col
    assert Path(mw.pm.collectionPath()).resolve().is_relative_to(base) and not mw.pm.sync_auth()
    c = mw._rebuild_filtered_daily
    assert c.timer.interval() == 30000 and c.timer.isActive()
    addon = importlib.import_module(module + ".addon")
    options = importlib.import_module(module + ".options")

    assert Path(addon.__file__).resolve().parent == dest
    warnings = []
    addon.showWarning = options.showWarning = lambda msg, parent: warnings.append(msg)
    approvals = []

    def confirm(message, parent):
        approvals.append(message)
        return True

    options.askUser = confirm
    tools = [
        a for a in mw.form.menuTools.actions() if "Rebuild Filtered Deck Every Day" in a.text()
    ]
    assert len(tools) == 1
    print("PASS loaded", aqt.appVersion)

    def dialog(callback):
        def interact():
            assert c.dialog and c.dialog.isVisible()
            callback(c.dialog)

        QTimer.singleShot(80, interact)
        tools[0].trigger()
        assert c.dialog is None

    def save(d):
        d.buttons.button(QDialogButtonBox.StandardButton.Save).click()

    def hour(value):
        prefs = col.get_preferences()
        prefs.scheduling.rollover = value
        col.set_preferences(prefs)
        return col.sched.today

    # Keep local time away from the rollover hours without changing the system clock.
    col.crt -= 86400 * 7
    day = hour(23)

    def add(tag):
        note = col.new_note(col.models.current())
        note["Front"] = "Synthetic " + tag
        note["Back"] = "Answer"
        note.tags = [tag]
        col.add_note(note, 1)
        return note.card_ids()[0]

    def search(did, query):
        deck = col.decks.get(did)
        deck["terms"][0][0] = query
        col.decks.update_dict(deck)

    def deck(name, query):
        did = col.decks.new_filtered(name)
        search(did, query)
        return did

    a, b, shared = map(add, ("one", "two", "shared"))
    x = deck("A · General", "tag:one OR tag:shared")
    y = deck("B · Focus", "tag:two OR tag:shared")
    z = deck("C · Later", "tag:later")

    def cards():
        return tuple(col.get_card(cid).did for cid in (a, b, shared))

    def select(d):
        assert len(d.rows()) == 3 and not d.selected() and d.mode.currentData() == "all"
        d.select.click()
        d.search.setText("LATER")
        d.clear.click()
        assert d.selected() == [str(x), str(y)]
        d.search.setText("focus")
        d.clear.click()
        assert d.selected() == [str(x)]
        d.select.click()
        d.search.clear()
        assert d.rows()[0].text(1) == "Starts tomorrow" and d.rows()[2].text(1) == "Disabled"
        d.tree.setCurrentItem(d.rows()[1])
        d.up.click()
        assert d.selected() == [str(y), str(x)]
        save(d)

    dialog(select)
    settle()
    assert not c.busy and cards() == (1, 1, 1)

    def cancel(d):
        assert d.selected() == [str(y), str(x)]
        d.clear.click()
        d.reject()

    dialog(cancel)
    assert c.settings()[1]["enabled"] == [str(y), str(x)]
    print("PASS Tools, search, visible selection, order, Save and Cancel")

    if linked:
        import aqt.sync
        from anki.collection import Collection

        search(x, "tag:one is:new")
        extra = add("one")
        col.decks.select(1)
        c.save_options([str(x)], [str(x)], "all")
        endpoint = "http://127.0.0.1:" + str(int(os.environ["TEST_PORT"])) + "/"
        auth = col.sync_login("test", os.environ["TEST_TOKEN"], endpoint)
        mw.pm.set_custom_sync_url(endpoint)
        mw.pm.set_sync_username("test")
        mw.pm.set_sync_key(auth.hkey)
        mw.pm.profile["syncMedia"] = False
        mw.pm.profile["autoSync"] = False
        assert mw.pm.sync_auth().endpoint == endpoint
        aqt.sync.confirm_full_upload = lambda mw, usn, done: aqt.sync.full_upload(mw, usn, done)
        c.check()

        def desktop_sync():
            assert mw.pm.sync_auth().endpoint == endpoint
            done = []
            mw._sync_collection_and_media(lambda: done.append(True))
            wait(lambda: done and not c.syncing, 15)
            settle()
            wait(lambda: not c.busy)

        desktop_sync()
        peer = Collection(str(home / "second.anki2"))
        peer.close_for_full_sync()
        peer.full_upload_or_download(auth=mw.pm.sync_auth(), server_usn=None, upload=False)
        peer.reopen(after_full_sync=True)
        peer.decks.select(1)

        if scenario == "retry":
            search(x, "(")
            dialog(lambda d: d.now.click())
            wait(lambda: c.error_for(str(x), day) and not c.busy)
            search(x, "tag:one is:new")
        elif scenario == "deferred":
            settle(1)
            mw.moveToState("review")
            wait(lambda: mw.state == "review" and mw.reviewer.card is not None)
            assert hour(0) == day + 1
            desktop_sync()
            assert mw.state == "review" and col.get_card(extra).did == 1

        def peer_sync():
            result = peer.sync_collection(mw.pm.sync_auth(), False)
            assert result.required == result.NO_CHANGES

        peer_sync()
        time.sleep(1.1)
        card = peer.sched.getCard()
        assert card.id == a
        peer.sched.answerCard(card, 4)
        due = peer.get_card(a).due
        peer_sync()
        assert col.get_card(a).reps == 0 and peer.get_card(a).reps == 1
        time.sleep(1.1)
        if scenario == "deferred":
            mw.moveToState("deckBrowser")
            settle()
            assert not c.busy and col.get_card(a).did == 1 and col.get_card(extra).did == 1
            desktop_sync()
        else:
            dialog(lambda d: (d.retry if scenario == "retry" else d.now).click())
        wait(lambda: not c.busy and not c.syncing and col.get_card(extra).did == x)
        desktop_sync()
        peer_sync()
        for client in (col, peer):
            card = client.get_card(a)
            assert card.reps == 1 and card.due == due and card.did == 1 and card.type == 2
            assert client.get_card(extra).did == x
            assert client.db.scalar("select count(*) from revlog where cid=?", a) == 1
        print("PASS two-client", scenario, aqt.appVersion)
        peer.close()
        mw.pm.clear_sync_auth()

        def offline(d):
            assert d.offline.isVisible()
            d.offline.setChecked(True)
            options.askUser = lambda *args, **kwargs: False
            save(d)
            assert c.requires_sync and d.isVisible()
            options.askUser = confirm
            save(d)

        dialog(offline)
        assert not c.requires_sync and not c.settings()[1]["requires_sync"]
        mw.pm.set_sync_key(auth.hkey)
        c.check()
        assert c.requires_sync
        print("PASS offline confirmation and relink")
        col.close()
        os._exit(0)

    def cancel_manual(d):
        options.askUser = lambda *args, **kwargs: False
        d.now.click()
        assert d.isVisible() and not c.busy
        options.askUser = confirm
        d.reject()

    dialog(cancel_manual)
    assert cards() == (1, 1, 1)
    dialog(lambda d: d.now.click())
    wait(lambda: not c.busy)
    assert cards() == (x, y, y) and "2 enabled decks" in approvals[-1], (cards(), warnings)

    def status(d):
        assert all(row.text(1).startswith("Rebuilt today") for row in d.rows()[:2])
        assert not d.retry.isEnabled() and not d.rows()[0].icon(1).isNull()
        d.reject()

    dialog(status)
    print("PASS manual rebuild, overlapping filters and status")
    col.sched.empty_filtered_deck(x)
    col.sched.empty_filtered_deck(y)
    c.check()
    assert not c.busy and cards() == (1, 1, 1)
    search(y, "(")
    dialog(lambda d: d.now.click())
    wait(lambda: not c.busy)
    assert c.error_for(str(y), day) and len(warnings) == 1, (warnings, c.failed)
    c.check()
    assert not c.busy and len(warnings) == 1
    # Empty a successful sibling so a mistaken retry of both would be visible.
    col.sched.empty_filtered_deck(x)
    search(y, "tag:two OR tag:shared")

    def retry(d):
        assert d.rows()[0].text(1) == "Failed" and d.rows()[0].toolTip(1)
        assert d.retry.isEnabled()
        d.retry.click()

    dialog(retry)
    assert "1 failed deck" in approvals[-1]
    wait(lambda: not c.busy)
    assert cards() == (1, y, y) and not c.failed and len(warnings) == 1, (cards(), warnings)
    print("PASS invalid search, no immediate retry, repair and retry failed only")
    settle(1)
    col.decks.select(y)
    mw.moveToState("review")
    wait(lambda: mw.state == "review" and mw.reviewer.card is not None)
    settle(1)
    assert mw.reviewer.card.did == y
    assert hour(0) == day + 1
    ticks = []
    c.timer.timeout.connect(lambda: ticks.append(True))
    wait(lambda: ticks, 36)
    assert not c.busy and cards() == (1, y, y) and mw.state == "review"

    def current(d):
        assert [r.text(1) for r in d.rows()[:2]] == ["Waiting for review"] * 2
        d.mode.setCurrentIndex(d.mode.findData("current"))
        assert [r.text(1) for r in d.rows()[:2]] == ["Waiting for review", "Pending"]
        save(d)

    dialog(current)
    wait(lambda: not c.busy and cards() == (x, y, y))
    last = c.settings()[1]["last_rebuilt"]
    assert last[str(y)] == day and last[str(x)] == day + 1 and mw.state == "review"
    mw.moveToState("deckBrowser")
    wait(lambda: not c.busy and c.settings()[1]["last_rebuilt"][str(y)] == day + 1)
    print("PASS 30-second rollover, defer all, defer current and resume")
    col.sched.empty_filtered_deck(x)
    col.decks.select(y)
    mw.moveToState("review")
    wait(lambda: mw.state == "review" and mw.reviewer.card is not None)
    settle(1)

    def no_defer(d):
        assert d.mode.currentData() == "current"
        d.mode.setCurrentIndex(d.mode.findData("none"))
        d.now.click()

    dialog(no_defer)
    wait(lambda: not c.busy and cards() == (x, y, y))
    assert mw.state == "review" and len(warnings) == 1
    print("PASS no deferral in reviewer", aqt.appVersion)
    mw.moveToState("deckBrowser")
    col.sched.empty_filtered_deck(x)
    # A new selection must not run on an earlier scheduler day either.
    later = add("later")
    c.save_options([str(y), str(x), str(z)], [str(y), str(x), str(z)], "none")
    # The same user-configured hour can move the scheduler backward.
    assert hour(23) == day
    c.check()
    assert not c.busy and col.get_card(a).did == 1
    assert hour(0) == day + 1
    c.check()
    assert not c.busy and col.get_card(a).did == 1
    assert col.get_card(later).did == 1
    c.save_options([str(y), str(x)], [str(y), str(x), str(z)], "none")
    print("PASS rollback and return to original day")

    # AnkiWeb supplies a numeric install ID. The legacy config must survive.
    assert mw.addonManager.isEnabled("rebuild_filtered_daily")
    mw.addonManager.install(
        str(archive.with_name("ankiweb-upload.ankiaddon")),
        manifest={"package": "123456789"},
        force_enable=True,
    )
    assert not mw.addonManager.isEnabled("rebuild_filtered_daily")
    assert mw.addonManager.isEnabled("123456789")
    assert c.settings()[1]["enabled"] == [str(y), str(x)]
    print("PASS numeric install disables legacy copy and preserves its settings")
    col.close()
    os._exit(0)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O so assertions are active")
    if sys.argv[1:2] == ["--child"]:
        exercise(sys.argv[2])
    elif sys.argv[1:2] == ["--server-python"]:
        for case in ("manual", "retry", "deferred"):
            run(case, os.path.abspath(sys.argv[2]))
    else:
        run("offline")
