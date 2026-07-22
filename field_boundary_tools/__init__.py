# SPDX-License-Identifier: GPL-3.0-or-later
"""QGIS entry point for Field Boundary Tools."""


def classFactory(iface):
    from .plugin import FieldBoundaryToolsPlugin

    return FieldBoundaryToolsPlugin(iface)

