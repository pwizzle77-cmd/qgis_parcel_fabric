"""Parcel Fabric for QGIS entry point."""


def classFactory(iface):
    from .i18n import install_translator, remove_translator

    translator = install_translator()
    try:
        from .plugin import ParcelFabricPlugin

        plugin = ParcelFabricPlugin(iface)
    except Exception:
        remove_translator(translator)
        raise
    plugin._translator = translator
    return plugin
