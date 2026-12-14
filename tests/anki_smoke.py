"""Run with a desktop Anki Python environment. No existing profile is opened."""
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from zipfile import ZipFile

archive = Path(__file__).resolve().parents[1] / "dist" / "rebuild_filtered_daily.ankiaddon"


def run():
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
        subprocess.run(
            [sys.executable, "-I", "-u", str(Path(__file__).resolve()), "--child"],
            cwd=home,
            env=env,
            check=True,
            timeout=100,
        )


def exercise():
    home = Path.cwd()
    base = home / "base"
    assert home.name.startswith("daily-smoke-") and home == Path.home() and not base.exists()
    dest = base / "addons21" / "rebuild_filtered_daily"
    dest.mkdir(parents=True)
    with ZipFile(archive) as package:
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
    from rebuild_filtered_daily import addon, options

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
    deck("C · Later", "tag:later")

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
    col.close()
    os._exit(0)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O so assertions are active")
    if sys.argv[1:] == ["--child"]:
        exercise()
    else:
        run()
