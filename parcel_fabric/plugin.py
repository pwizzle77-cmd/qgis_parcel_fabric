# -*- coding: utf-8 -*-
"""Parcel Fabric for QGIS - toolbar, menu and docks."""

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon, QKeySequence
from qgis.PyQt.QtWidgets import QApplication, QLabel, QMenu, QMessageBox, QToolButton
from .i18n import remove_translator, tr

try:
    from qgis.PyQt.QtGui import QAction
except ImportError:          # Qt5
    from qgis.PyQt.QtWidgets import QAction

HERE = os.path.dirname(__file__)


def icon(name):
    return QIcon(os.path.join(HERE, "icons", name + ".svg"))


class ParcelFabricPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.actions = []
        self.manager = None
        self.records_dock = None
        self.traverse_dock = None
        self.toolbar = None
        self._windows = {}

    # ------------------------------------------------------------------
    def initGui(self):
        from .core.manager import FabricManager
        self.manager = FabricManager()
        self.toolbar = self.iface.addToolBar(tr("Parcel Fabric"))
        self.toolbar.setObjectName("ParcelFabricToolbar")
        self._add("records", tr("Records"), self.show_records,
                  tr("Records panel: create records, set the active record, build parcels"),
                  "Alt+Shift+R")
        self._add("traverse", tr("Traverse"), self.show_traverse,
                  tr("Enter courses from a plat or deed and create fabric lines"),
                  "Alt+Shift+T")
        self._add("build", tr("Build Active Record"), self.build_active,
                  tr("Build parcels from the active record's closed loops"),
                  "Alt+Shift+B")
        self._add("numbers", tr("Assign Parcel Numbers"), self.assign_numbers,
                  tr("Number the selected parcels, or type the roll's parcel ID"),
                  "Alt+Shift+N")
        self._add("check", tr("Check Fabric"), self.check_fabric,
                  tr("Find open loops, gaps, overlaps, missing COGO and other problems"),
                  "Alt+Shift+C")
        self._rec_lbl = QLabel(tr("No active record"))
        self._rec_lbl.setStyleSheet("font-weight: bold; padding: 0 8px;")
        self.toolbar.addWidget(self._rec_lbl)
        self._add("split", tr("Split"), lambda: self._window("split"),
                  tr("Cut one parcel. Draw the line, or click the old sides of a parcel that was merged"))
        self._add("merge", tr("Merge"), lambda: self._window("merge"),
                  tr("Combine the selected parcels into one, and keep each parcel's documents"))
        self._add("post", tr("Post"), self.post_changes,
                  tr("Post held records to the live map. Several records can be checked off"))
        self._add("remove_draft", tr("Remove draft"), self.remove_drafts,
                  tr("Delete selected unposted parcels. The live map stays as it is"))
        self._next_lbl = QLabel("")
        self._next_lbl.setStyleSheet("color: palette(mid); padding: 0 6px;")
        self.toolbar.addWidget(self._next_lbl)
        self.manager.activeRecordChanged.connect(self._show_record)
        self.manager.activeFabricChanged.connect(self._show_record)
        self._show_record()
        self._more_menu = QMenu(self.toolbar)
        self._more_btn = QToolButton(self.toolbar)
        self._more_btn.setText(tr("More"))
        self._more_btn.setIcon(icon("fabric"))
        self._more_btn.setToolTip(tr("The rest of the parcel tools"))
        self._more_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._more_btn.setMenu(self._more_menu)
        self.toolbar.addWidget(self._more_btn)
        self._more("new_fabric", "New Fabric...", self.new_fabric,
                   "Create a parcel fabric in a GeoPackage or database")
        self._more("add_fabric", "Add Fabric to Map...", self.open_fabric,
                   "Add an existing parcel fabric to this project")
        self._more_menu.addSeparator()
        self._more("divide", "Divide Parcel", lambda: self._window("divide"),
                   "Divide a parcel into equal areas, equal widths or set-area lots")
        self._more("split", "Separate Multi-Polygon Parcel", lambda: self._window("separate"),
                   "Make each polygon of a parcel its own parcel")
        self._more("copy_parallel", "Copy Parallel", lambda: self._window("copy_parallel"),
                   "Offset copies of fabric lines (easements, right of way)")
        self._more("fabric", "Stacked Unit...", lambda: self._window("stack"),
                   "Another parcel number on the same polygon (condo or common area), with no new lines")
        self._more_menu.addSeparator()
        self._more("lineage", "Parcel Lineage", lambda: self._window("lineage"),
                   "Where a parcel came from and what it became")
        self._more("records", "Parcel Report...", lambda: self._window("parcel_report"),
                   "A one-page handout for a parcel: area, record, lineage and a footprint sketch")
        self._more("history", "Parcel History", lambda: self._window("history"),
                   "A parcel's splits and merges on the map, step by step through time")
        self._more("legal_writer", "Write Legal Description", lambda: self._window("legal_writer"),
                   "Metes-and-bounds description of the polygon selected in ANY layer")
        self._more("compare", "Compare with Existing Parcels", lambda: self._window("compare"),
                   "Area difference, offsets and slivers between fabric parcels and an existing parcel layer")
        self._more("adjust", "Least-Squares Adjustment", lambda: self._window("adjust"),
                   "Consistency check of record dimensions, or a weighted adjustment to control")
        self._more("subdivide", "Subdivide Block", lambda: self._window("subdivide"),
                   "Lay out lots along a street frontage and store the lot, width and depth")
        self._more("address", "Address Lots (NENA)", lambda: self._window("address"),
                   "House numbers for new lots from the NENA Addressing and RCL Tools plugin")
        self._more_menu.addSeparator()
        self._more("exchange", "Import / Export...", lambda: self._window("exchange"),
                   "Import a parcel layer, an ArcGIS Pro fabric, or LandXML; export a tax-roll shapefile or DXF")
        self._more("fabric", "Create Missing Lines and Points...", lambda: self._window("missing_lines"),
                   "Trace boundary lines and corner points for parcels that don't have them yet")
        self._more("settings", "Default Style", self.default_style,
                   "Restyle the fabric layers, and show points, lines, lots and blocks only when zoomed in")
        self._more("settings", "Fabric Settings...", self.fabric_settings,
                   "Parcel types, document folder and naming, parcel numbering, tolerances")

    def _action(self, icon_name, text, slot, tip):
        a = QAction(icon(icon_name), text, self.iface.mainWindow())
        a.setToolTip(tip)
        a.setStatusTip(tip)
        a.triggered.connect(slot)
        self.iface.addPluginToMenu(tr("&Parcel Fabric"), a)
        self.actions.append(a)
        return a

    def _add(self, icon_name, text, slot, tip, shortcut=None):
        a = self._action(icon_name, text, slot, tip)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setToolTip("%s (%s)" % (tip, shortcut))
        self.toolbar.addAction(a)
        return a

    def _more(self, icon_name, text, slot, tip):
        a = self._action(icon_name, text, slot, tip)
        self._more_menu.addAction(a)
        return a

    def post_changes(self):
        from .ui.records_dock import post_held
        if post_held(self.iface, self.manager) and self.records_dock is not None:
            self.records_dock._fill()
        self._show_record()

    def remove_drafts(self):
        from .ui.records_dock import remove_unposted_parcels
        if remove_unposted_parcels(self.iface, self.manager) and self.records_dock is not None:
            self.records_dock._fill()
        self._show_record()

    def _show_record(self, *_):
        from .ui.records_dock import next_step_text
        rec = self.manager.active_record() if self.manager is not None else None
        if rec is None:
            self._rec_lbl.setText(tr("No active record"))
        else:
            name = rec["Name"] or "Record"
            book, page = rec["Book"], rec["Page"]
            pid = rec["QPF_ParcelID"] if rec.fields().indexOf("QPF_ParcelID") >= 0 else ""
            if book or page:
                name += "   Book %s  Page %s" % (book or "-", page or "-")
            elif pid and str(pid) not in name:
                name += "   %s" % pid
            self._rec_lbl.setText(name)
        self._rec_lbl.adjustSize()
        self._next_lbl.setText(next_step_text(rec, short=True))
        self._next_lbl.adjustSize()

    def unload(self):
        try:
            self._unload_gui()
        finally:
            remove_translator(getattr(self, "_translator", None))
            self._translator = None

    def _unload_gui(self):
        if self.manager is not None:
            for sig in (self.manager.activeRecordChanged, self.manager.activeFabricChanged):
                try:
                    sig.disconnect(self._show_record)
                except (TypeError, RuntimeError):
                    pass
        for w in list(self._windows.values()):
            try:
                w.close()
            except RuntimeError:
                pass
        self._windows = {}
        for a in self.actions:
            self.iface.removePluginMenu(tr("&Parcel Fabric"), a)
            a.deleteLater()
        self.actions = []
        for dock in (self.records_dock, self.traverse_dock):
            if dock is not None:
                if hasattr(dock, "cleanup"):
                    dock.cleanup()
                self.iface.removeDockWidget(dock)
                dock.deleteLater()
        self.records_dock = self.traverse_dock = None
        if self.toolbar is not None:
            self.toolbar.deleteLater()
            self.toolbar = None
        if self.manager is not None:
            self.manager.deleteLater()
            self.manager = None

    # ------------------------------------------------------------------
    def _need_fabric(self):
        fab = self.manager.active
        if fab is None:
            QMessageBox.information(self.iface.mainWindow(), tr("Parcel Fabric"),
                                    tr("There's no parcel fabric in this project yet. "
                                    "Use New Fabric or Add Fabric to Map first."))
        return fab

    def new_fabric(self):
        from .core import schema as S
        from .core.fabric import Fabric
        from .ui.fabric_dialog import NewFabricDialog
        dlg = NewFabricDialog(self.iface.mainWindow())
        if not dlg.exec():
            return
        v = dlg.result_value
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            S.create_fabric(v["provider"], v["source"], v["schema"], v["prefix"], v["types"],
                            v["crs"], v["settings"])
            fab = Fabric.open(v["provider"], v["source"], v["schema"], v["prefix"])
            fab.add_to_project()
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self.iface.mainWindow(), tr("New Parcel Fabric"), str(e))
            return
        QApplication.restoreOverrideCursor()
        self.manager.refresh()
        self.manager.set_active(fab.id)
        self.iface.messageBar().pushSuccess(tr("Parcel Fabric"), tr("Created '%s' with parcel types %s.")
                                            % (fab.name, ", ".join(fab.parcel_types)))
        self.show_records()

    def open_fabric(self):
        from .core.fabric import Fabric
        from .ui.fabric_dialog import OpenFabricDialog
        dlg = OpenFabricDialog(self.iface.mainWindow())
        if not dlg.exec():
            return
        v = dlg.result_value
        try:
            fab = Fabric.open(v["provider"], v["source"], v["schema"], v["prefix"])
            if any(f.id == fab.id for f in self.manager.fabrics):
                QMessageBox.information(self.iface.mainWindow(), tr("Parcel Fabric"),
                                        tr("That fabric is already in this project."))
                return
            fab.add_to_project()
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), tr("Add Parcel Fabric"), str(e))
            return
        self.manager.refresh()
        self.manager.set_active(fab.id)
        self.show_records()

    def _show_dock(self, which):
        """Records and Traverse share one tab on the right. A second dock must not split it."""
        if which == "traverse" and self._need_fabric() is None:
            return
        slot = "records_dock" if which == "records" else "traverse_dock"
        dock = getattr(self, slot)
        if dock is None:
            if which == "records":
                from .ui.records_dock import RecordsDock
                dock = RecordsDock(self.iface, self.manager)
            else:
                from .ui.traverse_dock import TraverseDock
                dock = TraverseDock(self.iface, self.manager)
            setattr(self, slot, dock)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
            other = self.traverse_dock if which == "records" else self.records_dock
            if other is not None:
                self.iface.tabifyDockWidget(other, dock)
        dock.show()
        dock.raise_()

    def show_records(self):
        self._show_dock("records")

    def show_traverse(self):
        self._show_dock("traverse")

    def build_active(self):
        fab = self._need_fabric()
        if fab is None:
            return
        rec = self.manager.active_record_id
        if not rec:
            QMessageBox.information(self.iface.mainWindow(), tr("Build"),
                                    tr("Set an active record first (Records panel)."))
            return
        from .core.build import build_parcels
        from .ui.issues_dialog import IssuesDialog
        issues, parts = [], []
        try:
            for t in fab.parcel_types:
                rep = build_parcels(fab, t, rec)
                if rep.created or rep.rebuilt or rep.points_added:
                    parts.append("%s: %s" % (t, rep.summary()))
                issues += [i for i in rep.issues if i.severity != "info"]
        except Exception as e:
            QMessageBox.critical(self.iface.mainWindow(), tr("Build"), tr("Build failed: %s") % e)
            return
        self.iface.mapCanvas().refresh()
        msg = "; ".join(parts) or "Nothing new to build for the active record."
        if issues:
            IssuesDialog(self.iface, "Build Active Record", msg, issues, fab.records.crs()).show()
        else:
            self.iface.messageBar().pushSuccess(tr("Parcel Fabric"), msg)

    def _window(self, kind):
        if kind != "legal_writer" and self._need_fabric() is None:
            return
        old = self._windows.get(kind)
        try:
            if old is not None and old.isVisible():
                old.raise_()
                old.activateWindow()
                return
        except RuntimeError:          # deleted on close
            pass
        from .ui import edit_dialogs as ED
        from .ui.adjust_dialog import AdjustDialog
        from .ui.compare_dialog import CompareDialog
        from .ui.history_dialog import HistoryDialog
        from .ui.legal_writer_dialog import LegalWriterDialog
        from .ui.address_lots_dialog import AddressLotsDialog
        from .ui.exchange_dialog import ExchangeDialog
        from .ui.lineage_dialog import LineageDialog
        from .ui.missing_lines_dialog import MissingLinesDialog
        from .ui.parcel_report_dialog import ParcelReportDialog
        from .ui.stack_dialog import StackDialog
        cls = {"subdivide": ED.SubdivideWindow, "address": AddressLotsDialog, "exchange": ExchangeDialog,
               "split": ED.SplitWindow, "divide": ED.DivideWindow, "merge": ED.MergeWindow,
               "separate": ED.SeparateWindow, "stack": StackDialog,
               "copy_parallel": ED.CopyParallelWindow, "lineage": LineageDialog,
               "history": HistoryDialog, "legal_writer": LegalWriterDialog,
               "compare": CompareDialog, "adjust": AdjustDialog,
               "parcel_report": ParcelReportDialog, "missing_lines": MissingLinesDialog}[kind]
        w = cls(self.iface, self.manager)
        w.show()
        self._windows[kind] = w

    def assign_numbers(self):
        if self._need_fabric() is None:
            return
        from .ui.numbers_dialog import NumbersDialog
        dlg = NumbersDialog(self.iface, self.manager)
        dlg.show()
        self._numbers_dialog = dlg     # keep it alive while open

    def default_style(self):
        fab = self._need_fabric()
        if fab is None:
            return
        from .core import styles
        for lyr in fab.all_layers():
            if lyr is not None:
                styles.apply(lyr, fab.parcel_types)
        self.iface.mapCanvas().refresh()
        self.iface.messageBar().pushSuccess(
            tr("Parcel Fabric"),
            tr("Default style applied. Points from 1:4,000, lines from 1:12,000, "
            "lots from 1:24,000, blocks from 1:50,000, and closer."))

    def fabric_settings(self):
        fab = self._need_fabric()
        if fab is None:
            return
        from .ui.settings_dialog import SettingsDialog
        if SettingsDialog(fab, self.iface.mainWindow()).exec():
            self.manager.refresh()

    def check_fabric(self):
        fab = self._need_fabric()
        if fab is None or getattr(self, "_checking", False):
            return
        from .core.qa import run_checks
        from .ui.issues_dialog import IssuesDialog
        dlg = IssuesDialog(self.iface, "Check Fabric - %s" % fab.name,
                           "Checking the fabric…", [], fab.records.crs())
        self._checking = True
        dlg._running = True
        try:
            dlg.show()
            dlg.set_progress(0, "Starting Check Fabric…")
            from .core import drafts
            with drafts.editing_view(fab, fab.active_record_id()):
                issues = run_checks(fab, progress=dlg.set_progress)
        except Exception as e:
            dlg._running = False
            dlg.close()
            QMessageBox.critical(self.iface.mainWindow(), tr("Check Fabric"), str(e))
            return
        finally:
            dlg._running = False
            self._checking = False
        if not issues:
            dlg.show_issues([], "No problems found.")
            return
        errs = sum(1 for i in issues if i.severity == "error")
        warns = sum(1 for i in issues if i.severity == "warning")
        dlg.show_issues(issues, "%d problem(s), %d warning(s), %d note(s)."
                        % (errs, warns, len(issues) - errs - warns))
        dlg.raise_()
        dlg.activateWindow()
