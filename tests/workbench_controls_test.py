# SPDX-License-Identifier: GPL-3.0-or-later
from unittest.mock import Mock, patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mihomehub.core.models import DeviceDetail, PropInfo
from mihomehub.ui.prop_widgets import ReadOnlySection, build_prop_section
from mihomehub.ui.workbench_panel import WorkbenchPanel


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("key,bounds,kind,value,expected", [
    ("target-temperature", (16, 30, 0.5), "float", 25.5, "25.5 ℃"),
    ("color-temperature", (2700, 6500, 100), "uint", 3100, "3100 K"),
    ("brightness", (0, 100), "uint", 0, "0%"),
    ("other", (0.25, 4.25, 1), "float", 1.25, "1.25"),
])
def test_slider_step_and_no_right_click_write(app, key, bounds, kind, value, expected):
    write = Mock()
    section = build_prop_section(PropInfo(key, key, kind, True, True, bounds), write)
    section.refresh_value(value)
    slider = section._slider
    assert section._value_label.text() == slider.toolTip() == expected
    QTest.mouseClick(slider, Qt.RightButton)
    write.assert_not_called()
    slider.sliderReleased.emit()
    write.assert_called_once_with(value)
    section.refresh_value(None)
    assert section._value_label.text() == "—"
    section.deleteLater()


@pytest.mark.parametrize("bounds", [(1,), (1, 1), (1, 10, 0), (0, 100, 0.5), (0, 2**32)])
def test_invalid_ranges_have_no_slider(app, bounds):
    prop = PropInfo("level", "档位", "uint", True, True, bounds)
    section = build_prop_section(prop, Mock())
    assert isinstance(section, ReadOnlySection)
    section.deleteLater()


def test_group_member_readback_and_failed_write(app):
    jobs = Mock()
    panel = WorkbenchPanel(Mock(), jobs)
    panel._current_did = "fake"
    master = PropInfo("mode-one", "模式", "bool", True, True)
    child = PropInfo("mode-one-level", "档位", "uint", True, True, (1, 5, 1))
    panel._build_module_defs(DeviceDetail("fake", "", "", [master, child], []))
    group = panel._module_builders["group:mode-one"]()
    sec = panel._sections[child.name]
    assert not sec.isEnabled()
    group.refresh_value(True)
    assert sec.isEnabled()
    panel._reload_readings()
    jobs.submit.call_args.args[0]()
    panel._service.read_props.assert_called_once_with("fake", [master.name, child.name])
    panel._write(child, child.name, 5)
    with patch.object(panel, "_on_write_error"):
        jobs.submit.call_args.kwargs["on_error"](RuntimeError())
    jobs.submit.call_args.kwargs["on_success"](2)
    assert sec._value_label.text() == "2"
    group.deleteLater()
    panel.deleteLater()
