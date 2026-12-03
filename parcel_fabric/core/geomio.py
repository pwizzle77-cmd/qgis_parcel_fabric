# -*- coding: utf-8 -*-
"""QGIS geometry <-> plain segments used by the legal writer and reports."""

from qgis.core import (
    Qgis,
    QgsCircularString,
    QgsCompoundCurve,
    QgsCoordinateTransform,
    QgsCurvePolygon,
    QgsGeometry,
    QgsLineString,
    QgsMultiSurface,
    QgsPointXY,
    QgsProject,
    QgsProviderRegistry,
)


def _xy(p):
    return (p.x(), p.y())


def curve_segments(curve):
    """('line', a, b) / ('arc', s, m, e) segments of any QGIS curve."""
    out = []
    if isinstance(curve, QgsCompoundCurve):
        for i in range(curve.nCurves()):
            out += curve_segments(curve.curveAt(i))
    elif isinstance(curve, QgsCircularString):
        n = curve.numPoints()
        for i in range(0, n - 2, 2):
            out.append(("arc", _xy(curve.pointN(i)), _xy(curve.pointN(i + 1)), _xy(curve.pointN(i + 2))))
    elif isinstance(curve, QgsLineString):
        pts = [_xy(curve.pointN(i)) for i in range(curve.numPoints())]
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) > 1e-9 or abs(a[1] - b[1]) > 1e-9:
                out.append(("line", a, b))
    else:
        seg = curve.segmentize()
        return curve_segments(seg)
    return out


def curved_multi_is_safe(target):
    """Can ``target`` actually store a multi-part curved geometry (MultiSurface/MultiCurve)?

    Almost nothing can. SQL Server's native "geometry" column has no WKT label for
    either, even though it does accept a standalone CurvePolygon/CompoundCurve/
    CircularString - and it isn't only the native "mssql" provider: a SQL Server
    table reached through a generic ODBC connection shows up in QGIS as an "ogr"
    layer too, same as GeoPackage, with no reliable way to ask the provider itself
    whether its backend supports the type. So this is a short allow-list (GeoPackage,
    PostGIS) instead of a block-list: everything else is assumed unable to, which is
    the safe default and matches every provider actually confirmed to work.
    """
    if not hasattr(target, "providerType"):
        return False
    provider = target.providerType()
    if provider == "postgres":
        return True
    if provider == "ogr":
        try:
            uri = QgsProviderRegistry.instance().decodeUri("ogr", target.source())
            return not uri.get("databaseName") and uri.get("path", "").lower().endswith(".gpkg")
        except Exception:
            return False
    return False


def match_wkb_type(target, g, *, boundary_sources=()):
    """``g`` reshaped (curved/straight, single/multi) to fit ``target``'s own wkb type.

    ``target`` is a layer (or anything with ``.wkbType()``/``.providerType()``), or
    just a wkb type for callers that have no layer to offer.

    MultiPolygon cannot store a curve: convertToMultiType would turn a CurvePolygon
    into MultiSurface, which curved_multi_is_safe() above says almost nothing can
    actually store, even when the target's own reported wkb type claims to be one.
    ``None`` if a multi-part geometry can't be squeezed into a single-part field.
    For a polygon union, ``boundary_sources`` supplies the original curves.
    """
    from qgis.core import QgsWkbTypes
    want = target.wkbType() if hasattr(target, "wkbType") else target
    g = QgsGeometry(g)
    multi = QgsWkbTypes.isMultiType(want)
    curved = QgsWkbTypes.isCurvedType(want) and (not multi or curved_multi_is_safe(target))
    if curved and boundary_sources:
        g = _restore_boundary_arcs(g, boundary_sources)
    if not curved:
        g.convertToStraightSegment()
        if QgsWkbTypes.isCurvedType(g.wkbType()):
            # A straight CurvePolygon has no arc, so convertToStraightSegment leaves
            # the MultiSurface type. SQL Server rejects that label.
            dest = Qgis.WkbType.MultiPolygon if multi else Qgis.WkbType.Polygon
            coerced = g.coerceToType(dest)
            if coerced:
                g = coerced[0]
    if g.isMultipart() and not multi:
        parts = parts_of(g)
        if len(parts) != 1:
            return None
        g = parts[0]
    if curved and not g.constGet().hasCurvedSegments():
        g = QgsGeometry(g.constGet().toCurveType())
    if multi:
        g.convertToMultiType()
    return g


