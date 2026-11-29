# -*- coding: utf-8 -*-
"""Unposted records: a plat can be saved for days before it joins the live fabric.

A held record (QPF_Posted = 0) still saves parcels, lines and points. Those rows
are marked QPF_Draft and stay off the live layers. The features they will retire
keep QPF_HeldBy instead of RetiredByRecord, so the county map does not grow a hole.
Post writes the retirements. Discard deletes the draft rows.

An older record with no posted flag is treated the same while it is edited.
Import, and a record explicitly posted (QPF_Posted = 1), still write the live map.
"""

import hashlib
from contextlib import contextmanager

from qgis.core import NULL, Qgis, QgsFeatureRequest, QgsProject

from . import schema as S

DRAFT = "QPF_Draft"
HELD = "QPF_HeldBy"
HELD_HASH = "QPF_HeldHash"
POSTED = "QPF_Posted"
_UNPOSTED = set()
_HOLD = []          # records whose retirements are held, innermost last
_TOUCHED = set()    # records this edit actually drafted or held
ROLE = "unposted"


def _quote(value):
    return "'%s'" % str(value).replace("'", "''")


def _blank(value):
    if value is None or value == NULL or value == "":
        return True
    return hasattr(value, "isNull") and value.isNull()


def is_held_value(value):
    """True only when the record was explicitly held. Null is not labeled held."""
    if _blank(value):
        return False
    try:
        return int(value) == 0
    except (TypeError, ValueError):
        return str(value) == "0"


def edits_are_unposted(value):
    """True unless the record was posted on purpose. Null keeps new edits off the live map."""
    if _blank(value):
        return True
    try:
        return int(float(value)) != 1
    except (TypeError, ValueError):
        return str(value) not in ("1", "1.0")


def is_unposted_gid(gid):
    return bool(gid) and str(gid) in _UNPOSTED


def holding(gid):
    return bool(gid) and str(gid) in _HOLD


def held_by(feature, record):
    """True when this record already held the feature. The edit buffer still returns it."""
    if not record or feature.fields().indexOf(HELD) < 0:
        return False
    value = feature[HELD]
    return not _blank(value) and str(value) == str(record)


def remember(fabric):
    """Reload the set of held record ids. Call after creating, posting or opening."""
    global _UNPOSTED
    lyr = fabric.records
    if lyr.fields().indexOf(POSTED) < 0:
        _UNPOSTED = set()
        return
    req = QgsFeatureRequest().setFilterExpression('"%s" = 0' % POSTED)
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    _UNPOSTED = {str(f["GlobalID"]) for f in lyr.getFeatures(req) if f["GlobalID"]}


def _text(feat, name):
    if feat.fields().indexOf(name) < 0:
        return ""
    value = feat[name]
    return "" if _blank(value) else str(value)


def draft_parcel_count(fabric, record_gid):
    """Parcels this record will put on the live map. A draft it already replaced does not count."""
    from .parcel_numbers import unfiltered
    lyr = fabric.parcels
    if lyr is None or lyr.fields().indexOf(DRAFT) < 0:
        return 0
    # The live layer's subset hides drafts, and its provider can hide them too.
    src = unfiltered(lyr, refresh=True)
    expr = '"%s" = 1 AND "CreatedByRecord" = %s' % (DRAFT, _quote(record_gid))
    if src.fields().indexOf("RetiredByRecord") >= 0:
        expr += ' AND "RetiredByRecord" IS NULL'
    req = QgsFeatureRequest().setFilterExpression(expr)
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    return sum(1 for _ in src.getFeatures(req))


def _draft_global_ids(fabric, record_gid, current_only=False):
    """GlobalIDs of this record's draft parcels. Retired drafts are included unless asked."""
    from .parcel_numbers import unfiltered
    lyr = fabric.parcels
    if lyr is None or lyr.fields().indexOf(DRAFT) < 0:
        return []
    src = unfiltered(lyr, refresh=True)
    expr = '"%s" = 1 AND "CreatedByRecord" = %s' % (DRAFT, _quote(record_gid))
    if current_only and src.fields().indexOf("RetiredByRecord") >= 0:
        expr += ' AND "RetiredByRecord" IS NULL'
    req = QgsFeatureRequest().setFilterExpression(expr)
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    return [_text(feat, "GlobalID") for feat in src.getFeatures(req) if _text(feat, "GlobalID")]


