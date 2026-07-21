# SPDX-License-Identifier: GPL-3.0-or-later
"""Plugin lifecycle for the Field Boundary Tools Processing provider."""

from qgis.core import QgsApplication

from .provider import FieldBoundaryToolsProvider


class FieldBoundaryToolsPlugin:
    """Register and unregister the plugin's Processing provider."""

    def __init__(self, iface):
        self.iface = iface
        self.provider = None

    def initProcessing(self):
        """Register the provider for desktop QGIS and qgis_process."""

        if self.provider is None:
            self.provider = FieldBoundaryToolsProvider()
            QgsApplication.processingRegistry().addProvider(self.provider)

    def initGui(self):
        self.initProcessing()

    def unload(self):
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

