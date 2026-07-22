# SPDX-License-Identifier: GPL-3.0-or-later
"""Processing provider exposed by the Field Boundary Tools plugin."""

from qgis.PyQt.QtCore import QCoreApplication
from qgis.core import QgsProcessingProvider

from .create_field_layer import CreateCountyFieldLayerAlgorithm


class FieldBoundaryToolsProvider(QgsProcessingProvider):
    """Provide field-boundary algorithms to the Processing Toolbox."""

    def id(self):
        return "field_boundary_tools"

    def name(self):
        return QCoreApplication.translate(
            "FieldBoundaryToolsProvider", "Field Boundaries"
        )

    def longName(self):
        return self.name()

    def loadAlgorithms(self):
        self.addAlgorithm(CreateCountyFieldLayerAlgorithm())