def draft_parcel_rows(fabric):
    """Current draft parcels: number, record name and who entered the parcel."""
    from .parcel_numbers import unfiltered
    lyr = fabric.parcels
    if lyr is None or lyr.fields().indexOf(DRAFT) < 0:
        return []
    src = unfiltered(lyr, refresh=True)
    expr = '"%s" = 1' % DRAFT
    if src.fields().indexOf("RetiredByRecord") >= 0:
        expr += ' AND "RetiredByRecord" IS NULL'
    rows = []
    for feat in src.getFeatures(QgsFeatureRequest().setFilterExpression(expr)):
        gid = _text(feat, "GlobalID")
        if not gid:
            continue
        rec_id = _text(feat, "CreatedByRecord")
        rec = fabric.record_by_id(rec_id) if rec_id else None
        user = _text(feat, "CreatedByUser")
        if not user and rec is not None:
            user = _text(rec, "CreatedByUser")
        rows.append({
            "gid": gid,
            "number": _text(feat, "ParcelNumber") or _text(feat, "Name") or gid,
            "record": (_text(rec, "Name") if rec is not None else "") or rec_id,
            "record_gid": rec_id,
            "user": user,
        })
    rows.sort(key=lambda row: (row["record"].lower(), row["number"].lower(), row["gid"]))
    return rows


def held_record_rows(fabric):
    """Held records by name. ``drafts`` is how many parcels post will make current."""
    remember(fabric)
    lyr = fabric.records
    if lyr.fields().indexOf(POSTED) < 0:
        return []
    req = QgsFeatureRequest().setFilterExpression('"%s" = 0' % POSTED)
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    rows = []
    for feat in lyr.getFeatures(req):
        gid = _text(feat, "GlobalID")
        if not gid:
            continue
        rows.append({
            "gid": gid, "name": _text(feat, "Name"), "book": _text(feat, "Book"),
            "page": _text(feat, "Page"), "user": _text(feat, "CreatedByUser"),
            "drafts": draft_parcel_count(fabric, gid),
        })
    seen = {row["gid"] for row in rows}
    for draft in draft_parcel_rows(fabric):
        gid = draft["record_gid"]
        if not gid or gid in seen:
            continue
        feat = fabric.record_by_id(gid)
        if feat is not None:
            rows.append({
                "gid": gid, "name": _text(feat, "Name"), "book": _text(feat, "Book"),
                "page": _text(feat, "Page"), "user": _text(feat, "CreatedByUser"),
                "drafts": draft_parcel_count(fabric, gid),
            })
            seen.add(gid)
    rows.sort(key=lambda row: (row["name"].lower(), row["gid"]))
    return rows


def ensure_fields(fabric):
    """Add the draft columns to a fabric saved by an older plugin."""
    S.add_missing_fields(fabric.records, S.ROLE_RECORDS)
    for role in (S.ROLE_PARCELS, S.ROLE_LINES, S.ROLE_POINTS, S.ROLE_CONNECTIONS):
        lyr = fabric.layers.get(role)
        if lyr is not None:
            S.add_missing_fields(lyr, role)


def posted_expr(layer):
    """Not an unposted draft. Empty when the column does not exist yet."""
    if layer is None or layer.fields().indexOf(DRAFT) < 0:
        return ""
    return '("%s" IS NULL OR "%s" = 0)' % (DRAFT, DRAFT)


def live_expr(layer):
    """Current features that are not an unposted draft. Safe before the column exists."""
    from .fabric import CURRENT
    extra = posted_expr(layer)
    if not extra:
        return CURRENT
    return "%s AND %s" % (CURRENT, extra)


def working_expr(layer, record_gid):
    """Live features this record has not held, plus this record's drafts."""
    live = live_expr(layer)
    if layer.fields().indexOf(HELD) < 0:
        return live
    gid = _quote(record_gid)
    return '((%s) AND ("%s" IS NULL OR "%s" <> %s)) OR ("%s" = 1 AND "CreatedByRecord" = %s)' % (
        live, HELD, HELD, gid, DRAFT, gid)