def parts_of(geom):
    """The polygons of a parcel, curves kept."""
    g = geom.constGet()
    if hasattr(g, "numGeometries"):
        return [QgsGeometry(g.geometryN(i).clone()) for i in range(g.numGeometries())]
    return [QgsGeometry(geom)]


def _rings(poly):
    return [poly.exteriorRing()] + [poly.interiorRing(i) for i in range(poly.numInteriorRings())]


def _points(curve):
    return [curve.pointN(i) for i in range(curve.numPoints())]


def _ring_with_arcs(ring, arcs):
    vertices = _points(ring)[:-1]
    path = [_xy(p) for p in vertices]
    doubled = path + path
    matches = {}
    for i, xy in enumerate(path):
        for samples, arc in arcs.get(xy, ()):
            if len(samples) <= len(path) + 1 and doubled[i:i + len(samples)] == samples:
                matches[i] = (len(samples) - 1, arc)
                break
    if not matches:
        return ring.clone()

    # Start at an arc endpoint so a ring starting midway through an arc can wrap.
    start = min(matches)
    curve = QgsCompoundCurve()
    straight = [vertices[start]]
    i = start
    while i < start + len(path):
        steps, arc = matches.get(i % len(path), (1, None))
        if arc is not None and i + steps <= start + len(path):
            if len(straight) > 1:
                curve.addCurve(QgsLineString(straight))
            curve.addCurve(arc.clone())
            i += steps
            straight = [vertices[i % len(path)]]
        else:
            i += 1
            straight.append(vertices[i % len(path)])
    if len(straight) > 1:
        curve.addCurve(QgsLineString(straight))
    return curve


def _restore_boundary_arcs(outline, originals):
    """Replace intact runs of segmentized union vertices with the original circular arcs."""
    arcs = {}
    for original in originals:
        for part in parts_of(original):
            for ring in _rings(part.constGet()):
                curves = ([ring.curveAt(i) for i in range(ring.nCurves())]
                          if isinstance(ring, QgsCompoundCurve) else [ring])
                for curve in curves:
                    if not isinstance(curve, QgsCircularString):
                        continue
                    for i in range(0, curve.numPoints() - 2, 2):
                        arc = QgsCircularString()
                        arc.setPoints([curve.pointN(j) for j in range(i, i + 3)])
                        samples = [_xy(p) for p in _points(arc.segmentize())]
                        if len(samples) > 2:
                            arcs.setdefault(samples[0], []).append((samples, arc))
                            arcs.setdefault(samples[-1], []).append((samples[::-1], arc.reversed()))
    if not arcs:
        return outline

    polygons = []
    for part in parts_of(outline):
        exterior, *holes = _rings(part.constGet())
        polygon = QgsCurvePolygon()
        polygon.setExteriorRing(_ring_with_arcs(exterior, arcs))
        polygon.setInteriorRings([_ring_with_arcs(hole, arcs) for hole in holes])
        polygons.append(polygon)
    if not outline.isMultipart():
        return QgsGeometry(polygons[0])
    multi = QgsMultiSurface()
    for polygon in polygons:
        multi.addGeometry(polygon)
    return QgsGeometry(multi)


def polygon_rings(geom):
    """[(exterior segments, [hole segments...]), ...] for every part."""
    g = geom.constGet()
    parts = []
    if hasattr(g, "numGeometries"):
        polys = [g.geometryN(i) for i in range(g.numGeometries())]
    else:
        polys = [g]
    for p in polys:
        ext = curve_segments(p.exteriorRing())
        holes = [curve_segments(p.interiorRing(i)) for i in range(p.numInteriorRings())]
        parts.append((ext, holes))
    return parts


