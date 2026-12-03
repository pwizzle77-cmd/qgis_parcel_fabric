# -*- coding: utf-8 -*-
"""Records panel: pick the fabric, create records, set the active record, build."""

import os
import re

from qgis.core import Qgis, QgsCoordinateTransform, QgsFeatureRequest, QgsProject
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDockWidget, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from ..core.build import build_parcels
from .issues_dialog import IssuesDialog
from .record_dialog import RecordDialog, open_document
from ..i18n import tr

GID_ROLE = Qt.ItemDataRole.UserRole
SEARCH_ROLE = Qt.ItemDataRole.UserRole + 1


def search_hit(text, columns, extra=""):
    """True when every word is in the record columns or in ``extra`` (parcel numbers)."""
    raw = (text or "").lower().strip()
    if not raw:
        return True
    tokens = [part for part in re.split(r"[\s/,.-]+", raw) if part]
    parts = [(col or "").lower() for col in columns]
    if extra:
        parts.append(str(extra).lower())
    parts = [part for part in parts if part]
    return all(any(token in part for part in parts) for token in tokens)


def parcel_search_text(fabric):
    """Lower-case parcel number and parcel id for each record that created or retired one.

    shortcut: rebuilt with the record list, upgrade if that full read is slow on a county fabric
    """
    from ..core.parcel_numbers import unfiltered
    lyr = fabric.parcels
    if lyr is None or lyr.fields().indexOf("CreatedByRecord") < 0:
        return {}
    src = unfiltered(lyr)
    fields = src.fields()
    want = [name for name in ("ParcelNumber", "ParcelID", "CreatedByRecord", "RetiredByRecord")
            if fields.indexOf(name) >= 0]
    req = QgsFeatureRequest()
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    req.setSubsetOfAttributes([fields.indexOf(name) for name in want])
    has_num = "ParcelNumber" in want
    has_id = "ParcelID" in want
    out = {}
    for feat in src.getFeatures(req):
        bits = []
        if has_num and feat["ParcelNumber"]:
            bits.append(str(feat["ParcelNumber"]).lower())
        if has_id and feat["ParcelID"]:
            bits.append(str(feat["ParcelID"]).lower())
        if not bits:
            continue
        text = " ".join(bits)
        for name in ("CreatedByRecord", "RetiredByRecord"):
            if name not in want:
                continue
            gid = feat[name]
            if gid:
                out.setdefault(str(gid), []).append(text)
    return {gid: " ".join(parts) for gid, parts in out.items()}


def _held(rec):
    if rec is None:
        return False
    try:
        posted = rec["QPF_Posted"]
    except (KeyError, TypeError):
        return False
    from ..core.drafts import is_held_value
    return is_held_value(posted)


def edits_unposted(rec):
    """New edits stay off the live map. Null counts. An explicit posted record does not."""
    if rec is None:
        return False
    try:
        posted = rec["QPF_Posted"]
    except (KeyError, TypeError):
        return False
    from ..core.drafts import edits_are_unposted
    return edits_are_unposted(posted)


def _can_release(fab, rec):
    """Post and Discard apply to an explicit hold, or to a record that already has drafts."""
    if fab is None or rec is None:
        return False
    if _held(rec):
        return True
    if not edits_unposted(rec):
        return False
    from ..core import drafts
    gid = rec["GlobalID"]
    return bool(gid) and (drafts.has_draft(fab, gid) or drafts.has_hold(fab, gid))


def _post_label(row):
    name = row["name"] or row["gid"]
    extra = []
    if row["book"] or row["page"]:
        extra.append("Book %s, Page %s" % (row["book"] or "-", row["page"] or "-"))
    extra.append("entered by %s" % (row["user"] or "unknown"))
    extra.append("%d draft parcel(s)" % row["drafts"])
    return "%s (%s)" % (name, ", ".join(extra))