def geom_hash(geom):
    if geom is None or geom.isNull() or geom.isEmpty():
        return ""
    raw = geom.asWkb()
    if raw is None:
        return ""
    if not isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def _edit_layers(fabric):
    return [fabric.layers.get(r) for r in (
        S.ROLE_PARCELS, S.ROLE_LINES, S.ROLE_POINTS, S.ROLE_CONNECTIONS) if fabric.layers.get(r)]


def _explicitly_posted(fabric, gid):
    """True when this record's edits belong on the live map. A missing record stays live."""
    lyr = fabric.records
    if lyr is None or lyr.fields().indexOf(POSTED) < 0 or not gid:
        return True
    rec = fabric.record_by_id(gid)
    if rec is None:
        return True
    return not edits_are_unposted(rec[POSTED])


@contextmanager
def editing_view(fabric, record_gid):
    """While a record is edited, tools see its drafts and not the features it will retire.

    A record is unposted unless it was posted on purpose (QPF_Posted = 1). Null is
    unposted for this edit only; the flag is saved after a draft or a hold is committed.
    The live subset is put back when the edit commits. A preview that stays open
    (Traverse) keeps the working subset until ``release_view``.
    """
    gid = str(record_gid) if record_gid else ""
    if not gid or gid not in _UNPOSTED:
        remember(fabric)
    if gid and gid not in _UNPOSTED and not _explicitly_posted(fabric, gid):
        _UNPOSTED.add(gid)
    if not gid or gid not in _UNPOSTED:
        yield
        return
    outer = gid not in _HOLD
    saved = []
    if outer:
        _HOLD.append(gid)
        for lyr in _edit_layers(fabric):
            if lyr.isEditable():
                continue
            saved.append((lyr, lyr.subsetString()))
            lyr.setSubsetString(working_expr(lyr, gid))
    ok = False
    try:
        yield
        ok = True
    finally:
        if outer and gid in _HOLD:
            _HOLD.remove(gid)
        pending = []
        for lyr, old in saved:
            if lyr.isEditable():
                pending.append((lyr, old))
            else:
                lyr.setSubsetString(old)
        if pending:
            fabric._pending_subset = pending
        elif outer:
            if not ok:
                _TOUCHED.discard(gid)
            release_view(fabric)


def release_view(fabric):
    """Restore the live filter after a preview that stayed in edit mode."""
    pending = getattr(fabric, "_pending_subset", None)
    if pending:
        if any(lyr.isEditable() for lyr, _old in pending):
            return
        for lyr, old in pending:
            lyr.setSubsetString(old)
        fabric._pending_subset = None
    for gid in list(_TOUCHED):
        _finish_hold(fabric, gid)
    if not _HOLD and not _TOUCHED:
        remember(fabric)
    reload_unposted(fabric)
    refresh_unposted(fabric)


def _layers_open(fabric):
    for lyr in _edit_layers(fabric) + [fabric.records]:
        if lyr is not None and lyr.isEditable():
            return True
    return False


def _mark_unposted(fabric, gid):
    """Save QPF_Posted = 0 after a committed draft or hold. Null stays null until then."""
    rec = fabric.record_by_id(gid)
    if rec is None or rec.fields().indexOf(POSTED) < 0:
        return
    if is_held_value(rec[POSTED]):
        remember(fabric)
        refresh_unposted(fabric)
        return
    if not edits_are_unposted(rec[POSTED]):
        _UNPOSTED.discard(gid)
        return
    if fabric.records is not None and fabric.records.isEditable():
        return
    from .fabric import EditSession
    with EditSession([fabric.records], "Hold record") as ed:
        ed.change(fabric.records, rec.id(), POSTED, 0)
    remember(fabric)
    refresh_unposted(fabric)


def _finish_hold(fabric, gid):
    """Persist the hold once the edit is saved and something was actually drafted."""
    if not gid or gid not in _TOUCHED:
        return
    if _layers_open(fabric):
        return
    _TOUCHED.discard(gid)
    if not has_draft(fabric, gid) and not has_hold(fabric, gid):
        return
    _mark_unposted(fabric, gid)


def normalize_subset(layer):
    """A working filter left behind by a crash is not the live map."""
    cur = layer.subsetString() or ""
    if not cur or layer.isEditable():
        return
    if HELD in cur or ('"%s" = 1' % DRAFT in cur and "CreatedByRecord" in cur):
        layer.setSubsetString(live_expr(layer))