def to_crs(geom, src_crs, dst_crs):
    g = QgsGeometry(geom)
    if src_crs != dst_crs:
        g.transform(QgsCoordinateTransform(src_crs, dst_crs, QgsProject.instance()))
    return g


def is_mercator(crs):
    """Mercator / Web Mercator stretches distances (about 15% in north Florida)."""
    return crs.projectionAcronym() in ("merc", "webmerc")


def unit_word(crs):
    """'feet' or 'meters' for a projected CRS, None for ones that can't measure land."""
    if crs.isGeographic() or is_mercator(crs):
        return None
    u = crs.mapUnits()
    feet = {Qgis.DistanceUnit.Feet, Qgis.DistanceUnit.FeetUSSurvey}
    for name in ("FeetBritish1865", "FeetBritish1936", "FeetBritishBenoit1895A", "FeetBritishBenoit1895B",
                 "FeetBritishSears1922Truncated", "FeetBritishSears1922", "FeetClarkes", "FeetGoldCoast",
                 "FeetIndian", "FeetIndian1937", "FeetIndian1962", "FeetIndian1975"):
        v = getattr(Qgis.DistanceUnit, name, None)
        if v is not None:
            feet.add(v)
    if u in feet:
        return "feet"
    if u == Qgis.DistanceUnit.Meters:
        return "meters"
    return None


def _segmentized_polygons(geom):
    seg = QgsGeometry(geom.constGet().segmentize())
    # asMultiPolygon throws on a single polygon in QGIS 4
    multi = []
    one = []
    try:
        multi = seg.asMultiPolygon()
    except TypeError:
        multi = []
    if multi:
        return multi
    try:
        one = seg.asPolygon()
    except TypeError:
        one = []
    return [one] if one else []


def _exterior_line(geom):
    """The outer rings as a line. Hole edges are not part of this line."""
    lines = []
    for poly in _segmentized_polygons(geom):
        if not poly or len(poly[0]) < 2:
            continue
        lines.append(QgsGeometry.fromPolylineXY(poly[0]))
    if not lines:
        return None
    return lines[0] if len(lines) == 1 else QgsGeometry.collectGeometry(lines)


def exterior_vertices(geom):
    pts = []
    for poly in _segmentized_polygons(geom):
        if not poly:
            continue
        pts.extend((p.x(), p.y()) for p in poly[0])
    return pts


def boundary_distance(geom, points):
    """Largest distance from points to the outer boundary, not the polygon fill."""
    line = _exterior_line(geom)
    if line is None or line.isEmpty():
        return float("inf")
    worst = 0.0
    for xy in points:
        d = line.distance(QgsGeometry.fromPointXY(QgsPointXY(xy[0], xy[1])))
        if d > worst:
            worst = d
    return worst


def fit_gap(geom, legs):
    """How far written courses sit from the outer boundary, in map units.

    Samples each course's ends, its midpoint, and a curve's mid-arc point.
    Also measures outer-ring corners against the written line, so a bend the
    writer joined into one course still shows up.
    """
    if not legs:
        return 0.0
    samples = []
    path = [legs[0].start]
    for leg in legs:
        samples.append(leg.start)
        samples.append(leg.end)
        if leg.mid:
            samples.append(leg.mid)
            path.append(leg.mid)
        else:
            samples.append(((leg.start[0] + leg.end[0]) / 2.0, (leg.start[1] + leg.end[1]) / 2.0))
        path.append(leg.end)
    worst = boundary_distance(geom, samples)
    if len(path) >= 2:
        line = QgsGeometry.fromPolylineXY([QgsPointXY(p[0], p[1]) for p in path])
        for xy in exterior_vertices(geom):
            d = line.distance(QgsGeometry.fromPointXY(QgsPointXY(xy[0], xy[1])))
            if d > worst:
                worst = d
    return worst
