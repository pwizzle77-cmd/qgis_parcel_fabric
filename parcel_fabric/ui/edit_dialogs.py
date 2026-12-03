# -*- coding: utf-8 -*-
"""Split, Divide, Merge and Copy Parallel windows.

Each one works on the features selected in the fabric's Parcels (or Parcel
Lines) layer, or the matching Unposted layer, and the active record.  They
stay open, so you can do several edits in a row.  Merge closes after a
successful merge.
"""

import math

from qgis.core import Qgis, QgsGeometry, QgsPointXY
from qgis.gui import QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QCursor
from qgis.PyQt.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QRadioButton, QSpinBox,
    QVBoxLayout,
)

from ..core import edits as E
from ..core import units as U
from .issues_dialog import IssuesDialog
from .map_tools import DrawLineTool, PickHistoricLineTool, PickLineTool
from .record_dialog import DOC_FILTER, RecordDialog
from ..i18n import tr


def records_of(fabric, features):
    """GlobalID -> a feature that was created by it, for every distinct
    CreatedByRecord among ``features`` (in the order first seen)."""
    out = {}
    for f in features:
        gid = f["CreatedByRecord"]
        if gid and gid not in out:
            out[gid] = f
    return out


def pick_record_from_selection(widget, manager, features):
    """Set the active record to the record that created one of ``features``.

    With one distinct record among them it is used directly; with more than
    one, a menu at the cursor offers each by name. Does nothing (after a
    message) if none of them have a record."""
    fab = manager.active
    if fab is None:
        return
    found = records_of(fab, features)
    if not found:
        QMessageBox.information(widget, widget.windowTitle(),
                                tr("The selected feature(s) have no record to use."))
        return
    if len(found) == 1:
        manager.set_active_record(next(iter(found)))
        return
    menu = QMenu(widget)
    for gid, f in found.items():
        rec = fab.record_by_id(gid)
        name = ((rec["Name"] if rec is not None else None) or f["ParcelNumber"] or f["Name"] or gid)
        action = menu.addAction(str(name))
        action.setData(gid)
    chosen = menu.exec(QCursor.pos())
    if chosen is not None:
        manager.set_active_record(chosen.data())


def new_record_for(widget, manager):
    """File a new record (book/page, a scan or link) and make it active -
    so an edit like Merge or Split has its own instrument, not a parent's old one."""
    fab = manager.active
    if fab is None:
        return
    dlg = RecordDialog(fab, parent=widget)
    dlg.activate.setChecked(True)      # the whole point here is to use it for this edit
    if not dlg.exec():
        return
    v = dlg.values()
    try:
        gid = fab.create_record(**v)
        if dlg.doc_src:
            path, doc_hash = dlg.store_document(gid)
            fab.update_record(gid, doc_url=path, doc_hash=doc_hash)
    except Exception as e:
        QMessageBox.critical(widget, tr("New Record"), str(e))
        return
    if dlg.activate.isChecked():
        manager.set_active_record(gid)


