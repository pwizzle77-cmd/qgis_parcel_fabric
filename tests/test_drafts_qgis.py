"""Unposted records: a plat can be saved before it joins the live fabric.

Run from the repository folder:
    set QT_QPA_PLATFORM=offscreen
    "C:\\Program Files\\QGIS 4.2.3\\bin\\python-qgis.bat" -m unittest tests.test_drafts_qgis -v
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from qgis.core import NULL, QgsApplication, QgsFeatureRequest, QgsGeometry, QgsPointXY, QgsProject  # noqa: E402

APP = QgsApplication.instance() or QgsApplication([], False)
APP.initQgis()

from parcel_fabric.core import cogo as C  # noqa: E402
from parcel_fabric.core import drafts  # noqa: E402
from parcel_fabric.core import lineage as L  # noqa: E402
from parcel_fabric.core import schema as S  # noqa: E402
from parcel_fabric.core import units as U  # noqa: E402
from parcel_fabric.core.build import build_parcels  # noqa: E402
from parcel_fabric.core.fabric import CURRENT, EditSession, Fabric  # noqa: E402

X0, Y0 = 2600000.0, 300000.0


def _courses():
    out = []
    for bearing, dist in (("N 0 E", 100), ("N 90 E", 200), ("S 0 E", 100), ("S 90 W", 200)):
        out.append(C.Course(C.LINE, U.parse_bearing(bearing), dist))
    return out


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "fabric.gpkg")
        S.create_fabric("ogr", self.path, "", "", ["Tax"], "EPSG:2238",
                        {"name": "Test Fabric", "plss_use_default": "0"})
        self.fab = Fabric.open("ogr", self.path)
        self.fab.add_to_project()
        self.rec = self.fab.create_record("PB 1 PG 1", "Plat")
        Fabric.set_active_record_id(self.rec)
        res = C.compute((X0, Y0), _courses())
        self.fab.add_traverse("Tax", res.legs, self.rec)
        build_parcels(self.fab, "Tax", self.rec)
        self.parent = next(self.fab.parcels.getFeatures())

    def tearDown(self):
        drafts._HOLD.clear()
        drafts._TOUCHED.clear()
        drafts._UNPOSTED.clear()
        QgsProject.instance().clear()

    def _cut(self):
        return QgsGeometry.fromPolylineXY([QgsPointXY(X0 + 80, Y0 - 20), QgsPointXY(X0 + 80, Y0 + 120)])

    def _provider(self, layer, fid):
        return next(layer.dataProvider().getFeatures(QgsFeatureRequest().setFilterFid(fid)))

    def test_open_adds_the_fields_and_the_unposted_layers(self):
        for name in ("QPF_Draft", "QPF_HeldBy", "QPF_HeldHash"):
            self.assertGreaterEqual(self.fab.parcels.fields().indexOf(name), 0, name)
            self.assertGreaterEqual(self.fab.lines.fields().indexOf(name), 0, name)
        self.assertGreaterEqual(self.fab.records.fields().indexOf("QPF_Posted"), 0)
        names = {lyr.name() for lyr in drafts.project_layers(self.fab)}
        self.assertIn("Unposted Parcels", names)
        self.assertIn("Unposted Lines", names)
        self.assertEqual(len(Fabric.from_project()), 1)
        self.assertIn("QPF_Draft", self.fab.parcels.subsetString())
        idx = self.fab.records.fields().indexOf("QPF_Posted")
        self.fab.records.dataProvider().deleteAttributes([idx])
        self.fab.records.updateFields()
        self.assertLess(self.fab.records.fields().indexOf("QPF_Posted"), 0)
        S.add_missing_fields(self.fab.records, S.ROLE_RECORDS)
        self.fab.records.updateFields()
        self.assertGreaterEqual(self.fab.records.fields().indexOf("QPF_Posted"), 0)

    def test_an_ordinary_record_still_retires_the_parent(self):
        from parcel_fabric.core import edits as E
        other = self.fab.create_record("OR 10 20", "Deed")
        E.cut_parcel(self.fab, self.parent, [self._cut()], other)
        parent = self._provider(self.fab.parcels, self.parent.id())
        self.assertEqual(parent["RetiredByRecord"], other)
        self.assertFalse(parent["QPF_HeldBy"])
        live = list(self.fab.parcels.getFeatures(QgsFeatureRequest().setFilterExpression(CURRENT)))
        self.assertEqual(len(live), 2)
        self.assertTrue(all(not f["QPF_Draft"] for f in live))

    def test_a_held_record_stays_off_the_live_map_until_post(self):
        from parcel_fabric.core import edits as E
        from parcel_fabric.core import history as H
        held = self.fab.create_record("Long plat", "Plat", posted=0)
        Fabric.set_active_record_id(held)
        E.cut_parcel(self.fab, self.parent, [self._cut()], held)
        parent = self._provider(self.fab.parcels, self.parent.id())
        self.assertFalse(parent["RetiredByRecord"])
        self.assertEqual(parent["QPF_HeldBy"], held)
        live = {f.id() for f in self.fab.parcels.getFeatures()}
        self.assertIn(self.parent.id(), live)
        drafts.remember(self.fab)
        drafts.refresh_unposted(self.fab)
        unposted_lyr = next(lyr for lyr in drafts.project_layers(self.fab) if lyr.name() == "Unposted Parcels")
        unposted = list(unposted_lyr.getFeatures())
        self.assertEqual(len(unposted), 2, [f["QPF_Draft"] for f in unposted])
        self.assertTrue(all(f.id() not in live for f in unposted))
        self.assertTrue(all(f["QPF_Draft"] == 1 and f["CreatedByRecord"] == held for f in unposted))
        down, _trunc = L.walk(self.fab, self.parent["GlobalID"], up=False)
        self.assertFalse(down)
        hist = H.history_layer(self.fab)
        shown = {f["GlobalID"] for f in hist.getFeatures()}
        self.assertTrue(all(f["GlobalID"] not in shown for f in unposted))
        n = drafts.post(self.fab, held)
        self.assertGreaterEqual(n, 2)
        parent = self._provider(self.fab.parcels, self.parent.id())
        self.assertEqual(parent["RetiredByRecord"], held)
        self.assertFalse(parent["QPF_HeldBy"])
        live = list(self.fab.parcels.getFeatures())
        self.assertEqual(len(live), 2)
        self.assertTrue(all(f["QPF_Draft"] in (None, 0) for f in live))
        rec = self.fab.record_by_id(held)
        self.assertEqual(int(rec["QPF_Posted"]), 1)
        down, _trunc = L.walk(self.fab, self.parent["GlobalID"], up=False)
        self.assertTrue(down)

    def test_held_record_rows_lists_the_drafts(self):
        from parcel_fabric.core import edits as E
        self.assertEqual(drafts.held_record_rows(self.fab), [])
        held = self.fab.create_record("Long plat", "Plat", book="5", page="9", posted=0)
        E.cut_parcel(self.fab, self.parent, [self._cut()], held)
        rows = drafts.held_record_rows(self.fab)
        self.assertEqual([row["gid"] for row in rows], [held])
        self.assertEqual(rows[0]["name"], "Long plat")
        self.assertEqual(rows[0]["book"], "5")
        self.assertEqual(rows[0]["page"], "9")
        self.assertEqual(rows[0]["drafts"], 2)
        self.assertIn("user", rows[0])

    def test_a_held_merge_then_split_shows_on_unposted(self):
        from parcel_fabric.core import edits as E
        E.cut_parcel(self.fab, self.parent, [self._cut()], self.rec)
        kids = [f for f in self.fab.parcels.getFeatures() if not f["RetiredByRecord"]]
        self.assertEqual(len(kids), 2)
        held = self.fab.create_record("Long plat", "Plat", posted=0)
        Fabric.set_active_record_id(held)
        E.merge_parcels(self.fab, kids, held)
        for p in kids:
            stored = self._provider(self.fab.parcels, p.id())
            self.assertFalse(stored["RetiredByRecord"])
            self.assertEqual(stored["QPF_HeldBy"], held)
        drafts.remember(self.fab)
        drafts.refresh_unposted(self.fab)
        unposted_lyr = next(lyr for lyr in drafts.project_layers(self.fab) if lyr.name() == "Unposted Parcels")
        self.assertIn("RetiredByRecord", unposted_lyr.subsetString())
        shown = list(unposted_lyr.getFeatures())
        self.assertEqual(len(shown), 1)
        merged = shown[0]
        self.assertEqual(merged["QPF_Draft"], 1)
        self.assertEqual(merged["CreatedByRecord"], held)
        E.cut_parcel(self.fab, merged, [self._cut()], held)
        drafts.refresh_unposted(self.fab)
        shown = list(unposted_lyr.getFeatures())
        self.assertEqual(len(shown), 2)
        self.assertTrue(all(f["QPF_Draft"] == 1 and not f["RetiredByRecord"] for f in shown))
        self.assertTrue(all(f["CreatedByRecord"] == held for f in shown))
        gone = self._provider(self.fab.parcels, merged.id())
        self.assertEqual(gone["RetiredByRecord"], held)
        self.assertEqual(gone["QPF_Draft"], 1)
        live = {f.id() for f in self.fab.parcels.getFeatures()}
        self.assertNotIn(merged.id(), live)
        self.assertTrue(all(f.id() not in live for f in shown))
        self.assertTrue(all(p.id() in live for p in kids))

    def test_a_second_record_cannot_take_the_hold(self):
        from parcel_fabric.core import edits as E
        held = self.fab.create_record("Long plat", "Plat", posted=0)
        E.cut_parcel(self.fab, self.parent, [self._cut()], held)
        other = self.fab.create_record("Other plat", "Plat", posted=0)
        with self.assertRaises(RuntimeError):
            with drafts.editing_view(self.fab, other):
                with EditSession([self.fab.parcels], "Second hold") as ed:
                    ed.change(self.fab.parcels, self.parent.id(), "RetiredByRecord", other)
        parent = self._provider(self.fab.parcels, self.parent.id())
        self.assertEqual(parent["QPF_HeldBy"], held)
        self.assertFalse(parent["RetiredByRecord"])

    def test_discard_deletes_the_draft_and_leaves_the_parent(self):
        from parcel_fabric.core import edits as E
        held = self.fab.create_record("Long plat", "Plat", posted=0)
        E.cut_parcel(self.fab, self.parent, [self._cut()], held)
        drafts.discard(self.fab, held)
        parent = self._provider(self.fab.parcels, self.parent.id())
        self.assertFalse(parent["RetiredByRecord"])
        self.assertFalse(parent["QPF_HeldBy"])
        self.assertFalse(drafts.has_draft(self.fab, held))
        live = list(self.fab.parcels.getFeatures())
        self.assertEqual([f.id() for f in live], [self.parent.id()])
        rec = self.fab.record_by_id(held)
        self.assertEqual(int(rec["QPF_Posted"]), 0)
        self.assertEqual(int(rec["ParcelCount"] or 0), 0)
        self.assertEqual(sum(1 for _ in self.fab.lineage.getFeatures()), 0)

    def _clear_posted(self):
        rec = self.fab.record_by_id(self.rec)
        with EditSession([self.fab.records], "Clear posted") as ed:
            ed.change(self.fab.records, rec.id(), "QPF_Posted", NULL)
        drafts.remember(self.fab)

    def test_a_null_record_is_unposted_only_while_it_is_edited(self):
        self._clear_posted()
        with drafts.editing_view(self.fab, self.rec):
            self.assertIn(str(self.rec), drafts._UNPOSTED)
        rec = self.fab.record_by_id(self.rec)
        self.assertTrue(drafts._blank(rec["QPF_Posted"]))
        self.assertNotIn(str(self.rec), drafts._UNPOSTED)
        self.assertNotIn(str(self.rec), drafts._HOLD)

    def test_a_null_record_split_stays_off_the_live_map(self):
        from parcel_fabric.core import edits as E
        self._clear_posted()
        E.cut_parcel(self.fab, self.parent, [self._cut()], self.rec)
        parent = self._provider(self.fab.parcels, self.parent.id())
        self.assertFalse(parent["RetiredByRecord"])
        self.assertEqual(parent["QPF_HeldBy"], self.rec)
        rec = self.fab.record_by_id(self.rec)
        self.assertEqual(int(rec["QPF_Posted"]), 0)
        self.assertEqual(drafts.draft_parcel_count(self.fab, self.rec), 2)
        live = {f.id() for f in self.fab.parcels.getFeatures()}
        self.assertIn(self.parent.id(), live)
        self.assertEqual(len(live), 1)

    def test_one_unposted_parcel_can_be_removed(self):
        from parcel_fabric.core import edits as E
        self._clear_posted()
        L.add(self.fab, self.rec, "Import", [self.parent], [self.parent])
        E.cut_parcel(self.fab, self.parent, [self._cut()], self.rec)
        rows = drafts.draft_parcel_rows(self.fab)
        self.assertEqual(len(rows), 2)
        drafts.delete_draft_parcels(self.fab, [rows[0]["gid"]])
        self.assertEqual(drafts.draft_parcel_count(self.fab, self.rec), 1)
        parent = self._provider(self.fab.parcels, self.parent.id())
        self.assertEqual(parent["QPF_HeldBy"], self.rec)
        left = drafts.draft_parcel_rows(self.fab)
        drafts.delete_draft_parcels(self.fab, [left[0]["gid"]])
        self.assertEqual(drafts.draft_parcel_count(self.fab, self.rec), 0)
        parent = self._provider(self.fab.parcels, self.parent.id())
        self.assertFalse(parent["QPF_HeldBy"])
        self.assertFalse(parent["RetiredByRecord"])
        rec = self.fab.record_by_id(self.rec)
        self.assertTrue(drafts._blank(rec["QPF_Posted"]))
        children = {f["ChildID"] for f in self.fab.lineage.getFeatures()}
        self.assertIn(self.parent["GlobalID"], children)
        self.assertEqual(len(children), 1)

    def test_find_record_matches_book_page_and_parcel_number(self):
        from parcel_fabric.ui.records_dock import parcel_search_text, search_hit
        self.assertTrue(search_hit("5/9", ["Plat", "5", "9", ""]))
        self.assertFalse(search_hit("5/9", ["Plat", "5", "8", ""]))
        self.assertTrue(search_hit("12 34", ["Deed", "12", "34"], ""))
        self.assertTrue(search_hit("02942", ["OR 1 2"], "12-4s-16-02942-000"))
        with EditSession([self.fab.parcels], "Number") as ed:
            ed.change(self.fab.parcels, self.parent.id(), "ParcelNumber", "12-4S-16-02942-000")
            ed.change(self.fab.parcels, self.parent.id(), "ParcelID", "02942-000")
        found = parcel_search_text(self.fab)
        self.assertIn("12-4s-16-02942-000", found[self.rec])
        self.assertIn("02942-000", found[self.rec])
        self.assertTrue(search_hit("02942-000", ["PB 1 PG 1"], found[self.rec]))

    def test_new_record_defaults_to_held_and_today(self):
        from qgis.PyQt.QtCore import QDate
        from parcel_fabric.ui.record_dialog import RecordDialog
        dlg = RecordDialog(self.fab)
        self.assertTrue(dlg.hold.isChecked())
        self.assertTrue(dlg.has_date.isChecked())
        self.assertEqual(dlg.date.date(), QDate.currentDate())
        self.assertEqual(dlg.values()["posted"], 0)
        posted = self.fab.record_values(self.fab.record_by_id(self.rec))
        edit = RecordDialog(self.fab, posted)
        self.assertFalse(edit.hold.isChecked())
        self.assertFalse(edit.has_date.isChecked())
        dateless = dict(posted)
        dateless["posted"] = None
        dateless["date"] = None
        again = RecordDialog(self.fab, dateless)
        self.assertTrue(again.hold.isChecked())
        self.assertFalse(again.has_date.isChecked())


if __name__ == "__main__":
    unittest.main()
