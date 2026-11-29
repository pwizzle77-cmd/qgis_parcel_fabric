# -*- coding: utf-8 -*-
"""Check Fabric: data quality checks on current features."""

from qgis.core import QgsFeatureRequest

from .build import Issue, _ends, _single_curve
from .fabric import CURRENT, Fabric, type_expr
from .topo import dangles

CHECKS = [
    ("dangles", "Line ends that touch no other line (open loops)"),
    ("no_cogo", "Lines without COGO dimensions"),
    ("no_point", "Line ends without a fabric point"),
    ("misclose", "Parcels with a misclose worse than the fabric limit"),
    ("stated_area", "Parcels whose calculated area differs from the stated area by over 1%"),
    ("unbuilt_seeds", "Seeds that were never built into a parcel"),
    ("no_record", "Features that don't belong to any record"),
    ("no_type", "Parcels or parcel lines with no (or an unknown) parcel type"),
    ("numbers", "Parcels without a number, or with a number used twice"),
    ("record_dates", "Records with parcels but no recorded date (Parcel History can't place them)"),
    ("gaps", "Overlaps, and gaps wider than the snap tolerance but still a sliver"),
]


def geometry_fault(geom):
    """'empty' or 'invalid' for a parcel polygon. A true curve skips the GEOS
    test: an arc is not a GEOS polygon. None when the shape can be checked further."""
    if geom is None or geom.isNull() or geom.isEmpty():
        return "empty"
    raw = geom.constGet()
    if raw is not None and raw.hasCurvedSegments():
        return None
    if not geom.isGeosValid():
        return "invalid"
    return None


def repeated_vertex(curve):
    """A straight line that repeats a vertex inside one segment. A circular arc
    is left alone (a full circle starts and ends on the same point). The shared
    point where two segments of a compound curve meet is not a repeat."""
    if curve is None or curve.hasCurvedSegments():
        return False
    parts = [curve.curveAt(i) for i in range(curve.nCurves())] if hasattr(curve, "nCurves") else [curve]
    for part in parts:
        if not hasattr(part, "pointN"):
            continue
        prev = None
        for i in range(part.numPoints()):
            p = part.pointN(i)
            if prev is not None and abs(p.x() - prev[0]) <= 1e-9 and abs(p.y() - prev[1]) <= 1e-9:
                return True
            prev = (p.x(), p.y())
    return False


def tell(progress, pct, text=None):
    """Report a percent and the check that is running. A one-argument callback still works."""
    if progress is None:
        return
    try:
        progress(pct, text)
    except TypeError:
        progress(pct)


