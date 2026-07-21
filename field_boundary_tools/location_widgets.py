# SPDX-License-Identifier: GPL-3.0-or-later
"""Dependent county selector for the QGIS Processing dialog."""

from __future__ import annotations

from qgis.PyQt.QtWidgets import QComboBox

from processing.gui.wrappers import WidgetWrapper

from .location_catalog import counties_for_state_index


class CountyWidgetWrapper(WidgetWrapper):
    """Show only counties belonging to the state selected above this parameter."""

    STATE_PARAMETER = "STATE"

    def __init__(self, *args, **kwargs):
        self._pending_value = None
        self._state_wrapper = None
        super().__init__(*args, **kwargs)

    def createWidget(self):
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(28)
        combo.currentIndexChanged.connect(self._emit_change)
        return combo

    def _emit_change(self, _index):
        self.widgetValueHasChanged.emit(self)

    def postInitialize(self, wrappers):
        for wrapper in wrappers:
            if wrapper.parameterDefinition().name() == self.STATE_PARAMETER:
                self._state_wrapper = wrapper
                wrapper.widgetValueHasChanged.connect(self._state_changed)
                break
        self._populate(self._selected_state_index())

    def _state_changed(self, _wrapper):
        self._populate(self._selected_state_index())
        self.widgetValueHasChanged.emit(self)

    def _selected_state_index(self):
        if self._state_wrapper is None:
            return 0
        try:
            value = self._state_wrapper.parameterValue()
        except (AttributeError, TypeError):
            value = None
        if isinstance(value, (list, tuple)):
            value = value[0] if value else 0
        try:
            return int(value)
        except (TypeError, ValueError):
            widget = getattr(self._state_wrapper, "widget", None)
            return widget.currentIndex() if widget is not None else 0

    def _populate(self, state_index):
        current = self._pending_value or self.value()
        self.widget.blockSignals(True)
        self.widget.clear()
        try:
            counties = counties_for_state_index(state_index)
        except (IndexError, TypeError, ValueError):
            counties = []
        for county in counties:
            self.widget.addItem(county["name"], county["fips"])
        if current:
            match = self.widget.findData(str(current).zfill(5))
            if match >= 0:
                self.widget.setCurrentIndex(match)
        self.widget.blockSignals(False)
        self._pending_value = None

    def setValue(self, value):
        if value is None:
            return
        wanted = str(value).zfill(5)
        match = self.widget.findData(wanted)
        if match >= 0:
            self.widget.setCurrentIndex(match)
        else:
            self._pending_value = wanted

    def value(self):
        value = self.widget.currentData()
        return value if value is not None else self._pending_value