def stamp_new(feature):
    """Mark a feature added under a held record, and never copy a hold onto it."""
    fields = feature.fields()
    rec_i = fields.indexOf("CreatedByRecord")
    draft_i = fields.indexOf(DRAFT)
    if rec_i < 0 or draft_i < 0:
        return
    rec = feature.attribute(rec_i)
    if not is_unposted_gid(rec) and not holding(rec):
        return
    _TOUCHED.add(str(rec))
    feature.setAttribute(draft_i, 1)
    for name in (HELD, HELD_HASH):
        i = fields.indexOf(name)
        if i >= 0:
            feature.setAttribute(i, None)


def _is_draft(feat):
    if feat.fields().indexOf(DRAFT) < 0:
        return False
    value = feat[DRAFT]
    return not _blank(value) and str(value) in ("1", "1.0")


def unposted_expr(layer, record_gid=None):
    """Draft rows still in play. A draft that this record already replaced stays hidden."""
    expr = '"%s" = 1' % DRAFT
    if layer is not None and layer.fields().indexOf("RetiredByRecord") >= 0:
        expr += ' AND "RetiredByRecord" IS NULL'
    if record_gid:
        expr += ' AND "CreatedByRecord" = %s' % _quote(record_gid)
    return expr


def hold_instead(layer, fid, record):
    """True when ``record`` is held and the retirement was stored on QPF_HeldBy."""
    if not holding(record):
        return False
    _TOUCHED.add(str(record))
    if layer.fields().indexOf(HELD) < 0:
        raise RuntimeError("This fabric has no hold field yet. Reopen it so the new fields can be added.")
    feat = layer.getFeature(fid)
    if not feat.isValid():
        raise RuntimeError("Could not hold a feature on %s." % layer.name())
    already = feat[HELD] if feat.fields().indexOf(HELD) >= 0 else None
    if not _blank(already) and str(already) != str(record):
        raise RuntimeError("A feature on %s is already held by another unposted record." % layer.name())
    # A draft is already off the live map. Retire it so the parcel that replaces
    # it is the only one on Unposted. QPF_Draft stays 1, so Parcel History waits for post.
    if _is_draft(feat):
        return False
    i = layer.fields().indexOf(HELD)
    if not layer.changeAttributeValue(fid, i, str(record)):
        raise RuntimeError("Could not hold a feature on %s" % layer.name())
    j = layer.fields().indexOf(HELD_HASH)
    if j >= 0 and _blank(already):
        layer.changeAttributeValue(fid, j, geom_hash(feat.geometry()))
    return True


def _rows(layer, expr):
    req = QgsFeatureRequest().setFilterExpression(expr)
    return list(layer.dataProvider().getFeatures(req))


def conflicts(fabric, record_gid):
    """Parents that were retired or reshaped since this record held them."""
    gid = _quote(record_gid)
    problems = []
    for lyr in _edit_layers(fabric):
        if lyr.fields().indexOf(HELD) < 0:
            continue
        for feat in _rows(lyr, '"%s" = %s' % (HELD, gid)):
            name = feat["ParcelNumber"] if feat.fields().indexOf("ParcelNumber") >= 0 else ""
            name = name or feat["GlobalID"] or "#%s" % feat.id()
            if not _blank(feat["RetiredByRecord"]):
                problems.append("%s was retired while this record was open" % name)
                continue
            stored = feat[HELD_HASH] if feat.fields().indexOf(HELD_HASH) >= 0 else ""
            if stored and stored != geom_hash(feat.geometry()):
                problems.append("%s changed shape while this record was open" % name)
    return problems