def run_checks(fabric: Fabric, ptypes=None, extent=None, checks=None, feedback=None, progress=None):
    checks = set(checks or [c[0] for c in CHECKS])
    ptypes = ptypes or fabric.parcel_types
    issues = []
    tol = fabric.tolerance
    line_layers = [(t, fabric.lines, type_expr(t)) for t in ptypes] + \
        [("Connections", fabric.connections, None)]
    phases = 1 + len(line_layers) + len(ptypes)
    if "gaps" in checks:
        phases += 1
    if "record_dates" in checks:
        phases += 1
    phase = {"n": 0}

    def begin(text):
        if feedback is not None:
            feedback(text)
        tell(progress, min(99.0, 100.0 * phase["n"] / max(phases, 1)), text)
        phase["n"] += 1

    def sub(text, frac=0.0):
        base = max(phase["n"] - 1, 0)
        tell(progress, min(99.0, 100.0 * (base + frac) / max(phases, 1)), text)

    def req(extra=None):
        r = QgsFeatureRequest().setFilterExpression(CURRENT + (" AND " + extra if extra else ""))
        if extent is not None:
            r.setFilterRect(extent)
        return r

    # every current fabric point, bucketed on a grid, so "has a point?" is fast
    cell = max(tol, 1e-9)
    point_keys = set()
    begin("Checking parcel types" if "no_type" in checks else "Reading the fabric")
    if "no_point" in checks:
        for p in fabric.points.getFeatures(req()):
            g = p.geometry()
            if g.isNull():
                continue
            q = g.asPoint()
            point_keys.add((round(q.x() / cell), round(q.y() / cell)))

    def has_point(x, y):
        kx, ky = round(x / cell), round(y / cell)
        return any((kx + dx, ky + dy) in point_keys for dx in (-1, 0, 1) for dy in (-1, 0, 1))

    if "no_type" in checks:
        known = set(fabric.parcel_types)
        for lyr in (fabric.lines, fabric.parcels):
            for f in lyr.getFeatures(req()):
                if f["ParcelType"] not in known:
                    g = f.geometry()
                    p = g.pointOnSurface().asPoint() if not g.isNull() else None
                    issues.append(Issue("error", "%s feature has parcel type %r - Build skips it"
                                        % (lyr.name(), f["ParcelType"] or None),
                                        p.x() if p else None, p.y() if p else None, lyr.id(), f.id()))

    for t, lyr, texpr in line_layers:
        begin("Checking %s lines" % t)
        ends = []
        total = lyr.featureCount()
        for n, f in enumerate(lyr.getFeatures(req(texpr))):
            if total and total > 0 and n and n % 200 == 0:
                sub("Checking %s lines: %d of %d" % (t, n, total), min(0.99, n / float(total)))
            curve = _single_curve(f.geometry())
            if curve is None or curve.isEmpty():
                issues.append(Issue("error", "Empty or multi-part line", layer_id=lyr.id(), fid=f.id()))
                continue
            s, e = _ends(curve)
            ends += [(f.id(), s), (f.id(), e)]
            if repeated_vertex(curve):
                issues.append(Issue("error", "%s line repeats a vertex" % t,
                                    s[0], s[1], lyr.id(), f.id()))
            if "no_cogo" in checks and Fabric.course_from_feature(f) is None:
                issues.append(Issue("warning", "%s line has no COGO dimensions" % t,
                                    s[0], s[1], lyr.id(), f.id()))
            if "no_record" in checks and not f["CreatedByRecord"]:
                issues.append(Issue("info", "%s line has no record" % t, s[0], s[1], lyr.id(), f.id()))
        if "dangles" in checks and t != "Connections":
            sub("Checking open loops on %s" % t)
            for fid, (x, y) in dangles(ends, tol):
                issues.append(Issue("error", "Dangling %s line end (loop not closed)" % t,
                                    x, y, lyr.id(), fid))
        if "no_point" in checks:
            sub("Checking %s line ends for points" % t)
            done = set()
            for fid, (x, y) in ends:
                key = (round(x / cell), round(y / cell))
                if key in done:
                    continue
                done.add(key)
                if not has_point(x, y):
                    issues.append(Issue("warning", "Line end has no fabric point", x, y, lyr.id(), fid))

    numbered = set(fabric.number_types)
    seen_numbers = {}
    lyr = fabric.parcels
    gap_items = []
    stack_i = lyr.fields().indexOf("QPF_Stack")
    for t in ptypes:
        begin("Checking %s parcels" % t)
        total = lyr.featureCount()
        for n, f in enumerate(lyr.getFeatures(req(type_expr(t)))):
            if total and total > 0 and n and n % 200 == 0:
                sub("Checking %s parcels: %d of %d" % (t, n, total), min(0.99, n / float(total)))
            g = f.geometry()
            name = f["ParcelNumber"] or f["Name"] or "#%d" % f.id()
            fault = geometry_fault(g)
            if fault:
                p = None
                if fault == "invalid":
                    try:
                        surface = g.pointOnSurface()
                        if not surface.isEmpty():
                            p = surface.asPoint()
                    except Exception:
                        p = None
                issues.append(Issue(
                    "error",
                    "%s %s has no geometry" % (t, name) if fault == "empty"
                    else "%s %s crosses itself" % (t, name),
                    p.x() if p else None, p.y() if p else None, lyr.id(), f.id()))
                continue
            p = g.pointOnSurface().asPoint()
            if f["IsSeed"] == 1:
                if "unbuilt_seeds" in checks:
                    issues.append(Issue("info", "Seed %s has not been built" % name,
                                        p.x(), p.y(), lyr.id(), f.id()))
                continue
            if "gaps" in checks:
                stack = f[stack_i] if stack_i >= 0 else ""
                gap_items.append(("%s %s" % (t, name), t, stack or "", g))
            ratio = _num(f["MiscloseRatio"])
            dist = _num(f["MiscloseDistance"])
            if "misclose" in checks and dist and ratio and ratio < fabric.warn_ratio:
                issues.append(Issue("warning", "%s %s misclose 1:%d (%.3f)" % (t, name, ratio, dist),
                                    p.x(), p.y(), lyr.id(), f.id()))
            stated = _num(f["StatedArea"])
            calc = _num(f["CalculatedArea"])
            if "stated_area" in checks and stated and calc:
                unit = _num(f["StatedAreaUnit"]) or 1
                stated_sqft = stated * (43560.0 if unit == 2 else 1.0)
                diff = abs(calc - stated_sqft) / stated_sqft
                if diff > 0.01:
                    issues.append(Issue("warning", "%s %s calculated area is %.1f%% off the stated area"
                                        % (t, name, diff * 100), p.x(), p.y(), lyr.id(), f.id()))
            if "no_record" in checks and not f["CreatedByRecord"]:
                issues.append(Issue("info", "%s %s has no record" % (t, name),
                                    p.x(), p.y(), lyr.id(), f.id()))
            if "numbers" in checks and t in numbered:
                num = f["ParcelNumber"]
                if not num:
                    issues.append(Issue("warning", "%s %s has no parcel number" % (t, name),
                                        p.x(), p.y(), lyr.id(), f.id()))
                elif num in seen_numbers:
                    issues.append(Issue("error", "Parcel number %s is used twice" % num,
                                        p.x(), p.y(), lyr.id(), f.id()))
                else:
                    seen_numbers[num] = f.id()
    if gap_items:
        begin("Checking overlaps and gaps")

        def gap_pulse(frac):
            sub("Checking overlaps and gaps", frac)

        for sev, msg, x, y in neighbor_issues(gap_items, tol, gap_pulse):
            issues.append(Issue(sev, msg, x, y, lyr.id(), None))
    if "record_dates" in checks:
        begin("Checking record dates")
        from .history import undated_records
        for gid in undated_records(fabric):
            rec = fabric.record_by_id(gid)
            name = (rec["Name"] if rec is not None else None) or gid
            issues.append(Issue("warning", "Record %s has no recorded date - Parcel History can't "
                                "place its parcels in time" % name,
                                layer_id=fabric.records.id(), fid=rec.id() if rec is not None else None))
    tell(progress, 100, "Finished")
    return issues


