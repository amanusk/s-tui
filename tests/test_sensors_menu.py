"""Tests for SensorsMenu: sensor visibility management and callbacks."""

import warnings
from unittest.mock import MagicMock

import pytest
import urwid

from s_tui.sensors_menu import SensorsMenu


def _make_mock_source(name, sensors):
    """Create a MockSource-like object with a name and sensor list."""
    src = MagicMock()
    src.get_source_name.return_value = name
    src.get_sensor_list.return_value = sensors
    return src


@pytest.fixture
def simple_sources():
    """Two sources with 2 and 3 sensors respectively."""
    return [
        _make_mock_source("CPU Util", ["Avg", "Core 0"]),
        _make_mock_source("Temp", ["Core 0", "Core 1", "Core 2"]),
    ]


@pytest.fixture
def default_conf():
    """Default config: all sensors visible (dict keyed by lowercase sensor name)."""
    return {
        "CPU Util": {"avg": True, "core 0": True},
        "Temp": {"core 0": True, "core 1": True, "core 2": True},
    }


@pytest.fixture
def menu(simple_sources, default_conf):
    return_fn = MagicMock()
    return SensorsMenu(return_fn, simple_sources, default_conf)


# =====================================================================
# Initialization
# =====================================================================


class TestSensorsMenuInit:
    def test_active_sensors_match_defaults(self, menu, default_conf):
        """active_sensors should mirror the default config values."""
        for name, conf_dict in default_conf.items():
            assert menu.active_sensors[name] == list(conf_dict.values())

    def test_sensor_button_dict_populated(self, menu):
        """Each source should have checkbox entries."""
        assert "CPU Util" in menu.sensor_button_dict
        assert "Temp" in menu.sensor_button_dict
        assert len(menu.sensor_button_dict["CPU Util"]) == 2
        assert len(menu.sensor_button_dict["Temp"]) == 3

    def test_get_size(self, menu):
        """get_size returns a (height, width) tuple."""
        size = menu.get_size()
        assert isinstance(size, tuple)
        assert len(size) == 2
        assert size[1] == SensorsMenu.MAX_TITLE_LEN

    def test_main_window_is_urwid_widget(self, menu):
        """main_window should be a urwid LineBox."""
        import urwid

        assert isinstance(menu.main_window, urwid.LineBox)

    def test_no_default_conf_defaults_to_all_true(self, simple_sources):
        """When default_source_conf entry is falsy, all sensors default True."""
        from collections import defaultdict

        conf = defaultdict(dict)
        return_fn = MagicMock()
        m = SensorsMenu(return_fn, simple_sources, conf)
        assert m.active_sensors["CPU Util"] == [True, True]
        assert m.active_sensors["Temp"] == [True, True, True]


# =====================================================================
# on_cancel
# =====================================================================


class TestSensorsMenuCancel:
    def test_on_cancel_calls_return_fn_with_update_false(self, menu):
        """on_cancel should call return_fn(update=False)."""
        menu.on_cancel(None)
        menu.return_fn.assert_called_once_with(update=False)


# =====================================================================
# on_apply
# =====================================================================


class TestSensorsMenuApply:
    def test_on_apply_no_changes(self, menu):
        """on_apply with no changes calls return_fn(update=False)."""
        menu.on_apply(None)
        menu.return_fn.assert_called_once_with(update=False)

    def test_on_apply_with_changes(self, menu):
        """on_apply after toggling a checkbox calls return_fn(update=True)."""
        # Uncheck the first sensor in "Temp"
        menu.sensor_button_dict["Temp"][0].set_state(False)
        menu.on_apply(None)
        menu.return_fn.assert_called_once_with(update=True)
        assert menu.active_sensors["Temp"][0] is False


# =====================================================================
# setall / checkall / uncheckall
# =====================================================================