def post(fabric, record_gid):
    """Make a held record's drafts current and retire what it held. One save."""
    from .build import _dates, update_record_footprint
    from .fabric import EditSession

    rec = fabric.record_by_id(record_gid)
    if rec is None:
        raise RuntimeError("Record not found")
    posted = rec[POSTED] if rec.fields().indexOf(POSTED) >= 0 else 1
    if not edits_are_unposted(posted):
        return 0
    # A null record with nothing drafted must not become posted just by clicking Post.
    if not is_held_value(posted) and not has_draft(fabric, record_gid) and not has_hold(fabric, record_gid):
        return 0
    found = conflicts(fabric, record_gid)
    if found:
        raise RuntimeError("Nothing was posted.\n" + "\n".join(found))
    gid = str(record_gid)
    layers = _edit_layers(fabric) + [fabric.records]
    saved = []
    for lyr in layers:
        if lyr.isEditable():
            raise RuntimeError("Save or discard the edits on %s before posting." % lyr.name())
        saved.append((lyr, lyr.subsetString()))
        lyr.setSubsetString("")
    drafted = 0
    try:
        with EditSession(layers, "Post record") as ed:
            for lyr in _edit_layers(fabric):
                if lyr.fields().indexOf(HELD) >= 0:
                    for feat in lyr.getFeatures(QgsFeatureRequest().setFilterExpression(
                            '"%s" = %s' % (HELD, _quote(gid)))):
                        ed.change(lyr, feat.id(), "RetiredByRecord", gid)
                        ed.change(lyr, feat.id(), HELD, None)
                        if lyr.fields().indexOf(HELD_HASH) >= 0:
                            ed.change(lyr, feat.id(), HELD_HASH, None)
                if lyr.fields().indexOf(DRAFT) < 0:
                    continue
                for feat in lyr.getFeatures(QgsFeatureRequest().setFilterExpression(
                        '"%s" = 1 AND "CreatedByRecord" = %s' % (DRAFT, _quote(gid)))):
                    ed.change(lyr, feat.id(), DRAFT, 0)
                    drafted += 1
            ed.change(fabric.records, rec.id(), POSTED, 1)
    finally:
        for lyr, old in saved:
            if not lyr.isEditable():
                lyr.setSubsetString(old)
    remember(fabric)
    for lyr in _edit_layers(fabric):
        lyr.reload()
    try:
        with EditSession([fabric.records], "Post record footprint") as ed:
            update_record_footprint(fabric, gid, ed)
    except Exception as exc:
        from qgis.core import QgsMessageLog
        QgsMessageLog.logMessage("Record outline was not refreshed: %s" % exc, "Parcel Fabric",
                                 Qgis.MessageLevel.Warning)
    _dates(fabric, [gid])
    reload_unposted(fabric)
    return drafted


def _require_saved(fabric):
    for lyr in _edit_layers(fabric) + [fabric.records, fabric.lineage]:
        if lyr is not None and lyr.isEditable():
            raise RuntimeError("Save or discard the edits on %s first." % lyr.name())


def _reload_edited(fabric):
    for lyr in _edit_layers(fabric) + [fabric.records, fabric.lineage]:
        if lyr is not None:
            lyr.reload()
    from .history import find_history_layer
    hist = find_history_layer(fabric)
    if hist is not None:
        hist.reload()


def _wipe_unposted(fabric, record_gid):
    """Delete this record's draft rows and release holds. Live parcels and their lineage stay."""
    from . import mistake as M
    from . import safeguards as G

    _require_saved(fabric)
    gid = _quote(record_gid)
    provider, source, schema, tables = G.target(fabric)
    ids = _draft_global_ids(fabric, record_gid)
    sql = []
    for lyr in _edit_layers(fabric):
        table = M._table(provider, schema, lyr)
        if lyr.fields().indexOf(HELD) >= 0:
            sql.append("UPDATE %s SET %s = NULL, %s = NULL WHERE %s = %s" % (  # nosec B608
                table, M._q(provider, HELD), M._q(provider, HELD_HASH), M._q(provider, HELD), gid))
        if lyr.fields().indexOf(DRAFT) >= 0:
            sql.append("DELETE FROM %s WHERE %s = 1 AND %s = %s" % (  # nosec B608
                table, M._q(provider, DRAFT), M._q(provider, "CreatedByRecord"), gid))
    if ids and fabric.lineage is not None:
        # Only the draft children. A county record's older lineage points at live parcels.
        sql.append("DELETE FROM %s WHERE %s IN (%s)" % (  # nosec B608
            M._table(provider, schema, fabric.lineage), M._q(provider, "ChildID"),
            ", ".join(_quote(one) for one in ids)))
    if provider == "ogr":
        M.gpkg_commit(source, tables, sql)
    elif provider in ("postgres", "mssql"):
        M._server_commit(provider, source, schema, tables, sql)
    else:
        raise RuntimeError(
            "Removing unposted work works on a GeoPackage, PostgreSQL or SQL Server fabric.")
    _reload_edited(fabric)
    rec = fabric.record_by_id(record_gid)
    if rec is None:
        reload_unposted(fabric)
        return
    from .fabric import EditSession
    if has_live(fabric, record_gid):
        # It was an older record. Leave it null so the next edit is still unposted.
        with EditSession([fabric.records], "Discard record") as ed:
            ed.change(fabric.records, rec.id(), POSTED, NULL)
        # shortcut: ParcelCount can still count removed drafts, upgrade if that number is used before the next build
    else:
        # shortcut: the record's hidden outline stays until the next build, upgrade if that polygon misleads anyone
        with EditSession([fabric.records], "Discard record") as ed:
            ed.change(fabric.records, rec.id(), "ParcelCount", 0)
    remember(fabric)
    reload_unposted(fabric)