def neighbor_issues(items, tol, progress=None):
    """Overlaps and sliver gaps between current parcels of the same type.

    ``items`` are (name, parcel type, stack flag, QgsGeometry). A stacked unit
    (condo or common area) that sits on its parent is not an overlap. Two
    stacked units on the same land are not compared.

    shortcut: a gap wider than max(tol*50, 1 map unit) is left alone (a road,
    not a sliver). An intersection whose own average width (area / half its
    perimeter - the width of the thin sliver it is, if it is one) is within
    the snap tolerance is not an overlap either: that is two boundaries
    digitized a hair apart along a real shared edge, the same "close enough"
    Align Edge and the rest of the fabric already treat as coincident, not
    two parcels actually covering the same ground.
    """
    from qgis.core import QgsFeature, QgsSpatialIndex

    tol = float(tol)
    near = max(tol * 50.0, 1.0)
    area_min = max(tol * tol, 1e-4)
    index = QgsSpatialIndex()
    geoms = []
    for name, ptype, stack, geom in items:
        if geom is None or geom.isNull() or geom.isEmpty():
            continue
        feat = QgsFeature()
        feat.setId(len(geoms))
        feat.setGeometry(geom)
        index.addFeature(feat)
        geoms.append((name, ptype, str(stack or "").strip(), geom))
    out = []
    total = max(len(geoms), 1)
    for i, (name, ptype, stack, geom) in enumerate(geoms):
        if progress is not None and i % 25 == 0:
            progress(i / total)
        box = geom.boundingBox()
        box.grow(near)
        for j in index.intersects(box):
            if j <= i:
                continue
            oname, otype, ostack, ogeom = geoms[j]
            if otype != ptype:
                continue
            if stack and ostack:
                continue
            try:
                inter = geom.intersection(ogeom)
                ia = 0.0 if inter.isEmpty() else inter.area()
            except Exception:
                ia = None
            if ia is None:
                continue
            smaller = min(geom.area(), ogeom.area())
            if (stack or ostack) and smaller > 0 and ia >= 0.99 * smaller:
                continue
            if ia > area_min:
                perim = inter.length()
                avg_width = (ia / (perim / 2.0)) if perim > 0 else None
                if avg_width is None or avg_width > tol:
                    p = geom.pointOnSurface().asPoint()
                    out.append(("error", "%s overlaps %s" % (name, oname), p.x(), p.y()))
                continue
            if stack or ostack:
                continue
            dist = geom.distance(ogeom)
            if tol < dist <= near:
                p = geom.pointOnSurface().asPoint()
                out.append(("warning", "%s and %s have a %.2f gap (wider than the snap tolerance)"
                            % (name, oname, dist), p.x(), p.y()))
    return out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