class TestSensorsMenuCheckAll:
    def test_setall_cb_col(self, menu):
        """setall_cb_col sets all checkboxes in a named column."""
        # Uncheck all in Temp
        menu.setall_cb_col(None, "Temp", False)
        for cb in menu.sensor_button_dict["Temp"]:
            assert cb.get_state() is False

        # Re-check all
        menu.setall_cb_col(None, "Temp", True)
        for cb in menu.sensor_button_dict["Temp"]:
            assert cb.get_state() is True

    def test_setall_ignores_other_columns(self, menu):
        """setall_cb_col should only affect the matching source."""
        menu.setall_cb_col(None, "Temp", False)
        # CPU Util should be unchanged
        for cb in menu.sensor_button_dict["CPU Util"]:
            assert cb.get_state() is True


# =====================================================================
# Rendering and keypress handling
# =====================================================================


class TestSensorsMenuRendering:
    """Render and drive the widget tree the way GraphView displays it.

    Regression tests: SensorsMenu is shown inside an urwid.Overlay sized from
    menu.get_size() (GraphView._open_menu_overlay). With box_columns=[0, 1]
    on Pile columns this crashed on render with urwid 2.3.x:
    ``ValueError: too many values to unpack (expected 1, got 2)``.
    """

    @staticmethod
    def _overlay_for(menu):
        height, width = menu.get_size()
        return urwid.Overlay(
            menu.main_window,
            urwid.SolidFill(" "),
            ("fixed left", 1),
            width,
            "top",
            height,
        )

    @pytest.mark.parametrize("term_size", [(80, 24), (120, 40), (160, 50)])
    def test_overlay_render_and_navigation(self, term_size):
        sources = [
            _make_mock_source("Temp", ["T0", "T1", "T2"]),
            _make_mock_source("Freq", [f"C{i}" for i in range(8)]),
            _make_mock_source("Util", [f"U{i}" for i in range(4)]),
            _make_mock_source("Power", ["P0"]),
            _make_mock_source("Fan", ["F0", "F1"]),
        ]
        menu = SensorsMenu(MagicMock(), sources, {})
        overlay = self._overlay_for(menu)

        overlay.render(term_size, focus=True)
        keys = [
            "down",
            "right",
            "space",
            "down",
            "left",
            "j",
            "k",
            "page down",
            "page up",
            "enter",
        ]
        for _ in range(3):
            for key in keys:
                overlay.keypress(term_size, key)
                overlay.render(term_size, focus=True)

    def test_check_and_uncheck_buttons_via_keypress(self, menu):
        overlay = self._overlay_for(menu)
        overlay.render((120, 40), focus=True)

        # Body index 1 is the selector-buttons Columns; each column is a Pile
        # of [Check all, Uncheck all]. Index 1 corresponds to "Temp".
        selector_columns = menu.main_window.base_widget.body[1]
        temp_buttons_pile = selector_columns.contents[1][0]
        check_all_button = temp_buttons_pile.contents[0][0]
        uncheck_all_button = temp_buttons_pile.contents[1][0]

        uncheck_all_button.keypress((20,), "enter")
        assert menu.active_sensors["Temp"] == [True, True, True]
        assert all(cb.get_state() is False for cb in menu.sensor_button_dict["Temp"])
        assert all(cb.get_state() is True for cb in menu.sensor_button_dict["CPU Util"])

        menu.on_apply(None)
        assert menu.active_sensors["Temp"] == [False, False, False]
        assert menu.return_fn.call_args.kwargs == {"update": True}

        check_all_button.keypress((20,), "enter")
        assert all(cb.get_state() is True for cb in menu.sensor_button_dict["Temp"])

    def test_empty_source_column_renders_without_layout_warnings(self):
        sources = [
            _make_mock_source("Empty", []),
            _make_mock_source("Temp", ["Core 0"]),
        ]
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            menu = SensorsMenu(MagicMock(), sources, {})
            overlay = self._overlay_for(menu)
            overlay.render((120, 40), focus=True)
            overlay.keypress((120, 40), "down")
            overlay.render((120, 40), focus=True)

        layout_warnings = [
            w
            for w in caught
            if not issubclass(
                w.category,
                (DeprecationWarning, PendingDeprecationWarning, ResourceWarning),
            )
        ]
        assert layout_warnings == []