def discard(fabric, record_gid):
    """Delete a held record's draft rows and release what it was going to retire."""
    rec = fabric.record_by_id(record_gid)
    if rec is None:
        raise RuntimeError("Record not found")
    posted = rec[POSTED] if rec.fields().indexOf(POSTED) >= 0 else 1
    if not edits_are_unposted(posted):
        raise RuntimeError("That record is already on the live fabric. Use Remove mistake to roll it back.")
    if not is_held_value(posted) and not has_draft(fabric, record_gid) and not has_hold(fabric, record_gid):
        raise RuntimeError("That record has nothing unposted to discard.")
    _wipe_unposted(fabric, record_gid)


def delete_draft_parcels(fabric, global_ids):
    """Delete these unposted parcels. The live map stays. The last one releases that record's holds."""
    from . import mistake as M
    from . import safeguards as G

    wanted = []
    for gid in global_ids or ():
        text = str(gid or "")
        if text and text not in wanted:
            wanted.append(text)
    if not wanted:
        return 0
    allowed = {row["gid"]: row for row in draft_parcel_rows(fabric)}
    missing = [gid for gid in wanted if gid not in allowed]
    if missing:
        raise RuntimeError("Only unposted parcels can be removed this way.")
    _require_saved(fabric)
    provider, source, schema, tables = G.target(fabric)
    gid_sql = ", ".join(_quote(gid) for gid in wanted)
    sql = ["DELETE FROM %s WHERE %s = 1 AND %s IN (%s)" % (  # nosec B608
        M._table(provider, schema, fabric.parcels), M._q(provider, DRAFT),
        M._q(provider, "GlobalID"), gid_sql)]
    if fabric.lineage is not None:
        sql.append("DELETE FROM %s WHERE %s IN (%s)" % (  # nosec B608
            M._table(provider, schema, fabric.lineage), M._q(provider, "ChildID"), gid_sql))
    if provider == "ogr":
        M.gpkg_commit(source, tables, sql)
    elif provider in ("postgres", "mssql"):
        M._server_commit(provider, source, schema, tables, sql)
    else:
        raise RuntimeError(
            "Removing unposted work works on a GeoPackage, PostgreSQL or SQL Server fabric.")
    _reload_edited(fabric)
    records = {allowed[gid]["record_gid"] for gid in wanted if allowed[gid]["record_gid"]}
    for rec_gid in records:
        if draft_parcel_count(fabric, rec_gid):
            # shortcut: orphan draft lines may remain while a sibling parcel is unposted, upgrade if those lines mislead
            continue
        _wipe_unposted(fabric, rec_gid)
    reload_unposted(fabric)
    return len(wanted)


def _unfiltered_hit(layer, expr):
    from .parcel_numbers import unfiltered
    if layer is None:
        return False
    src = unfiltered(layer, refresh=True)
    req = QgsFeatureRequest().setFilterExpression(expr)
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    req.setLimit(1)
    return any(True for _ in src.getFeatures(req))


def has_draft(fabric, record_gid):
    lyr = fabric.parcels
    if lyr is None or lyr.fields().indexOf(DRAFT) < 0:
        return False
    return _unfiltered_hit(
        lyr, '"%s" = 1 AND "CreatedByRecord" = %s' % (DRAFT, _quote(record_gid)))


