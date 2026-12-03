"""Qt translations for this plugin, using the QGIS locale."""

import os

from qgis.PyQt.QtCore import QCoreApplication, QSettings, QTranslator

HERE = os.path.dirname(os.path.abspath(__file__))
CONTEXT = "ParcelFabric"

# One catalog per language. Brazilian Portuguese and Traditional Chinese
# are not this set: pt_BR and zh_TW/zh_HK stay English.
_BY_LANG = {
    "es": "es",
    "de": "de",
    "fr": "fr",
    "it": "it",
    "nl": "nl",
    "pl": "pl",
    "sv": "sv",
    "ja": "ja",
}


def catalog_for(locale_name):
    """File stem for a QGIS locale, or None when the UI stays English."""
    name = (locale_name or "").strip().replace("-", "_").split("@", 1)[0].split(".", 1)[0]
    if not name or name.lower().startswith("en"):
        return None
    if name.startswith("pt_BR"):
        return None
    if name.startswith(("zh_TW", "zh_HK", "zh_MO", "zh_Hant")):
        return None
    if name in ("pt", "pt_PT") or name.startswith("pt_PT"):
        return "pt_PT"
    if name in ("zh", "zh_CN", "zh_Hans", "zh_SG") or name.startswith(("zh_CN", "zh_Hans", "zh_SG")):
        return "zh_CN"
    lang = name.split("_", 1)[0]
    if lang in ("pt", "zh"):
        return None
    return _BY_LANG.get(lang)


def qgis_locale():
    try:
        from qgis.core import QgsApplication
        name = QgsApplication.locale() or ""
    except Exception:
        name = ""
    if not name:
        name = str(QSettings().value("locale/userLocale", "") or "")
    return name


def install_translator():
    """Install this plugin's translator for the current QGIS language."""
    code = catalog_for(qgis_locale())
    if not code:
        return None
    path = os.path.join(HERE, "i18n", "parcel_fabric_{}.qm".format(code))
    if not os.path.isfile(path):
        return None
    translator = QTranslator()
    if not translator.load(path):
        return None
    QCoreApplication.installTranslator(translator)
    return translator


def remove_translator(translator):
    if translator is not None:
        QCoreApplication.removeTranslator(translator)


def tr(text):
    return QCoreApplication.translate(CONTEXT, "" if text is None else str(text))
