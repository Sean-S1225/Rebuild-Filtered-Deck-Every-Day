"""Profile settings and explicit rebuild actions."""
from aqt.qt import (
    QCheckBox,
    QColor,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QIcon,
    QLabel,
    QLineEdit,
    QPainter,
    QPixmap,
    QPushButton,
    QTimer,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    Qt,
)
from aqt.utils import askUser, showWarning

ROLE = Qt.ItemDataRole.UserRole
CHECKED = Qt.CheckState.Checked
UNCHECKED = Qt.CheckState.Unchecked


def indicator(color):
    pixmap = QPixmap(24, 24)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(5, 5, 14, 14)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class Options(QDialog):
    def __init__(self, controller):
        super().__init__(controller.mw)
        self.controller = controller
        self.col = controller.mw.col
        self.profile = controller.mw.pm.name
        self.action = None
        _, settings = controller.settings()
        self.setWindowTitle("Rebuild Filtered Deck Every Day")
        self.resize(780, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(10)

        title = QLabel("Daily rebuilds")
        font = title.font()
        font.setPointSizeF(font.pointSizeF() + 5)
        font.setBold(True)
        title.setFont(font)
        heading = QHBoxLayout()
        heading.addWidget(title)
        heading.addStretch()
        self.count = QLabel()
        heading.addWidget(self.count)
        layout.addLayout(heading)
        intro = QLabel(
            "Check the decks you want to rebuild each day. New selections start on your next study day. "
            "Anki uses the start time you set in Preferences."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search filtered decks by name")
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        self.select = QPushButton("Select all")
        self.clear = QPushButton("Clear all")
        filters.addWidget(self.select)
        filters.addWidget(self.clear)
        layout.addLayout(filters)

        self.indicators = {
            "Rebuilt": indicator("#2ab283"),
            "Waiting": indicator("#db9928"),
            "Failed": indicator("#e06560"),
            "Disabled": indicator("#95989f"),
            "Scheduled": indicator("#529ad6"),
        }
        self.tree = tree = QTreeWidget()
        tree.setHeaderLabels(["Filtered deck", "Status"])
        tree.setRootIsDecorated(False)
        tree.setAlternatingRowColors(True)
        tree.setUniformRowHeights(True)
        tree.setStyleSheet("QTreeWidget::item { padding: 6px 3px; }")
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(tree, 1)
        enabled = set(map(str, settings.get("enabled", [])))
        for deck in controller.filtered_decks(settings.get("order", [])):
            did = str(deck["id"])
            item = QTreeWidgetItem(tree, [deck["name"], ""])
            item.setData(0, ROLE, did)
            item.setToolTip(0, deck["name"])
            item.setCheckState(0, CHECKED if did in enabled else UNCHECKED)

        ordering = QHBoxLayout()
        self.up = QPushButton("Move up")
        self.down = QPushButton("Move down")
        ordering.addWidget(self.up)
        ordering.addWidget(self.down)
        self.order_hint = QLabel()
        self.order_hint.setWordWrap(True)
        ordering.addWidget(self.order_hint, 1)
        layout.addLayout(ordering)
        review = QHBoxLayout()
        review.addWidget(QLabel("While reviewing"))
        self.mode = QComboBox()
        self.mode.addItem("Wait until I finish reviewing", "all")
        self.mode.addItem("Pause rebuilds only for the deck I’m studying", "current")
        self.mode.addItem("Allow rebuilds while I study", "none")
        self.mode.setCurrentIndex(max(0, self.mode.findData(settings.get("defer", "all"))))
        review.addWidget(self.mode, 1)
        layout.addLayout(review)

        self.offline = QCheckBox(
            "I signed out intentionally. Allow offline rebuilds for this profile."
        )
        self.offline.setVisible(controller.requires_sync and not controller.mw.pm.sync_auth())
        layout.addWidget(self.offline)
        self.notice = QLabel()
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        self.notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.notice)
        actions = QHBoxLayout()
        self.now = QPushButton("Rebuild Now…")
        self.now.setToolTip("Rebuild all checked decks, including any already rebuilt today.")
        self.retry = QPushButton("Retry Failed…")
        self.retry.setToolTip(
            "After fixing a problem in Anki, retry just the checked decks that failed."
        )
        actions.addWidget(self.now)
        actions.addWidget(self.retry)
        actions.addStretch()
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        actions.addWidget(self.buttons)
        layout.addLayout(actions)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        self.now.clicked.connect(lambda: self.save("now"))
        self.retry.clicked.connect(lambda: self.save("retry"))
        self.up.clicked.connect(lambda: self.move_row(-1))
        self.down.clicked.connect(lambda: self.move_row(1))
        self.select.clicked.connect(lambda: self.bulk(CHECKED))
        self.clear.clicked.connect(lambda: self.bulk(UNCHECKED))
        self.search.textChanged.connect(self.filter_rows)
        self.offline.toggled.connect(self.refresh)
        self.mode.currentIndexChanged.connect(self.refresh)
        tree.itemChanged.connect(self.refresh)
        tree.currentItemChanged.connect(self.refresh)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)
        self.filter_rows()

    def rows(self):
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def selected(self):
        return [item.data(0, ROLE) for item in self.rows() if item.checkState(0) == CHECKED]

    def filter_rows(self):
        query = self.search.text().strip().casefold()
        for item in self.rows():
            item.setHidden(query not in item.text(0).casefold())
        self.select.setText("Select visible" if query else "Select all")
        self.clear.setText("Clear visible" if query else "Clear all")
        self.refresh()

    def bulk(self, state):
        self.tree.blockSignals(True)
        try:
            for item in self.rows():
                if not item.isHidden():
                    item.setCheckState(0, state)
        finally:
            self.tree.blockSignals(False)
        self.refresh()

    def move_row(self, delta):
        index = self.tree.indexOfTopLevelItem(self.tree.currentItem())
        if index < 0 or not 0 <= index + delta < self.tree.topLevelItemCount():
            return
        item = self.tree.takeTopLevelItem(index)
        self.tree.insertTopLevelItem(index + delta, item)
        self.tree.setCurrentItem(item)
        self.refresh()

    def refresh(self, *_args):
        c = self.controller
        if c.closing or c.mw.col is not self.col or c.mw.pm.name != self.profile:
            self.reject()
            return
        rows = self.rows()
        selected = self.selected()
        self.count.setText(f"{len(selected)} of {len(rows)} enabled")
        visible = any(not row.isHidden() for row in rows)
        self.select.setEnabled(visible)
        self.clear.setEnabled(visible)
        index = self.tree.indexOfTopLevelItem(self.tree.currentItem())
        filtered = bool(self.search.text().strip())
        self.up.setEnabled(not filtered and index > 0)
        self.down.setEnabled(not filtered and 0 <= index < len(rows) - 1)
        self.order_hint.setText(
            "Select or clear only the decks shown here. Clear the search to change the order."
            if filtered
            else "Anki rebuilds checked decks from top to bottom. If filters overlap, earlier decks "
            "get the first chance to include available cards."
        )
        busy = c.busy or c.syncing
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(not busy)
        self.now.setEnabled(bool(selected) and not busy)
        self.retry.setEnabled(False)
        if c.syncing:
            self.notice.setText("Sync in progress…")
            return
        signed_out = c.requires_sync and not c.mw.pm.sync_auth()
        self.offline.setVisible(signed_out)
        if signed_out:
            self.now.setEnabled(False)
        _, settings = c.settings()
        day = self.col.sched.today
        states = c.statuses(settings, selected, self.mode.currentData(), day)
        self.tree.blockSignals(True)
        try:
            for item in rows:
                did = item.data(0, ROLE)
                status = states.get(did, "Disabled")
                if item.text(1) != status:
                    item.setText(1, status)
                    item.setIcon(
                        1, self.indicators.get(status.split()[0], self.indicators["Scheduled"])
                    )
                item.setToolTip(1, c.error_for(did, day) or "")
        finally:
            self.tree.blockSignals(False)
        failed = [did for did in selected if c.error_for(did, day)]
        self.retry.setEnabled(bool(failed) and not busy and not signed_out)
        current = self.tree.currentItem()
        error = c.error_for(current.data(0, ROLE), day) if current else None
        if not rows:
            text = "To get started, choose Tools → Create Filtered Deck in Anki, then reopen this window."
        elif not visible:
            text = "No decks match your search. Clear the search to see all filtered decks."
        elif busy:
            text = "Rebuilding decks…"
        elif error:
            text = f"Failed · {error}"
        elif failed:
            text = "Select a failed deck to see what went wrong. Once you’ve fixed it in Anki, choose Retry Failed."
        elif signed_out:
            text = "Sign in and sync to resume rebuilds. If you’ve stopped syncing this profile, check the box above and save."
        elif "Waiting for sync" in states.values():
            text = (
                "Sync your other devices first, then press Sync here to rebuild the waiting decks."
            )
        else:
            text = {
                "all": "All decks wait until you return to the deck list or overview.",
                "current": "Other decks can rebuild right away. Your current deck waits until you switch decks or finish.",
                "none": "Rebuilding can change which cards are in the deck you’re studying.",
            }[self.mode.currentData()]
            if c.requires_sync:
                if self.mode.currentData() == "none":
                    text += " Decks rebuild after a successful sync."
                else:
                    text += " Press Sync afterward to rebuild any decks that waited."
        self.notice.setText(text)

    def save(self, action=None):
        c = self.controller
        if (
            c.busy
            or c.syncing
            or c.closing
            or c.mw.col is not self.col
            or c.mw.pm.name != self.profile
        ):
            return
        selected = self.selected()
        mode = self.mode.currentData()
        day = self.col.sched.today
        offline = self.offline.isVisible() and self.offline.isChecked()
        if offline and not askUser(
            "Allow offline rebuilds? Only continue if you stopped syncing this profile. "
            "Rebuilding outdated cards can overwrite reviews from another device. "
            "Signing in again will restore the sync requirement.",
            parent=self,
        ):
            return
        if action:
            targets = [did for did in selected if action == "now" or c.error_for(did, day)]
            if not targets:
                return
            if c.requires_sync and not c.mw.pm.sync_auth():
                showWarning("Sign in and sync before rebuilding.", parent=self)
                return
            description = "failed" if action == "retry" else "enabled"
            noun = "deck" if len(targets) == 1 else "decks"
            message = (
                f"Save settings and rebuild {len(targets)} {description} {noun}?"
                "\n\nEach successful rebuild counts toward today’s schedule."
            )
            if self.search.text().strip():
                message += " This includes checked decks hidden by your search."
            if c.requires_sync:
                message += (
                    "\n\nSync other devices first. Anki will sync before rebuilding ready decks."
                )
            if any(map(c.deferred(mode), targets)):
                message += (
                    "\n\nYour current deck will wait until you switch decks or finish reviewing."
                    if mode == "current"
                    else "\n\nRebuilds will wait until you finish reviewing."
                )
                if c.requires_sync:
                    message += " Press Sync when the deferred decks are ready."
            if not askUser(message, parent=self):
                return
        if (
            c.closing
            or c.syncing
            or c.busy
            or c.mw.col is not self.col
            or c.mw.pm.name != self.profile
            or self.col.sched.today != day
        ):
            return
        try:
            c.save_options(
                selected, [row.data(0, ROLE) for row in self.rows()], mode, offline=offline
            )
        except Exception as error:
            showWarning(f"Could not save deck selections.\n\n{error}", parent=self)
            return
        self.action = action
        self.accept()