def has_hold(fabric, record_gid):
    """This record is going to retire something when it is posted."""
    gid = _quote(record_gid)
    for lyr in _edit_layers(fabric):
        if lyr.fields().indexOf(HELD) < 0:
            continue
        if _unfiltered_hit(lyr, '"%s" = %s' % (HELD, gid)):
            return True
    return False


def has_live(fabric, record_gid):
    """A current parcel this record already put on the live fabric."""
    from .fabric import CURRENT
    req = QgsFeatureRequest().setFilterExpression(
        '%s AND "CreatedByRecord" = %s AND ("%s" IS NULL OR "%s" = 0)' % (
            CURRENT, _quote(record_gid), DRAFT, DRAFT))
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    req.setLimit(1)
    return any(True for _ in fabric.parcels.dataProvider().getFeatures(req))


def source_layers(fabric, roles, project=None):
    """Fabric layers plus the Unposted clones of those same tables. Feature ids match."""
    out = []
    for role in roles:
        lyr = fabric.layers.get(role)
        if lyr is not None:
            out.append(lyr)
    want = set(roles)
    out.extend(lyr for lyr in project_layers(fabric, project) if lyr.customProperty("qpf/unposted") in want)
    return out


def project_layers(fabric, project=None):
    project = project or QgsProject.instance()
    return [lyr for lyr in project.mapLayers().values()
            if lyr.customProperty("qpf/fabric_id") == fabric.id and lyr.customProperty("qpf/role") == ROLE]


def reload_unposted(fabric, project=None):
    for lyr in project_layers(fabric, project):
        lyr.reload()


def refresh_unposted(fabric, project=None):
    """Point the Unposted layers at the active held record, or at every draft."""
    project = project or QgsProject.instance()
    from qgis.core import QgsExpressionContextUtils
    show_all = QgsExpressionContextUtils.projectScope(project).variable("qpf_show_all_unposted") == "1"
    gid = fabric.active_record_id(project)
    record_gid = None if show_all or not gid or str(gid) not in _UNPOSTED else gid
    for lyr in project_layers(fabric, project):
        expr = unposted_expr(lyr, record_gid)
        if not lyr.isEditable() and lyr.subsetString() != expr:
            lyr.setSubsetString(expr)


def ensure_layers(fabric, project=None):
    """One Unposted parcel, line, point and connection layer. Same tables, draft rows only."""
    from qgis.core import QgsFillSymbol, QgsLineSymbol, QgsMarkerSymbol, QgsSingleSymbolRenderer
    project = project or QgsProject.instance()
    root = project.layerTreeRoot()
    group = root.findGroup(fabric.name)
    if group is None:
        return
    have = {lyr.customProperty("qpf/unposted") for lyr in project_layers(fabric, project)}
    order = (
        (S.ROLE_PARCELS, "Unposted Parcels", "parcel"),
        (S.ROLE_LINES, "Unposted Lines", "line"),
        (S.ROLE_POINTS, "Unposted Points", "point"),
        (S.ROLE_CONNECTIONS, "Unposted Connections", "line"),
    )
    for role, title, kind in order:
        if role in have:
            continue
        src = fabric.layers.get(role)
        if src is None or src.fields().indexOf(DRAFT) < 0:
            continue
        lyr = src.clone()
        lyr.setName(title)
        lyr.setSubsetString(unposted_expr(lyr))
        lyr.setCustomProperty("qpf/fabric_id", fabric.id)
        lyr.setCustomProperty("qpf/role", ROLE)
        lyr.setCustomProperty("qpf/unposted", role)
        lyr.setReadOnly(True)
        color = "196,92,0"
        if kind == "parcel":
            sym = QgsFillSymbol.createSimple({"color": "196,92,0,50", "outline_color": color,
                                              "outline_width": "0.8"})
        elif kind == "point":
            sym = QgsMarkerSymbol.createSimple({"name": "circle", "size": "2.2", "color": color,
                                                "outline_color": "255,255,255", "outline_width": "0.3"})
        else:
            sym = QgsLineSymbol.createSimple({"color": color, "width": "0.7"})
        lyr.setRenderer(QgsSingleSymbolRenderer(sym))
        project.addMapLayer(lyr, False)
        group.insertLayer(0, lyr)
    refresh_unposted(fabric, project)
