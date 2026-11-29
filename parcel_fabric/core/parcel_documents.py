# -*- coding: utf-8 -*-
"""More than one legal record on a parcel.

CreatedByRecord is still the record that created this version of the parcel,
and RetiredByRecord is still the one that retired it. Parcel_Documents holds
the others (the deed a merge kept from each parent, a split's new deed plus
the parent's deed).
"""

from qgis.core import Qgis, QgsFeature, QgsFeatureRequest

from . import schema as S
from .fabric import EditSession, quote


def _gid(value):
    if value is None:
        return ""
    if hasattr(value, "isNull") and value.isNull():
        return ""
    return str(value)


def _attr(feat, name):
    try:
        return feat[name]
    except KeyError:
        return None


def documents_for(fabric, parcel):
    """Record ids on this parcel, the creating and retiring records first."""
    seen = []

    def add(gid):
        gid = _gid(gid)
        if gid and gid not in seen:
            seen.append(gid)

    add(_attr(parcel, "CreatedByRecord"))
    add(_attr(parcel, "RetiredByRecord"))
    parcel_gid = _gid(_attr(parcel, "GlobalID"))
    if not parcel_gid:
        return seen
    req = QgsFeatureRequest().setFilterExpression('"ParcelID" = %s' % quote(parcel_gid))
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    for row in fabric.documents.getFeatures(req):
        add(row["RecordID"])
    return seen


def carry(fabric, parents, children, record_gid):
    """Give each parent and child ``record_gid`` and every document the parents already have.

    A second call with the same ids adds nothing. Returns how many rows were added.
    """
    records, targets = [], []

    def add_rec(gid):
        gid = _gid(gid)
        if gid and gid not in records:
            records.append(gid)

    def add_target(feat):
        if feat is None:
            return
        gid = _gid(_attr(feat, "GlobalID"))
        if gid and gid not in targets:
            targets.append(gid)
        add_rec(_attr(feat, "CreatedByRecord"))
        add_rec(_attr(feat, "RetiredByRecord"))

    add_rec(record_gid)
    for feat in list(parents or []) + list(children or []):
        add_target(feat)
    if not targets or not records:
        return 0
    lyr = fabric.documents
    for gid in list(targets):
        for extra in documents_for(fabric, {"GlobalID": gid, "CreatedByRecord": None, "RetiredByRecord": None}):
            add_rec(extra)
    # documents_for also re-reads the link table. Collect those before inserting.
    have = set()
    req = QgsFeatureRequest().setFilterExpression(
        '"ParcelID" IN (%s)' % ", ".join(quote(g) for g in targets))
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    for row in lyr.getFeatures(req):
        have.add((_gid(row["ParcelID"]), _gid(row["RecordID"])))
    fresh = [(p, r) for p in targets for r in records if (p, r) not in have and r]
    if not fresh:
        return 0
    with EditSession([lyr], "Parcel documents") as ed:
        for parcel_gid, rec in fresh:
            feat = QgsFeature(lyr.fields())
            for name, val in (("GlobalID", S.new_guid()), ("ParcelID", parcel_gid), ("RecordID", rec)):
                i = lyr.fields().indexOf(name)
                if i >= 0:
                    feat.setAttribute(i, val)
            ed.add(lyr, feat)
    return len(fresh)