class AttachDocumentDialog(QDialog):
    """Book, page and a file. Enough to file the deed behind a split or merge."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Attach document"))
        self.setMinimumWidth(420)
        self.doc_src = None
        form = QFormLayout()
        self.rtype = QComboBox()
        from ..core import schema as S
        self.rtype.addItems(S.RECORD_TYPES)
        self.rtype.setCurrentText("Deed")
        bp = QHBoxLayout()
        self.book = QLineEdit()
        self.page = QLineEdit()
        self.book.setPlaceholderText(tr("Book"))
        self.page.setPlaceholderText(tr("Page"))
        bp.addWidget(self.book)
        bp.addWidget(QLabel(tr("Page")))
        bp.addWidget(self.page)
        row = QHBoxLayout()
        self.doc = QLineEdit()
        self.doc.setPlaceholderText(tr("Scan or PDF"))
        browse = QPushButton(tr("Browse..."))
        browse.clicked.connect(self._browse)
        row.addWidget(self.doc, 1)
        row.addWidget(browse)
        form.addRow(tr("Type"), self.rtype)
        form.addRow(tr("Book"), bp)
        form.addRow(tr("File"), row)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        note = QLabel(tr("Filed on the parcels this edit creates, as well as the record that "
                      "already created them. If no record is active yet, this one is."))
        note.setWordWrap(True)
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Attach document"), "", DOC_FILTER)
        if path:
            self.doc_src = path
            self.doc.setText(path)

    def _ok(self):
        if not (self.book.text().strip() or self.page.text().strip() or self.doc_src):
            QMessageBox.warning(self, tr("Attach document"), tr("Enter a book and page, or choose a file."))
            return
        self.accept()

    def values(self):
        rtype = self.rtype.currentText().strip() or "Deed"
        book, page = self.book.text().strip(), self.page.text().strip()
        bits = [rtype, "Book %s" % book if book else "", "Page %s" % page if page else ""]
        name = " ".join(p for p in bits if p)
        if not name and self.doc_src:
            import os
            name = os.path.splitext(os.path.basename(self.doc_src))[0]
        return {"name": name or "Document", "rtype": rtype, "book": book, "page": page,
                "doc_src": self.doc_src}


def _store_scan(fabric, gid, values):
    """Copy the attached file into the document folder. Returns (path, hash)."""
    src = values.get("doc_src")
    root = fabric.settings.get("doc_root", "")
    if not src or not root:
        return src or "", None
    from ..core import documents as D
    folder = fabric.settings.get("doc_folder_pattern") or D.DEFAULT_FOLDER
    pattern = fabric.settings.get("doc_name_pattern") or D.DEFAULT_NAME
    tokens = D.record_values(values["name"], values["rtype"], values["book"], values["page"], None, gid)
    return D.store(src, root, folder, pattern, tokens)


class _EditWindow(QDialog):
    TITLE = ""
    HELP = ""
    LAYER = "parcels"         # which layer's selection the window uses
    ATTACH = False            # Split and Merge file extra deeds on the parcels they create

    def __init__(self, iface, manager, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.manager = manager
        self.canvas = iface.mapCanvas()
        self.setWindowTitle(self.TITLE)
        self.setMinimumWidth(460)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.band = QgsRubberBand(self.canvas, Qgis.GeometryType.Line)
        self.band.setColor(QColor(200, 0, 120))
        self.band.setWidth(2)
        self.lay = QVBoxLayout(self)
        self.sel_lbl = QLabel()
        self.sel_lbl.setWordWrap(True)
        self.lay.addWidget(self.sel_lbl)
        rec_row = QHBoxLayout()
        self.rec_lbl = QLabel()
        self.rec_lbl.setWordWrap(True)
        rec_row.addWidget(self.rec_lbl, 1)
        self.use_rec_btn = QPushButton(tr("Use selected parcel's record"))
        self.use_rec_btn.setToolTip(tr("Set the active record to the one that created the "
                                    "selected parcel (or pick from theirs, if they differ)."))
        self.use_rec_btn.clicked.connect(
            lambda: pick_record_from_selection(self, self.manager, self.selected()))
        rec_row.addWidget(self.use_rec_btn)
        self.new_rec_btn = QPushButton(tr("New Record..."))
        self.new_rec_btn.setToolTip(tr("File the plat, deed or agreement behind this edit (book, page, "
                                    "and a scan or link), and make it the active record. "
                                    "Hold is checked, so the result stays on Unposted Parcels "
                                    "until you post it."))
        self.new_rec_btn.clicked.connect(self._new_record)
        rec_row.addWidget(self.new_rec_btn)
        self.lay.addLayout(rec_row)
        self._extra_docs = []
        if self.ATTACH:
            doc_row = QHBoxLayout()
            attach = QPushButton(tr("Attach document..."))
            attach.setToolTip(tr("File the deed for this split or merge (book, page, and a scan) "
                              "on the parcels it creates. The active record stays the one that creates them."))
            attach.clicked.connect(self._attach_document)
            self._docs_lbl = QLabel("")
            self._docs_lbl.setWordWrap(True)
            doc_row.addWidget(attach)
            doc_row.addWidget(self._docs_lbl, 1)
            self.lay.addLayout(doc_row)
        self._watched = []
        fab = manager.active
        if fab is not None:
            for lyr in self._layers():
                lyr.selectionChanged.connect(self._sel_changed)
                self._watched.append(lyr)
        manager.activeRecordChanged.connect(self._rec_changed)

    # -- to build in subclasses ----------------------------------------
    def _finish_ui(self):
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Close)
        self.bb.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._run)
        self.bb.rejected.connect(self.close)
        self.lay.addWidget(self.bb)
        self._sel_changed()
        self._rec_changed()

    def _layers(self):
        from ..core import drafts
        from ..core import schema as S
        fab = self.manager.active
        if fab is None:
            return []
        roles = (S.ROLE_PARCELS,) if self.LAYER == "parcels" else (S.ROLE_LINES, S.ROLE_CONNECTIONS)
        return drafts.source_layers(fab, roles)

    def selected(self):
        if self.manager.active is None:
            return []
        seen = {}
        for lyr in self._layers():
            for feat in lyr.getSelectedFeatures():
                seen[feat.id()] = feat
        return list(seen.values())

    def _sel_changed(self, *_):
        sel = self.selected()
        what = "parcel" if self.LAYER == "parcels" else "line"
        self.sel_lbl.setText(tr("<b>%d %s(s) selected.</b> %s") % (len(sel), what, self.HELP))
        fab = self.manager.active
        self.use_rec_btn.setEnabled(bool(fab is not None and records_of(fab, sel)))
        self.on_selection()

    def on_selection(self):
        pass

    def _new_record(self):
        new_record_for(self, self.manager)

    def _attach_document(self):
        fab = self.manager.active
        if fab is None:
            return
        dlg = AttachDocumentDialog(self)
        if not dlg.exec():
            return
        values = dlg.values()
        try:
            gid = fab.create_record(values["name"], values["rtype"], book=values["book"], page=values["page"])
            if values["doc_src"]:
                path, doc_hash = _store_scan(fab, gid, values)
                fab.update_record(gid, doc_url=path, doc_hash=doc_hash)
        except Exception as e:
            QMessageBox.critical(self, tr("Attach document"), str(e))
            return
        if not self.manager.active_record_id:
            self.manager.set_active_record(gid)
        else:
            self._extra_docs.append(gid)
            self._show_extra_docs()

    def _show_extra_docs(self):
        fab = self.manager.active
        names = []
        for gid in self._extra_docs:
            rec = fab.record_by_id(gid) if fab is not None else None
            names.append((rec["Name"] if rec is not None else None) or gid)
        self._docs_lbl.setText(tr("Also on the new parcels: %s") % "; ".join(names))

    def _remember_documents(self, fab, parents, res):
        """Link deeds filed in this window onto the parcels the edit just wrote."""
        if not self._extra_docs or res is None:
            return
        from ..core import parcel_documents as PD
        kids = E._by_gid(fab, res.child_ids)
        for gid in self._extra_docs:
            try:
                PD.carry(fab, parents, kids, gid)
            except Exception as e:
                res.messages.append("saved, but a document was not linked: %s" % e)
        self._extra_docs = []
        if hasattr(self, "_docs_lbl"):
            self._docs_lbl.setText("")

    def _record_held(self):
        from .records_dock import edits_unposted
        return edits_unposted(self.manager.active_record())

    def _where(self):
        if self._record_held():
            return "Saved on Unposted Parcels until you post this record."
        return "Saved on the live map."

    def _rec_changed(self, *_):
        rec = self.manager.active_record()
        if rec is None:
            self.rec_lbl.setText(tr("<span style='color:#b3261e'>No active record - set one in the "
                                 "Records panel first.</span>"))
        elif self._record_held():
            self.rec_lbl.setText(tr("Edits will belong to record <b>%s</b>. "
                                 "They go on <b>Unposted Parcels</b> until you post this record.")
                                 % (rec["Name"] or rec["GlobalID"]))
        else:
            self.rec_lbl.setText(tr("Edits will belong to record <b>%s</b>. "
                                 "They go on the <b>live map</b> because this record was posted. "
                                 "File a new record to keep the next edit on Unposted Parcels.")
                                 % (rec["Name"] or rec["GlobalID"]))
        if hasattr(self, "fate"):
            if self._record_held():
                self.fate.setText(tr("The parcels you merge stay on the live map until you post. "
                                  "The merged parcel is drawn on Unposted Parcels."))
            else:
                self.fate.setText(tr("The parents and the lines between them are retired. "
                                  "The merged parcel stays on the live map."))

    def show_line(self, geoms):
        fab = self.manager.active
        self.band.reset(Qgis.GeometryType.Line)
        if fab is None or not geoms:
            return
        self.band.setToGeometry(QgsGeometry.collectGeometry(geoms), fab.points.crs())

    def report(self, res):
        self.iface.mapCanvas().refresh()
        msg = "%s: %s %s" % (self.TITLE, res.summary(), self._where())
        if res.issues:
            IssuesDialog(self.iface, self.TITLE, msg, res.issues, self.manager.active.records.crs()).show()
        else:
            self.iface.messageBar().pushSuccess(tr("Parcel Fabric"), msg)

    def _run(self):
        fab = self.manager.active
        if fab is None:
            return
        try:
            res = self.apply(fab, self.manager.active_record_id)
        except E.EditError as e:
            QMessageBox.warning(self, self.TITLE, str(e))
            return
        except Exception as e:          # keep QGIS alive; show what happened
            QMessageBox.critical(self, self.TITLE, tr("%s failed: %s") % (self.TITLE, e))
            return
        if res is not None:
            self.band.reset(Qgis.GeometryType.Line)
            for lyr in self._layers():
                lyr.removeSelection()
            self.report(res)
            self.after_apply(res)

    def after_apply(self, res=None):
        pass

    def closeEvent(self, e):
        self.band.reset(Qgis.GeometryType.Line)
        self.canvas.scene().removeItem(self.band)
        for lyr in self._watched:
            try:
                lyr.selectionChanged.disconnect(self._sel_changed)
            except (TypeError, RuntimeError):
                pass
        try:
            self.manager.activeRecordChanged.disconnect(self._rec_changed)
        except (TypeError, RuntimeError):
            pass
        self.release_tools()
        super().closeEvent(e)

    def release_tools(self):
        pass


def _remainder_choice(lay):
    a = QRadioButton(tr("Every piece becomes a new parcel (the parent is retired)"))
    b = QRadioButton(tr("The largest piece stays the parent parcel (keeps its number and record)"))
    g = QButtonGroup(lay.parentWidget())
    g.addButton(a)
    g.addButton(b)
    a.setChecked(True)
    lay.addWidget(QLabel(tr("<b>Remainder</b>")))
    lay.addWidget(a)
    lay.addWidget(b)
    return b


# --------------------------------------------------------------------------
class SplitWindow(_EditWindow):
    TITLE = "Split Parcel"
    HELP = "Select ONE parcel, then draw a cut or click the old sides of a merged parcel."
    ATTACH = True

    def __init__(self, iface, manager, parent=None):
        super().__init__(iface, manager, parent)
        self.cut = None
        self._hist = []
        self._candidates = []
        # Retired lines stay filtered off the layer. This band draws only the old sides of the
        # selected parcel, and only while Use historic lines is the map tool.
        self.hist_band = QgsRubberBand(self.canvas, Qgis.GeometryType.Line)
        self.hist_band.setColor(QColor(0, 90, 220))
        self.hist_band.setWidth(3)
        self.hist_band.setLineStyle(Qt.PenStyle.DashLine)
        self.tool = DrawLineTool(self.canvas, lambda: self.manager.active, self._target_geometry)
        self.tool.finished.connect(self._drawn)
        self.hist_tool = PickHistoricLineTool(
            self.canvas, lambda: self.manager.active, self._target_geometry, self._historic_active)
        self.hist_tool.picked.connect(self._historic_picked)
        row = QHBoxLayout()
        draw = QPushButton(tr("Draw Cut Line"))
        draw.clicked.connect(lambda: self.canvas.setMapTool(self.tool))
        historic = QPushButton(tr("Use historic lines"))
        historic.setToolTip(tr("Draws the old sides of the selected parcel in blue. Click each side to use it. "
                            "Click a side again to drop it. Right-click to stop picking."))
        historic.clicked.connect(self._start_historic)
        self.cut_lbl = QLabel(tr("No cut line yet."))
        self.cut_lbl.setWordWrap(True)
        row.addWidget(draw)
        row.addWidget(historic)
        row.addWidget(self.cut_lbl, 1)
        self.lay.addLayout(row)
        tip = QLabel(tr("Select the parcel FIRST, then Draw Cut Line: both ends of the line must land on "
                     "that parcel's own boundary (anywhere along a side, not only at an existing corner "
                     "- click near the edge and it snaps onto it).\n\n"
                     "A straight line all the way across makes two pieces. To cut a square or a section "
                     "out of one side instead, click several points: start on the boundary, go in and "
                     "around the piece you're cutting off, and end back on the boundary (right-click to "
                     "finish) - the piece is bounded by your clicks on one side and the parcel's own edge "
                     "on the other.\n\n"
                     "Where the line crosses a boundary line, that line is split in two (the old one is "
                     "retired). Points along it become corners.\n\n"
                     "A parcel that was merged still has its old sides. The map hides retired lines, so "
                     "Use historic lines draws those sides in blue for the selected parcel. Click them. "
                     "They are joined into the one cut, and a side that already lies on the outside line "
                     "is not drawn again.\n\n"
                     "To split by a deed's calls instead, enter or paste them in Traverse, select the "
                     "parent parcel, and press Split Selected Parcel there."))
        tip.setWordWrap(True)
        tip.setStyleSheet("color: palette(mid);")
        self.lay.addWidget(tip)
        self.keep = _remainder_choice(self.lay)
        self._finish_ui()

    def _target_geometry(self):
        sel = self.selected()
        return sel[0].geometry() if len(sel) == 1 else None

    def on_selection(self):
        if self.canvas.mapTool() is self.hist_tool:
            self._hist = []
            self.cut = None
            self.band.reset(Qgis.GeometryType.Line)
            self._load_historic_candidates()

    def _start_historic(self):
        if self.canvas.mapTool() is self.hist_tool:
            self._load_historic_candidates()
        else:
            self.canvas.setMapTool(self.hist_tool)

    def _historic_active(self, on):
        if on:
            self._load_historic_candidates()
        else:
            self.hist_band.reset(Qgis.GeometryType.Line)

    def _load_historic_candidates(self):
        fab = self.manager.active
        geom = self._target_geometry()
        self._candidates = []
        self.hist_band.reset(Qgis.GeometryType.Line)
        if fab is None or geom is None or geom.isEmpty():
            if not self._hist:
                self.cut_lbl.setText(tr("Select one parcel first."))
            return
        for feat in E.historic_lines_in(fab, geom):
            g = feat.geometry()
            if g is not None and not g.isEmpty():
                self._candidates.append((feat["GlobalID"], QgsGeometry(g)))
        self._paint_historic_candidates()

    def _paint_historic_candidates(self):
        fab = self.manager.active
        picked = {g for g, _geom in self._hist}
        geoms = [geom for gid, geom in self._candidates if gid not in picked]
        self.hist_band.reset(Qgis.GeometryType.Line)
        if fab is not None and geoms:
            self.hist_band.setToGeometry(QgsGeometry.collectGeometry(geoms), fab.points.crs())
        if self._hist:
            return
        n = len(self._candidates)
        if n:
            self.cut_lbl.setText(tr("%d old line(s) in this parcel. Click the sides to use.") % n)
        else:
            self.cut_lbl.setText(tr("No old lines in this parcel."))

    def _drawn(self, pts):
        self._hist = []
        self._candidates = []
        self.cut = QgsGeometry.fromPolylineXY(pts)
        self.show_line([self.cut])
        length = self.cut.length()
        self.cut_lbl.setText(tr("Cut line: %d point(s), %.2f ft.") % (len(pts), length))
        self.iface.actionPan().trigger()

    def _historic_picked(self, feat):
        gid = feat["GlobalID"]
        if any(g == gid for g, _geom in self._hist):
            self._hist = [(g, geom) for g, geom in self._hist if g != gid]
        else:
            self._hist.append((gid, QgsGeometry(feat.geometry())))
        self.cut = None
        self._show_historic()
        self._paint_historic_candidates()

    def _show_historic(self):
        if not self._hist:
            self.cut_lbl.setText(tr("No old lines picked."))
            self.band.reset(Qgis.GeometryType.Line)
            return
        fab = self.manager.active
        geoms = [geom for _gid, geom in self._hist]
        try:
            joined = E.join_lines(geoms, fab.tolerance if fab is not None else 0.01)
        except E.EditError as e:
            self.show_line(geoms)
            self.cut_lbl.setText(tr("%d old line(s). %s") % (len(self._hist), e))
            return
        self.show_line([joined])
        self.cut_lbl.setText(tr("%d old line(s), joined into one cut.") % len(self._hist))

    def apply(self, fab, record):
        sel = self.selected()
        if len(sel) != 1:
            raise E.EditError("Select exactly one parcel to split.")
        if self._hist:
            geoms = [E.join_lines([geom for _gid, geom in self._hist], fab.tolerance)]
        elif self.cut is not None:
            geoms = [self.cut]
        else:
            raise E.EditError("Draw the cut line, or use historic lines and click the old sides.")
        res = E.cut_parcel(fab, sel[0], geoms, record, "Split", self.keep.isChecked())
        self._remember_documents(fab, sel, res)
        return res

    def after_apply(self, res=None):
        self.cut = None
        self._hist = []
        self._candidates = []
        self.hist_band.reset(Qgis.GeometryType.Line)
        self.cut_lbl.setText(tr("No cut line yet."))

    def release_tools(self):
        if self.canvas.mapTool() in (self.tool, self.hist_tool):
            self.canvas.unsetMapTool(self.canvas.mapTool())
        self.tool.cleanup()
        self.hist_band.reset(Qgis.GeometryType.Line)
        self.canvas.scene().removeItem(self.hist_band)


# --------------------------------------------------------------------------
class DivideWindow(_EditWindow):
    TITLE = "Divide Parcel"
    HELP = "Select ONE parcel, set how to divide it, Preview, then Apply."

    def __init__(self, iface, manager, parent=None):
        super().__init__(iface, manager, parent)
        self.cuts = []
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItem(tr("Into equal areas"), "equal_area")
        self.mode.addItem(tr("Into equal widths"), "equal_width")
        self.mode.addItem(tr("Into pieces of a set area (rest is the remainder)"), "area")
        self.count = QSpinBox()
        self.count.setRange(2, 500)
        self.count.setValue(2)
        arow = QHBoxLayout()
        self.area = QLineEdit()
        self.area.setPlaceholderText("e.g. 1.0")
        self.area_unit = QComboBox()
        self.area_unit.addItem(tr("acres"), 43560.0)
        self.area_unit.addItem(tr("sq ft"), 1.0)
        arow.addWidget(self.area, 1)
        arow.addWidget(self.area_unit)
        brow = QHBoxLayout()
        self.bearing = QLineEdit("N 0-00-00 E")
        self.bearing.setToolTip(tr("Cut lines run in this direction, e.g. parallel to a side line"))
        pick = QPushButton(tr("Pick a Line"))
        pick.setToolTip(tr("Click a fabric line to cut parallel to it"))
        self.pick_tool = PickLineTool(self.canvas, lambda: self.manager.active)
        self.pick_tool.picked.connect(self._picked_line)
        pick.clicked.connect(lambda: self.canvas.setMapTool(self.pick_tool))
        brow.addWidget(self.bearing, 1)
        brow.addWidget(pick)
        self.flip = QCheckBox(tr("Start measuring from the other side"))
        form.addRow(tr("Divide"), self.mode)
        form.addRow(tr("Number of parts"), self.count)
        form.addRow(tr("Area of each piece"), arow)
        form.addRow(tr("Cut lines run"), brow)
        form.addRow("", self.flip)
        self.lay.addLayout(form)
        prev = QPushButton(tr("Preview"))
        prev.clicked.connect(self._preview)
        self.prev_lbl = QLabel()
        self.prev_lbl.setWordWrap(True)
        self.lay.addWidget(prev)
        self.lay.addWidget(self.prev_lbl)
        self.keep = _remainder_choice(self.lay)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        for w in (self.count, ):
            w.valueChanged.connect(self._clear_preview)
        self.flip.toggled.connect(self._clear_preview)
        self.bearing.textChanged.connect(self._clear_preview)
        self.area.textChanged.connect(self._clear_preview)
        self._mode_changed()
        self._finish_ui()

    def _mode_changed(self, *_):
        by_area = self.mode.currentData() == "area"
        self.count.setEnabled(not by_area)
        self.area.setEnabled(by_area)
        self.area_unit.setEnabled(by_area)
        self._clear_preview()

    def on_selection(self):
        self._clear_preview()

    def _clear_preview(self, *_):
        self.cuts = []
        if hasattr(self, "prev_lbl"):
            self.prev_lbl.setText("")
        self.band.reset(Qgis.GeometryType.Line)

    def _picked_line(self, f):
        try:
            d = float(f["Direction"])
            az = math.radians(d)
        except (TypeError, ValueError):
            g = f.geometry().constGet()
            s, e = g.startPoint(), g.endPoint()
            az, _ = U.inverse(s.x(), s.y(), e.x(), e.y())
        self.bearing.setText(U.azimuth_to_bearing(az))
        self.iface.actionPan().trigger()

    def _compute(self):
        fab = self.manager.active
        sel = self.selected()
        if len(sel) != 1:
            raise E.EditError("Select exactly one parcel to divide.")
        try:
            az = U.parse_bearing(self.bearing.text(), fab.packed_dms)
        except U.ParseError as e:
            raise E.EditError(str(e))
        area = None
        if self.mode.currentData() == "area":
            try:
                area = float(self.area.text().replace(",", "")) * self.area_unit.currentData()
            except ValueError:
                raise E.EditError("Enter the area of each piece.")
        cuts = E.divide_cuts(sel[0].geometry(), az, self.mode.currentData(), self.count.value(),
                             area, self.flip.isChecked())
        return sel[0], cuts

    def _preview(self):
        try:
            parent, cuts = self._compute()
            inside = E.clip_cuts(self.manager.active, parent.geometry(), cuts)
            pieces = E._pieces(parent.geometry(), inside)
        except E.EditError as e:
            QMessageBox.warning(self, self.TITLE, str(e))
            return
        self.cuts = cuts
        self.show_line([QgsGeometry.fromPolylineXY([QgsPointXY(*p) for p in c]) for c in inside])
        areas = sorted((g.area() for g in pieces), reverse=True)
        self.prev_lbl.setText(tr("%d pieces: %s") % (len(areas), ", ".join(
            "%.3f ac" % (a / 43560.0) for a in areas)))

    def apply(self, fab, record):
        parent, cuts = self._compute()
        hint = None
        if self.mode.currentData() == "area" and self.keep.isChecked():
            # the remainder is the piece that isn't the set area
            target = float(self.area.text().replace(",", "")) * self.area_unit.currentData()
            pieces = E._pieces(parent.geometry(), E.clip_cuts(fab, parent.geometry(), cuts))
            hint = max(pieces, key=lambda g: abs(g.area() - target)).pointOnSurface()
        return E.cut_parcel(fab, parent, cuts, record, "Divide", self.keep.isChecked(),
                            remainder_point=hint)

    def release_tools(self):
        if self.canvas.mapTool() is self.pick_tool:
            self.canvas.unsetMapTool(self.pick_tool)


# --------------------------------------------------------------------------
class MergeWindow(_EditWindow):
    TITLE = "Merge Parcels"
    HELP = "Select two or more parcels of the same type."
    ATTACH = True

    def __init__(self, iface, manager, parent=None):
        super().__init__(iface, manager, parent)
        form = QFormLayout()
        self.number = QComboBox()
        form.addRow(tr("Merged parcel number"), self.number)
        self.apart = QCheckBox(tr("Join parcels that don't touch (one multi-polygon parcel)"))
        fab = manager.active
        if fab is not None and not fab.multipart:
            self.apart.setEnabled(False)
            self.apart.setToolTip(tr("Turn on multi-polygon parcels in Fabric Settings first"))
        form.addRow("", self.apart)
        self.lay.addLayout(form)
        self.fate = QLabel()
        self.fate.setWordWrap(True)
        self.fate.setStyleSheet("color: palette(mid);")
        self.lay.addWidget(self.fate)
        self._finish_ui()

    def on_selection(self):
        if not hasattr(self, "number"):
            return
        self.number.clear()
        self.number.addItem(tr("New number (next unused)"), None)
        for f in self.selected():
            if f["ParcelNumber"]:
                self.number.addItem(tr("Keep %s") % f["ParcelNumber"], str(f["ParcelNumber"]))

    def apply(self, fab, record):
        sel = self.selected()
        res = E.merge_parcels(fab, sel, record, self.number.currentData(), self.apart.isChecked())
        self._remember_documents(fab, sel, res)
        return res

    def after_apply(self, res=None):
        if res is None or res.issues:
            return
        QMessageBox.information(self.iface.mainWindow(), self.TITLE,
                                tr("Merge succeeded. %s %s") % (res.summary(), self._where()))
        self.close()


# --------------------------------------------------------------------------
class SeparateWindow(_EditWindow):
    TITLE = "Separate Parcel"
    HELP = "Select ONE multi-polygon parcel. Each of its polygons becomes its own parcel."

    def __init__(self, iface, manager, parent=None):
        super().__init__(iface, manager, parent)
        self.keep = _remainder_choice(self.lay)
        self.keep.setChecked(True)
        self._finish_ui()

    def apply(self, fab, record):
        sel = self.selected()
        if len(sel) != 1:
            raise E.EditError("Select exactly one parcel to separate.")
        return E.separate_parcel(fab, sel[0], record, self.keep.isChecked())


# --------------------------------------------------------------------------
class CopyParallelWindow(_EditWindow):
    TITLE = "Copy Parallel"
    LAYER = "lines"
    HELP = "Select fabric lines (Parcel Lines or Connections) to copy at an offset."

    def __init__(self, iface, manager, parent=None):
        super().__init__(iface, manager, parent)
        form = QFormLayout()
        self.dist = QLineEdit("10")
        self.dist.setToolTip(tr("Feet, or add m / ch / rd"))
        self.side = QComboBox()
        self.side.addItem(tr("Right of each line's direction"), "right")
        self.side.addItem(tr("Left of each line's direction"), "left")
        self.target = QComboBox()
        fab = manager.active
        if fab is not None:
            self.target.addItems(fab.parcel_types + ["Connections"])
            self.target.setCurrentText("Connections")
        form.addRow(tr("Offset"), self.dist)
        form.addRow(tr("Side"), self.side)
        form.addRow(tr("Copies go to"), self.target)
        self.lay.addLayout(form)
        prev = QPushButton(tr("Preview"))
        prev.clicked.connect(self._preview)
        self.lay.addWidget(prev)
        self._finish_ui()

    def _distance(self, fab):
        try:
            return U.parse_distance(self.dist.text(), fab.foot_m)
        except U.ParseError as e:
            raise E.EditError(str(e))

    def _preview(self):
        fab = self.manager.active
        try:
            d = self._distance(fab)
            sign = 1 if self.side.currentData() == "right" else -1
            geoms = []
            from ..core import geomops as G
            from ..core.build import _single_curve
            for f in self.selected():
                c = _single_curve(f.geometry())
                kind, data, _ = E._parts(c)
                if kind == "arc" and G.arc_center(*data) is not None:
                    s, m, e = G.offset_arc(*data, sign * d)
                    geoms.append(QgsGeometry(E._arc_geom(s, m, e).constGet().segmentize()))
                elif len(data) >= 2:
                    a, b = G.offset_segment(data[0], data[-1], sign * d)
                    geoms.append(QgsGeometry.fromPolylineXY([QgsPointXY(*a), QgsPointXY(*b)]))
        except (E.EditError, ValueError) as e:
            QMessageBox.warning(self, self.TITLE, str(e))
            return
        self.show_line(geoms)

    def apply(self, fab, record):
        return E.copy_parallel(fab, self.selected(), self._distance(fab), self.side.currentData(),
                               self.target.currentText(), record)


# --------------------------------------------------------------------------
class SubdivideWindow(_EditWindow):
    TITLE = "Subdivide Block"
    HELP = "Select ONE block parcel, pick its street frontage line, set the lots, Preview, then Apply."

    def __init__(self, iface, manager, parent=None):
        super().__init__(iface, manager, parent)
        self.cuts, self.pieces = [], []
        form = QFormLayout()
        frow = QHBoxLayout()
        self.frontage = QLineEdit("N 90-00-00 E")
        self.frontage.setToolTip(tr("Bearing of the street frontage; lot lines run square to it"))
        pick = QPushButton(tr("Pick Frontage Line"))
        self.pick_tool = PickLineTool(self.canvas, lambda: self.manager.active)
        self.pick_tool.picked.connect(self._picked)
        pick.clicked.connect(lambda: self.canvas.setMapTool(self.pick_tool))
        frow.addWidget(self.frontage, 1)
        frow.addWidget(pick)
        form.addRow(tr("Frontage runs"), frow)
        srow = QHBoxLayout()
        self.subdiv = QLineEdit()
        self.subdiv.setPlaceholderText(tr("Subdivision name"))
        self.block = QLineEdit()
        self.block.setPlaceholderText(tr("Block"))
        self.lot_start = QSpinBox()
        self.lot_start.setRange(1, 9999)
        self.lot_start.setValue(1)
        srow.addWidget(self.subdiv, 2)
        srow.addWidget(QLabel(tr("Block")))
        srow.addWidget(self.block)
        srow.addWidget(QLabel(tr("First lot")))
        srow.addWidget(self.lot_start)
        form.addRow(tr("Subdivision"), srow)
        lrow = QHBoxLayout()
        self.by_width = QRadioButton(tr("Lots"))
        self.by_count = QRadioButton(tr("or"))
        g = QButtonGroup(self)
        g.addButton(self.by_width)
        g.addButton(self.by_count)
        self.by_width.setChecked(True)
        self.width = QLineEdit("100")
        self.width.setToolTip(tr("Frontage of each lot (feet); the rest is the remainder lot"))
        self.count = QSpinBox()
        self.count.setRange(2, 500)
        self.count.setValue(4)
        lrow.addWidget(self.by_width)
        lrow.addWidget(self.width)
        lrow.addWidget(QLabel(tr("ft wide")))
        lrow.addWidget(self.by_count)
        lrow.addWidget(self.count)
        lrow.addWidget(QLabel(tr("lots of equal frontage")))
        lrow.addStretch(1)
        form.addRow(tr("Lots"), lrow)
        self.double = QCheckBox(tr("Lots on both sides (split the block front-to-back first)"))
        self.flip = QCheckBox(tr("Start from the other end"))
        form.addRow("", self.double)
        form.addRow("", self.flip)
        zrow = QHBoxLayout()
        self.min_area = QLineEdit("")
        self.min_area.setPlaceholderText("e.g. 0.5")
        self.min_unit = QComboBox()
        self.min_unit.addItem(tr("acres"), 43560.0)
        self.min_unit.addItem(tr("sq ft"), 1.0)
        self.min_front = QLineEdit("")
        self.min_front.setPlaceholderText("e.g. 75")
        zrow.addWidget(QLabel(tr("Min area")))
        zrow.addWidget(self.min_area)
        zrow.addWidget(self.min_unit)
        zrow.addWidget(QLabel(tr("Min frontage (ft)")))
        zrow.addWidget(self.min_front)
        form.addRow(tr("Zoning"), zrow)
        self.lay.addLayout(form)
        prev = QPushButton(tr("Preview"))
        prev.clicked.connect(self._preview)
        self.lay.addWidget(prev)
        self.prev_lbl = QLabel()
        self.prev_lbl.setWordWrap(True)
        self.prev_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.lay.addWidget(self.prev_lbl)
        self._finish_ui()

    def _picked(self, f):
        try:
            az = math.radians(float(f["Direction"]))
        except (TypeError, ValueError):
            g = f.geometry().constGet()
            s, e = g.startPoint(), g.endPoint()
            az, _ = U.inverse(s.x(), s.y(), e.x(), e.y())
        self.frontage.setText(U.azimuth_to_bearing(az))
        self.iface.actionPan().trigger()

    def _num(self, w):
        t = w.text().replace(",", "").strip()
        return float(t) if t else None

    def _compute(self):
        fab = self.manager.active
        sel = self.selected()
        if len(sel) != 1:
            raise E.EditError("Select exactly one block parcel.")
        try:
            front = U.parse_bearing(self.frontage.text(), fab.packed_dms)
        except U.ParseError as e:
            raise E.EditError(str(e))
        geom = sel[0].geometry()
        lot_az = (front + math.pi / 2) % (2 * math.pi)      # lot lines run square to the street
        cuts = []
        halves = [geom]
        if self.double.isChecked():
            mid = E.divide_cuts(geom, front, "equal_area", 2)
            cuts += mid
            inside = E.clip_cuts(fab, geom, mid)
            halves = E._pieces(geom, inside)
        for h in halves:
            try:
                if self.by_width.isChecked():
                    w = self._num(self.width)
                    cuts += E.divide_cuts(h, lot_az, "width", area=w, flip=self.flip.isChecked())
                else:
                    cuts += E.divide_cuts(h, lot_az, "equal_width", self.count.value(), flip=self.flip.isChecked())
            except ValueError as e:
                raise E.EditError(str(e))
        return sel[0], cuts, front

    def _preview(self):
        fab = self.manager.active
        try:
            parent, cuts, front = self._compute()
            inside = E.clip_cuts(fab, parent.geometry(), cuts)
            pieces = E._pieces(parent.geometry(), inside)
        except (E.EditError, ValueError) as e:
            QMessageBox.warning(self, self.TITLE, str(e))
            return
        self.cuts = cuts
        self.show_line([QgsGeometry.fromPolylineXY([QgsPointXY(*p) for p in c]) for c in inside])
        min_a = (self._num(self.min_area) or 0) * self.min_unit.currentData()
        min_f = self._num(self.min_front) or 0
        rows, bad = [], 0
        start = self.lot_start.value()
        ordered = sorted(pieces, key=lambda g: (-round(g.centroid().asPoint().y(), 1),
                                                 round(g.centroid().asPoint().x(), 1)))
        for i, g in enumerate(ordered):
            r = QgsGeometry(g)
            r.rotate(-math.degrees(front) + 90, g.centroid().asPoint())   # frontage now runs east-west
            width, depth = r.boundingBox().width(), r.boundingBox().height()
            fails = []
            if min_a and g.area() < min_a:
                fails.append("area")
            if min_f and width < min_f - 0.005:
                fails.append("frontage")
            bad += bool(fails)
            rows.append("<tr><td>%d</td><td>%.3f</td><td>%.1f x %.1f</td><td style='color:%s'>%s</td></tr>" % (
                start + i, g.area() / 43560.0, width, depth, "#b3261e" if fails else "#1b5e20",
                ("too small: " + ", ".join(fails)) if fails else "ok"))
        self.prev_lbl.setText(tr("<b>%d lots</b>%s<table><tr><th>Lot</th><th>Acres</th><th>Width x depth</th>"
                              "<th>Zoning</th></tr>%s</table>") % (
                                  len(pieces), " - <span style='color:#b3261e'>%d fail zoning</span>" % bad
                                  if bad else "", "".join(rows)))

    def apply(self, fab, record):
        parent, cuts, front = self._compute()
        res = E.cut_parcel(fab, parent, cuts, record, "Subdivide")
        try:
            n = E.stamp_lots(fab, parent["GlobalID"], self.subdiv.text().strip(), self.block.text().strip(),
                             self.lot_start.value(), front)
            if n:
                res.messages.append("lots %d-%d" % (self.lot_start.value(), self.lot_start.value() + n - 1))
        except Exception as e:
            res.messages.append("lots were cut but not labeled: %s" % e)
        return res

    def release_tools(self):
        if self.canvas.mapTool() is self.pick_tool:
            self.canvas.unsetMapTool(self.pick_tool)
