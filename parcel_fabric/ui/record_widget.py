# -*- coding: utf-8 -*-
"""Record dropdown that shows one name until the list is opened.

QGIS's ValueRelation widget loads every Records row each time a parcel form
opens. A county fabric has tens of thousands of records, so the form waits
on that list even though it only has to show the current name.
"""

from qgis.core import Qgis, QgsFeatureRequest, QgsProject
from qgis.PyQt.QtWidgets import QComboBox, QLabel, QVBoxLayout
from qgis.gui import QgsEditorConfigWidget, QgsEditorWidgetFactory, QgsEditorWidgetWrapper, QgsGui

from ..core.fabric import PROP_FABRIC, PROP_ROLE, quote
from ..core.schema import ROLE_RECORDS
from ..i18n import tr

WIDGET_ID = "ParcelFabricRecord"
# (records layer id) -> (feature count, [(gid, name), ...])
# shortcut: kept for this QGIS session; a new record shows up because the count changed.
_ROWS = {}
_FACTORY = None


def _blank(value):
    if value is None or value == "":
        return True
    return hasattr(value, "isNull") and value.isNull()


def records_layer_for(layer):
    """The Records layer of the same fabric, or ``layer`` when it is that table."""
    if layer is None:
        return None
    if layer.customProperty(PROP_ROLE) == ROLE_RECORDS:
        return layer
    fid = layer.customProperty(PROP_FABRIC)
    if not fid:
        return None
    for other in QgsProject.instance().mapLayers().values():
        if other.customProperty(PROP_FABRIC) == fid and other.customProperty(PROP_ROLE) == ROLE_RECORDS:
            return other
    return None


def record_name(records, gid):
    """The name of one record. Does not read the rest of the table."""
    if records is None or _blank(gid):
        return ""
    fields = records.fields()
    req = QgsFeatureRequest()
    req.setFilterExpression('"GlobalID" = %s' % quote(gid))
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    name_i = fields.indexOf("Name")
    if name_i >= 0:
        req.setSubsetOfAttributes([name_i])
    req.setLimit(1)
    feat = next(records.getFeatures(req), None)
    if feat is None:
        return str(gid)
    name = feat["Name"]
    return str(gid) if name is None or name == "" else str(name)


def record_rows(records):
    """Every record id and name, fetched once per session unless the count changes."""
    if records is None:
        return []
    count = records.featureCount()
    cached = _ROWS.get(records.id())
    if cached is not None and cached[0] == count:
        return cached[1]
    fields = records.fields()
    req = QgsFeatureRequest()
    req.setFlags(Qgis.FeatureRequestFlag.NoGeometry)
    want = [i for i in (fields.indexOf("GlobalID"), fields.indexOf("Name")) if i >= 0]
    if want:
        req.setSubsetOfAttributes(want)
    rows = []
    for feat in records.getFeatures(req):
        name = feat["Name"]
        rows.append((feat["GlobalID"], "" if name is None else str(name)))
    rows.sort(key=lambda row: row[1].casefold())
    _ROWS[records.id()] = (count, rows)
    return rows


class RecordCombo(QComboBox):
    """The current record, with the full list loaded on open."""

    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self._layer = layer
        self._loaded = False
        self.filling = False
        self.setMinimumContentsLength(16)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)

    @property
    def loaded(self):
        return self._loaded

    def show_current(self, gid, name):
        self.filling = True
        if not self._loaded:
            self.clear()
            self.addItem(name or "(none)", None if _blank(gid) else gid)
            self.setCurrentIndex(0)
        else:
            key = None if _blank(gid) else gid
            index = self.findData(key)
            if index < 0:
                self.addItem(name or str(gid), key)
                index = self.count() - 1
            self.setCurrentIndex(index)
        self.filling = False

    def showPopup(self):  # noqa: N802 (Qt API name)
        if not self._loaded:
            self._load()
        super().showPopup()

    def _load(self):
        current = self.currentData()
        self.filling = True
        self.clear()
        self.addItem(tr("(none)"), None)
        for gid, name in record_rows(records_layer_for(self._layer)):
            self.addItem(name or str(gid), gid)
        self._loaded = True
        index = self.findData(current)
        if index < 0 and not _blank(current):
            self.addItem(str(current), current)
            index = self.count() - 1
        if index < 0:
            index = 0
        self.setCurrentIndex(index)
        self.filling = False


class RecordWidgetWrapper(QgsEditorWidgetWrapper):
    def createWidget(self, parent):  # noqa: N802 (Qt API name)
        return RecordCombo(self.layer(), parent)

    def initWidget(self, editor):  # noqa: N802 (Qt API name)
        self.box = editor
        editor.currentIndexChanged.connect(self._changed)

    def valid(self):
        return isinstance(self.widget(), RecordCombo)

    def value(self):
        box = self.widget()
        return None if not isinstance(box, RecordCombo) else box.currentData()

    def setValue(self, value):  # noqa: N802 (Qt API name)
        box = self.widget()
        if not isinstance(box, RecordCombo):
            return
        gid = None if _blank(value) else value
        name = record_name(records_layer_for(self.layer()), gid)
        box.show_current(gid, name or ("(none)" if gid is None else str(gid)))

    def _changed(self, _index):
        if self.box is not None and not self.box.filling:
            self.emitValueChanged()


class _Config(QgsEditorConfigWidget):
    def __init__(self, layer, field_idx, parent):
        super().__init__(layer, field_idx, parent)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(tr("Shows the current record. The full list loads when the list is opened.")))

    def config(self):
        return {}

    def setConfig(self, config):  # noqa: N802 (Qt API name)
        pass


class RecordWidgetFactory(QgsEditorWidgetFactory):
    def __init__(self):
        super().__init__(tr("Record"))

    def create(self, layer, field_idx, editor, parent):
        return RecordWidgetWrapper(layer, field_idx, editor, parent)

    def configWidget(self, layer, field_idx, parent):  # noqa: N802 (Qt API name)
        return _Config(layer, field_idx, parent)


def register_record_widget():
    """Register the dropdown once. Returns whether parcel forms can use it."""
    global _FACTORY
    if _FACTORY is not None:
        return True
    factory = RecordWidgetFactory()
    if not QgsGui.editorWidgetRegistry().registerWidget(WIDGET_ID, factory):
        return False
    _FACTORY = factory
    return True