class _PostDialog(QDialog):
    """Pick which held records to put on the live map. Each record posts whole."""

    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Post"))
        self.setMinimumWidth(560)
        self.rows = rows
        lay = QVBoxLayout(self)
        note = QLabel(tr("These records are held off the live map. A checked record is posted whole, "
                      "and the parcels it replaces retire."))
        note.setWordWrap(True)
        lay.addWidget(note)
        self.table = QTableWidget(len(rows), 4)
        self.table.setHorizontalHeaderLabels([tr("Record"), tr("Book / Page"), tr("Entered by"), tr("Draft parcels")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        for i, row in enumerate(rows):
            name = QTableWidgetItem(row["name"] or row["gid"])
            name.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            name.setCheckState(Qt.CheckState.Checked)
            book = " ".join(part for part in (
                ("Book %s" % row["book"]) if row["book"] else "",
                ("Page %s" % row["page"]) if row["page"] else "") if part)
            self.table.setItem(i, 0, name)
            self.table.setItem(i, 1, QTableWidgetItem(book))
            self.table.setItem(i, 2, QTableWidgetItem(row["user"] or ""))
            count = QTableWidgetItem()
            count.setData(Qt.ItemDataRole.DisplayRole, int(row["drafts"]))
            self.table.setItem(i, 3, count)
        self.table.resizeColumnsToContents()
        lay.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Post checked")
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def chosen(self):
        out = []
        for i, row in enumerate(self.rows):
            item = self.table.item(i, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                out.append(row)
        return out

    def _ok(self):
        if not self.chosen():
            QMessageBox.information(self, tr("Post"), tr("Check a record to post."))
            return
        self.accept()


def post_held(iface, manager):
    """Post held records from the toolbar. One record asks first. Several open the list."""
    parent = iface.mainWindow()
    fab = manager.active if manager is not None else None
    if fab is None:
        QMessageBox.information(parent, tr("Post"), tr("There's no parcel fabric in this project yet."))
        return False
    from ..core import drafts
    rows = drafts.held_record_rows(fab)
    if not rows:
        QMessageBox.information(
            parent, tr("Post"),
            tr("Nothing is waiting to post. New records stay unposted until you post them. "
            "Uncheck Hold only when a record should go straight onto the live map."))
        return False
    if len(rows) == 1:
        if QMessageBox.question(
                parent, tr("Post"),
                tr("Post %s to the live map? The parcels it replaces retire.") % _post_label(rows[0])
                ) != QMessageBox.StandardButton.Yes:
            return False
        chosen = rows
    else:
        dlg = _PostDialog(rows, parent)
        if not dlg.exec():
            return False
        chosen = dlg.chosen()
    posted, total = [], 0
    for row in chosen:
        name = row["name"] or row["gid"]
        try:
            total += drafts.post(fab, row["gid"])
        except Exception as exc:
            done = ("Posted %s. " % ", ".join(posted)) if posted else ""
            QMessageBox.critical(parent, tr("Post"), tr("%sStopped on %s: %s") % (done, name, exc))
            break
        posted.append(name)
    iface.mapCanvas().refresh()
    if not posted:
        return False
    iface.messageBar().pushSuccess(
        tr("Parcel Fabric"), tr("Posted %s (%d draft feature(s)).") % (", ".join(posted), total))
    return True


class _RemoveDraftDialog(QDialog):
    """Pick unposted parcels to delete. Nothing is checked until the user checks it."""

    def __init__(self, rows, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Remove unposted parcels"))
        self.setMinimumWidth(560)
        self.rows = rows
        lay = QVBoxLayout(self)
        note = QLabel(tr("Check the unposted parcels to remove. The live map stays as it is. "
                      "Removing the last parcel of a record also releases what that record was going to retire."))
        note.setWordWrap(True)
        lay.addWidget(note)
        self.table = QTableWidget(len(rows), 3)
        self.table.setHorizontalHeaderLabels([tr("Parcel"), tr("Record"), tr("Entered by")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        for i, row in enumerate(rows):
            name = QTableWidgetItem(row["number"] or row["gid"])
            name.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            name.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(i, 0, name)
            self.table.setItem(i, 1, QTableWidgetItem(row["record"] or ""))
            self.table.setItem(i, 2, QTableWidgetItem(row["user"] or ""))
        self.table.resizeColumnsToContents()
        lay.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Remove checked")
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def chosen(self):
        out = []
        for i, row in enumerate(self.rows):
            item = self.table.item(i, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                out.append(row)
        return out

    def _ok(self):
        if not self.chosen():
            QMessageBox.information(self, tr("Remove unposted parcels"), tr("Check a parcel to remove."))
            return
        self.accept()


def _selected_draft_rows(fab):
    from ..core import drafts
    from ..core import schema as S
    found = {}
    any_selected = False
    for lyr in drafts.source_layers(fab, (S.ROLE_PARCELS,)):
        if lyr.fields().indexOf(drafts.DRAFT) < 0:
            continue
        for feat in lyr.getSelectedFeatures():
            any_selected = True
            gid = str(feat["GlobalID"] or "")
            if not gid or gid in found or not drafts._is_draft(feat):
                continue
            if feat.fields().indexOf("RetiredByRecord") >= 0 and feat["RetiredByRecord"]:
                continue
            rec_id = str(feat["CreatedByRecord"] or "")
            rec = fab.record_by_id(rec_id) if rec_id else None
            user = ""
            if feat.fields().indexOf("CreatedByUser") >= 0 and feat["CreatedByUser"]:
                user = str(feat["CreatedByUser"])
            found[gid] = {
                "gid": gid,
                "number": str(feat["ParcelNumber"] or feat["Name"] or gid),
                "record": (rec["Name"] if rec is not None else "") or rec_id,
                "record_gid": rec_id,
                "user": user,
            }
    return list(found.values()), any_selected


def remove_unposted_parcels(iface, manager):
    """Delete selected unposted parcels, or ask which ones when none are selected."""
    parent = iface.mainWindow()
    fab = manager.active if manager is not None else None
    if fab is None:
        QMessageBox.information(parent, tr("Remove unposted parcels"),
                                tr("There's no parcel fabric in this project yet."))
        return False
    from ..core import drafts
    chosen, any_selected = _selected_draft_rows(fab)
    if chosen:
        names = ", ".join(row["number"] for row in chosen[:8])
        if len(chosen) > 8:
            names += ", ..."
        if QMessageBox.question(
                parent, tr("Remove unposted parcels"),
                tr("Remove %d unposted parcel(s)?\n%s\n\nThe live map stays as it is. This cannot be undone.")
                % (len(chosen), names)) != QMessageBox.StandardButton.Yes:
            return False
    else:
        rows = drafts.draft_parcel_rows(fab)
        if not rows:
            QMessageBox.information(parent, tr("Remove unposted parcels"), tr("No unposted parcels to remove."))
            return False
        if any_selected:
            QMessageBox.information(
                parent, tr("Remove unposted parcels"),
                tr("The selected parcels are on the live map. Choose an unposted parcel instead."))
        dlg = _RemoveDraftDialog(rows, parent)
        if not dlg.exec():
            return False
        chosen = dlg.chosen()
    try:
        n = drafts.delete_draft_parcels(fab, [row["gid"] for row in chosen])
    except Exception as exc:
        QMessageBox.critical(parent, tr("Remove unposted parcels"), str(exc))
        return False
    iface.mapCanvas().refresh()
    iface.messageBar().pushSuccess(
        tr("Parcel Fabric"), tr("Removed %d unposted parcel(s). The live map was not changed.") % n)
    return True


def next_step_text(rec, short=False):
    """One line under the active record: file it, draw it, number it, then check it."""
    count = 0
    if rec is not None:
        try:
            count = int(rec["ParcelCount"] or 0)
        except (TypeError, ValueError, KeyError):
            count = 0
    if rec is None:
        return "Next: file a record" if short else (
            "Next: file a record, then Traverse or Split, then Assign Parcel Numbers, then Check Fabric.")
    if _held(rec):
        if count <= 0:
            return "Held. Next: Traverse or Split" if short else (
                "Held off the live map. Next: Traverse or Split, then Assign Parcel Numbers. "
                "Post when the plat is ready.")
        return "Held. Post when ready." if short else (
            "Held off the live map. Post puts it on the live fabric and retires what it replaces.")
    if edits_unposted(rec):
        if count <= 0:
            return "Next: Traverse or Split" if short else (
                "New edits go on Unposted Parcels until you post this record. "
                "Next: Traverse or Split, then Assign Parcel Numbers.")
        return "Unposted until you post." if short else (
            "New edits go on Unposted Parcels until you post this record.")
    if count <= 0:
        return "Next: Traverse or Split" if short else (
            "Not mapped. Next: Traverse or Split, then Assign Parcel Numbers, then Check Fabric.")
    return "Next: Assign numbers, then Check" if short else (
        "Next: Assign Parcel Numbers, then Check Fabric.")


def _in_scroll(inner):
    """Keep every button reachable when the dock is narrower than the button row."""
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(inner)
    return scroll


class RecordsDock(QDockWidget):
    def __init__(self, iface, manager, parent=None):
        super().__init__(tr("Parcel Fabric Records"), parent or iface.mainWindow())
        self.setObjectName("ParcelFabricRecordsDock")
        self.iface = iface
        self.manager = manager
        self._watched = None
        w = QWidget()
        lay = QVBoxLayout(w)

        top = QHBoxLayout()
        top.addWidget(QLabel(tr("Fabric")))
        self.fabric_combo = QComboBox()
        self.fabric_combo.currentIndexChanged.connect(self._fabric_picked)
        top.addWidget(self.fabric_combo, 1)
        lay.addLayout(top)

        ar = QHBoxLayout()
        self.active_lbl = QLabel()
        f = QFont()
        f.setBold(True)
        self.active_lbl.setFont(f)
        self.active_lbl.setWordWrap(True)
        clear = QToolButton()
        clear.setText(tr("Clear"))
        clear.setToolTip(tr("No active record"))
        clear.clicked.connect(lambda: self.manager.set_active_record(None))
        ar.addWidget(self.active_lbl, 1)
        ar.addWidget(clear)
        lay.addLayout(ar)
        self.next_lbl = QLabel()
        self.next_lbl.setWordWrap(True)
        self.next_lbl.setStyleSheet("color: palette(mid);")
        lay.addWidget(self.next_lbl)

        find = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Name, book, page, or parcel number"))
        self.search.setToolTip(tr("Matches the record name, book, page, parcel id, and the parcel number "
                               "of a parcel that record created or retired. 12/34 finds book 12 page 34."))
        self.search.textChanged.connect(self._filter)
        self.unmapped = QCheckBox(tr("Not mapped yet"))
        self.unmapped.setToolTip(tr("Filed records that do not have parcels yet"))
        self.unmapped.toggled.connect(lambda *_: self._filter(self.search.text()))
        find.addWidget(self.search, 1)
        find.addWidget(self.unmapped)
        lay.addLayout(find)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            [tr("Name"), tr("Type"), tr("Book"), tr("Page"), tr("Parcel ID"), tr("Recorded"), tr("Parcels")])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setSortingEnabled(True)
        self.table.cellDoubleClicked.connect(lambda *_: self._activate())
        lay.addWidget(self.table, 1)

        for row in [
            [("New Record...", self._new_record, "Create a record for a plat, deed or survey"),
             ("Edit...", self._edit_record, "Correct the record's name, type, book, page, parcel id, document..."),
             ("Set Active", self._activate, "New lines and parcels will belong to this record")],
            [("Zoom To", self._zoom, "Zoom to the record's parcels"),
             ("Document", self._open_doc, "Open the record's scanned document"),
             ("Closure Report...", self._closure_report, "Every course, misclose and area for the record's parcels"),
             ("Settings...", self._settings, "Fabric settings: documents, parcel numbers, tolerances")],
        ]:
            hb = QHBoxLayout()
            for text, slot, tip in row:
                b = QPushButton(text)
                b.setToolTip(tip)
                b.clicked.connect(slot)
                hb.addWidget(b)
            lay.addLayout(hb)

        mistake = QPushButton(tr("Remove mistake..."))
        mistake.setToolTip(tr("Roll back this record when a later record has not used its parcels, lines or points"))
        mistake.clicked.connect(self._remove_mistake)
        lay.addWidget(mistake)

        b2 = QHBoxLayout()
        b2.addWidget(QLabel(tr("Build")))
        self.type_combo = QComboBox()
        b2.addWidget(self.type_combo, 1)
        self.build_rec = QPushButton(tr("Active Record"))
        self.build_rec.setToolTip(tr("Build parcels from closed loops of the active record's lines"))
        self.build_rec.clicked.connect(lambda: self._build(False))
        self.build_ext = QPushButton(tr("In View"))
        self.build_ext.setToolTip(tr("Build parcels from closed loops visible in the map"))
        self.build_ext.clicked.connect(lambda: self._build(True))
        b2.addWidget(self.build_rec)
        b2.addWidget(self.build_ext)
        lay.addLayout(b2)

        self.current_only = QCheckBox(tr("Show only current features (hide retired)"))
        self.current_only.setChecked(True)
        self.current_only.toggled.connect(self._current_only)
        lay.addWidget(self.current_only)

        hold = QHBoxLayout()
        self.post_btn = QPushButton(tr("Post"))
        self.post_btn.setToolTip(tr("Put this held record on the live map and retire what it replaces"))
        self.post_btn.clicked.connect(self._post_record)
        self.discard_btn = QPushButton(tr("Discard unposted"))
        self.discard_btn.setToolTip(tr("Delete this record's draft parcels, lines and points. The live map stays as it is"))
        self.discard_btn.clicked.connect(self._discard_record)
        hold.addWidget(self.post_btn)
        hold.addWidget(self.discard_btn)
        lay.addLayout(hold)
        self.show_all_unposted = QCheckBox(tr("Show every unposted record"))
        self.show_all_unposted.setToolTip(tr("The Unposted layers normally show only the active record's drafts"))
        self.show_all_unposted.toggled.connect(self._show_all_unposted)
        lay.addWidget(self.show_all_unposted)

        self.setWidget(_in_scroll(w))
        manager.fabricsChanged.connect(self._load_fabrics)
        manager.activeFabricChanged.connect(self._reload)
        manager.activeRecordChanged.connect(lambda *_: self._update_active())
        self._load_fabrics()

    # ------------------------------------------------------------------
    def _load_fabrics(self):
        self.fabric_combo.blockSignals(True)
        self.fabric_combo.clear()
        for f in self.manager.fabrics:
            self.fabric_combo.addItem(f.name, f.id)
        a = self.manager.active
        if a:
            self.fabric_combo.setCurrentIndex(self.fabric_combo.findData(a.id))
        self.fabric_combo.blockSignals(False)
        self._reload()

    def _fabric_picked(self, _i):
        self.manager.set_active(self.fabric_combo.currentData())

    def _reload(self):
        fab = self.manager.active
        if self._watched is not None:
            try:
                self._watched.dataChanged.disconnect(self._fill)
            except (TypeError, RuntimeError):
                pass
            self._watched = None
        self.type_combo.clear()
        enabled = fab is not None
        for wdg in (self.table, self.build_rec, self.build_ext, self.type_combo, self.search,
                    self.unmapped):
            wdg.setEnabled(enabled)
        if fab is None:
            self.table.setRowCount(0)
            self.active_lbl.setText(tr("No parcel fabric in this project. Use New Fabric or Add Fabric."))
            self.next_lbl.setText("")
            self.post_btn.setEnabled(False)
            self.discard_btn.setEnabled(False)
            return
        self.type_combo.addItems(fab.parcel_types)
        self._watched = fab.records
        self._watched.dataChanged.connect(self._fill)
        self._fill()

    def _fill(self):
        fab = self.manager.active
        if fab is None:
            return
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        active = self.manager.active_record_id
        numbers = parcel_search_text(fab)
        waiting = 0
        for f in fab.records.getFeatures(QgsFeatureRequest()):
            if int(f["ParcelCount"] or 0) == 0:
                waiting += 1
            r = self.table.rowCount()
            self.table.insertRow(r)
            label = str(f["Name"] or "")
            if _held(f):
                label += " (held)"
            name = QTableWidgetItem(label)
            name.setData(GID_ROLE, f["GlobalID"])
            name.setData(SEARCH_ROLE, numbers.get(str(f["GlobalID"] or ""), ""))
            if f["GlobalID"] == active:
                fnt = name.font()
                fnt.setBold(True)
                name.setFont(fnt)
            d = f["RecordedDate"]
            dtxt = d.toString("yyyy-MM-dd") if hasattr(d, "toString") and d else ""
            pid = f["QPF_ParcelID"] if f.fields().indexOf("QPF_ParcelID") >= 0 else ""
            cnt = QTableWidgetItem()
            cnt.setData(Qt.ItemDataRole.DisplayRole, int(f["ParcelCount"] or 0))
            for c, it in enumerate([name, QTableWidgetItem(str(f["RecordType"] or "")),
                                    QTableWidgetItem(str(f["Book"] or "")),
                                    QTableWidgetItem(str(f["Page"] or "")),
                                    QTableWidgetItem(str(pid or "")),
                                    QTableWidgetItem(dtxt), cnt]):
                self.table.setItem(r, c, it)
        self.table.setSortingEnabled(True)
        self.unmapped.setText(tr("Not mapped yet (%d)") % waiting)
        self._filter(self.search.text())
        self._update_active()

    def _filter(self, text):
        only_waiting = self.unmapped.isChecked()
        for r in range(self.table.rowCount()):
            cols = [self.table.item(r, c).text()
                    for c in range(self.table.columnCount()) if self.table.item(r, c)]
            extra = self.table.item(r, 0).data(SEARCH_ROLE) if self.table.item(r, 0) else ""
            hit = search_hit(text, cols, extra or "")
            if only_waiting and self._parcel_count(r) != 0:
                hit = False
            self.table.setRowHidden(r, not hit)

    def _parcel_count(self, row):
        item = self.table.item(row, 6)
        if item is None:
            return 0
        try:
            return int(item.data(Qt.ItemDataRole.DisplayRole) or 0)
        except (TypeError, ValueError):
            return 0

    def _update_active(self):
        fab = self.manager.active
        if fab is None:
            return
        rec = self.manager.active_record()
        if rec is None:
            self.active_lbl.setText(tr("Active record: none. Set one when you are ready to map."))
        elif _held(rec):
            self.active_lbl.setText(tr("Active record: %s. Held off the live map until you post it.") % (
                rec["Name"] or rec["GlobalID"]))
        elif edits_unposted(rec):
            self.active_lbl.setText(
                tr("Active record: %s. New edits go on Unposted Parcels until you post this record.") % (
                    rec["Name"] or rec["GlobalID"]))
        else:
            self.active_lbl.setText(tr("Active record: %s. New parcels go on the live map.") % (
                rec["Name"] or rec["GlobalID"]))
        self.next_lbl.setText(next_step_text(rec))
        ready = _can_release(fab, rec)
        self.post_btn.setEnabled(ready)
        self.discard_btn.setEnabled(ready)
        self._sync_show_all()

    def _selected_gid(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self.table.item(rows[0].row(), 0).data(GID_ROLE)

    def _remove_mistake(self):
        fab = self.manager.active
        gid = self._selected_gid()
        if fab is None or not gid:
            QMessageBox.information(self, tr("Remove mistake"), tr("Select the record that was entered by mistake."))
            return
        from ..core.mistake import MistakeError, apply, preview, summary
        try:
            planned = preview(fab, gid)
        except MistakeError as exc:
            QMessageBox.warning(self, tr("Remove mistake"), str(exc))
            return
        rec = fab.record_by_id(gid)
        name = (rec["Name"] if rec is not None else "") or gid
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("Remove mistake"))
        box.setText("Remove what \"%s\" did?\n\n%s\n\nThe scan stays in the document folder. "
                    "This cannot be undone." % (name, summary(planned)))
        # Parent it. A checkbox with no owner is destroyed before the dialog opens
        # and Qt then crashes with "access violation - no rtti data".
        check = QCheckBox(tr("Also delete the record"), box)
        box.setCheckBox(check)
        box.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        box.button(QMessageBox.StandardButton.Ok).setText("Remove")
        if box.exec() != QMessageBox.StandardButton.Ok:
            return
        drop = check.isChecked()
        try:
            done = apply(fab, gid, drop)
        except MistakeError as exc:
            QMessageBox.warning(self, tr("Remove mistake"), str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, tr("Remove mistake"), str(exc))
            return
        if drop and gid == self.manager.active_record_id:
            self.manager.set_active_record(None)
        self.iface.mapCanvas().refresh()
        self._fill()
        self.iface.messageBar().pushSuccess(tr("Parcel Fabric"), summary(done))

    # ------------------------------------------------------------------
    def _new_record(self):
        fab = self.manager.active
        if fab is None:
            return
        dlg = RecordDialog(fab, parent=self)
        if not dlg.exec():
            return
        v = dlg.values()
        try:
            gid = fab.create_record(**v)
            if dlg.doc_src:
                path, doc_hash = dlg.store_document(gid)
                fab.update_record(gid, doc_url=path, doc_hash=doc_hash)
        except Exception as e:
            QMessageBox.critical(self, tr("New Record"), str(e))
            return
        if dlg.activate.isChecked():
            self.manager.set_active_record(gid)
        self._fill()

    def _edit_record(self):
        fab = self.manager.active
        gid = self._selected_gid()
        if fab is None or not gid:
            QMessageBox.information(self, tr("Edit Record"), tr("Select a record in the list first."))
            return
        rec = fab.record_by_id(gid)
        if rec is None:
            return
        dlg = RecordDialog(fab, fab.record_values(rec), parent=self)
        if not dlg.exec():
            return
        v = dlg.values()
        from ..core import drafts
        prev = rec["QPF_Posted"] if rec.fields().indexOf("QPF_Posted") >= 0 else 1
        want_hold = v.get("posted") == 0
        if want_hold and not drafts.edits_are_unposted(prev) and drafts.has_live(fab, gid):
            QMessageBox.warning(self, tr("Edit Record"),
                                tr("This record already has parcels on the live map. "
                                "File a new record and hold that one."))
            return
        post_now = ((not want_hold) and drafts.edits_are_unposted(prev)
                    and (drafts.has_draft(fab, gid) or drafts.has_hold(fab, gid)))
        v = dict(v)
        if post_now:
            if QMessageBox.question(
                    self, tr("Post"),
                    tr("Post \"%s\" to the live map? Draft parcels become current, and the parcels it replaces retire.")
                    % (rec["Name"] or gid)) != QMessageBox.StandardButton.Yes:
                return
            v.pop("posted", None)
        elif want_hold and drafts.edits_are_unposted(prev) and not drafts.is_held_value(prev):
            # Still null. Saving the record must not label every old deed held.
            if rec.fields().indexOf("QPF_Posted") >= 0:
                from qgis.core import NULL
                v["posted"] = NULL
        try:
            if dlg.doc_src:
                v["doc_url"], v["doc_hash"] = dlg.store_document(gid)
            else:
                moved = dlg.rename_existing(gid)
                if moved:
                    v["doc_url"], v["doc_hash"] = moved
            fab.update_record(gid, **v)
            if post_now:
                drafts.post(fab, gid)
        except Exception as e:
            QMessageBox.critical(self, tr("Edit Record"), str(e))
            return
        from ..core.build import _dates
        _dates(fab, [gid])          # a changed recorded date moves the history
        self._fill()
        self._update_active()
        self.iface.mapCanvas().refresh()

    def _sync_show_all(self):
        from qgis.core import QgsExpressionContextUtils
        on = QgsExpressionContextUtils.projectScope(QgsProject.instance()).variable("qpf_show_all_unposted") == "1"
        self.show_all_unposted.blockSignals(True)
        self.show_all_unposted.setChecked(on)
        self.show_all_unposted.blockSignals(False)

    def _show_all_unposted(self, on):
        from qgis.core import QgsExpressionContextUtils
        from ..core import drafts
        QgsExpressionContextUtils.setProjectVariable(
            QgsProject.instance(), "qpf_show_all_unposted", "1" if on else "0")
        fab = self.manager.active
        if fab is not None:
            drafts.remember(fab)
            drafts.refresh_unposted(fab)
        self.iface.mapCanvas().refresh()

    def _held_active(self):
        fab = self.manager.active
        gid = self.manager.active_record_id
        rec = self.manager.active_record()
        if fab is None or not gid or rec is None:
            QMessageBox.information(self, tr("Unposted record"), tr("Set a record active first."))
            return None
        if not _can_release(fab, rec):
            QMessageBox.information(self, tr("Unposted record"), tr("Nothing is unposted for this record."))
            return None
        return fab, gid, rec

    def _post_record(self):
        found = self._held_active()
        if found is None:
            return
        fab, gid, rec = found
        name = rec["Name"] or gid
        if QMessageBox.question(
                self, tr("Post"),
                tr("Post \"%s\" to the live map? Draft parcels become current, and the parcels it replaces retire.")
                % name) != QMessageBox.StandardButton.Yes:
            return
        from ..core import drafts
        try:
            n = drafts.post(fab, gid)
        except Exception as exc:
            QMessageBox.critical(self, tr("Post"), str(exc))
            return
        self.iface.mapCanvas().refresh()
        self._fill()
        self.iface.messageBar().pushSuccess(tr("Parcel Fabric"), tr("Posted %s (%d draft feature(s)).") % (name, n))

    def _discard_record(self):
        found = self._held_active()
        if found is None:
            return
        fab, gid, rec = found
        name = rec["Name"] or gid
        if QMessageBox.question(
                self, tr("Discard unposted"),
                tr("Discard the unposted drawing for \"%s\"? Draft parcels, lines and points are deleted. "
                "The live map stays as it is. This cannot be undone.") % name) != QMessageBox.StandardButton.Yes:
            return
        from ..core import drafts
        try:
            drafts.discard(fab, gid)
        except Exception as exc:
            QMessageBox.critical(self, tr("Discard unposted"), str(exc))
            return
        self.iface.mapCanvas().refresh()
        self._fill()
        self.iface.messageBar().pushSuccess(tr("Parcel Fabric"), tr("Discarded the unposted drawing for %s.") % name)

    def _open_doc(self):
        fab = self.manager.active
        gid = self._selected_gid() or self.manager.active_record_id
        rec = fab.record_by_id(gid) if fab and gid else None
        if rec is None:
            return
        path = rec["QPF_DocumentURL"]
        if not path:
            QMessageBox.information(self, tr("Document"), tr("This record has no document. Use Edit... to attach one."))
            return
        path = str(path)
        expected = rec["QPF_DocumentHash"] if rec.fields().indexOf("QPF_DocumentHash") >= 0 else None
        if expected and os.path.isfile(path):
            from ..core import documents as D
            if not D.verify(path, expected):
                if QMessageBox.warning(self, tr("Document"),
                        tr("This file no longer matches what was filed with this record "
                        "(it may have been edited or replaced since).\n\n%s\n\nOpen it anyway?") % path,
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return
        open_document(self, path)

    def _closure_report(self):
        fab = self.manager.active
        gid = self._selected_gid() or self.manager.active_record_id
        rec = fab.record_by_id(gid) if fab and gid else None
        if rec is None:
            QMessageBox.information(self, tr("Closure Report"), tr("Select a record (or set one active)."))
            return
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices
        from qgis.PyQt.QtWidgets import QFileDialog
        from ..core.reports import closure_report
        name = str(rec["Name"] or "record").replace("/", "-")
        path, _ = QFileDialog.getSaveFileName(self, tr("Closure report"), name + " closure.html", "Web page (*.html)")
        if not path:
            return
        try:
            n = closure_report(fab, gid, path)
        except Exception as e:
            QMessageBox.critical(self, tr("Closure Report"), str(e))
            return
        if n == 0:
            QMessageBox.information(self, tr("Closure Report"), tr("That record has no current parcels yet."))
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _settings(self):
        fab = self.manager.active
        if fab is None:
            return
        from .settings_dialog import SettingsDialog
        if SettingsDialog(fab, self).exec():
            self.manager.refresh()

    def _activate(self):
        gid = self._selected_gid()
        if gid:
            self.manager.set_active_record(gid)
            self._fill()

    def _zoom(self):
        fab = self.manager.active
        gid = self._selected_gid()
        if not fab or not gid:
            return
        expr = '"CreatedByRecord" = \'%s\'' % gid
        box = None
        for lyr in (fab.parcels, fab.lines):
            for f in lyr.getFeatures(QgsFeatureRequest().setFilterExpression(expr)):
                b = f.geometry().boundingBox()
                if box is None:
                    box = b
                else:
                    box.combineExtentWith(b)
        if box is None:
            self.iface.messageBar().pushInfo(tr("Parcel Fabric"), tr("That record has no features yet."))
            return
        canvas = self.iface.mapCanvas()
        xf = QgsCoordinateTransform(fab.records.crs(), canvas.mapSettings().destinationCrs(),
                                    QgsProject.instance())
        canvas.setExtent(xf.transformBoundingBox(box.buffered(max(box.width(), box.height()) * 0.1 + 1)))
        canvas.refresh()

    def _build(self, in_view):
        fab = self.manager.active
        if fab is None or not self.type_combo.currentText():
            return
        ptype = self.type_combo.currentText()
        rec = self.manager.active_record_id
        if not in_view and not rec:
            QMessageBox.information(self, tr("Build"), tr("Set an active record first, or use In View."))
            return
        extent = None
        if in_view:
            canvas = self.iface.mapCanvas()
            xf = QgsCoordinateTransform(canvas.mapSettings().destinationCrs(), fab.records.crs(),
                                        QgsProject.instance())
            extent = xf.transformBoundingBox(canvas.extent())
        try:
            rep = build_parcels(fab, ptype, None if in_view else rec, extent)
        except Exception as e:
            QMessageBox.critical(self, tr("Build"), tr("Build failed: %s") % e)
            return
        self.iface.mapCanvas().refresh()
        self._fill()
        msg = "%s: %s" % (ptype, rep.summary())
        if rep.issues:
            IssuesDialog(self.iface, "Build %s" % ptype, msg, rep.issues, fab.records.crs()).show()
        else:
            self.iface.messageBar().pushSuccess(tr("Parcel Fabric"), msg)

    def _current_only(self, on):
        fab = self.manager.active
        if fab:
            fab.set_show_only_current(on)
            self.iface.mapCanvas().refresh()
