"""Tests for backward compatibility with legacy [GraphControll] config files.

Releases up to and including 1.1.4 saved general settings under a section
named ``[GraphControll]`` (with a trailing "l"). The typo fix in commit
``decdecf`` (first released in v1.1.6) switched both reading and writing to
``[GraphControl]`` without a fallback, so upgrading from 1.1.x lost the saved
refresh rate, UTF-8 mode, and temperature threshold.
"""

from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from s_tui.s_tui import GraphController


def _make_source(name, sensors):
    source = MagicMock()
    source.get_source_name.return_value = name
    source.get_sensor_list.return_value = sensors
    source.get_is_available.return_value = True
    return source


@pytest.fixture
def sources():
    return [
        _make_source("Temp", ["Core0,0", "Core1,0"]),
        _make_source("Frequency", ["Avg", "Core 0"]),
        _make_source("Util", ["Avg", "Core 0"]),
    ]


@pytest.fixture
def config_env(tmp_path, mocker, sources):
    """Point config helpers at tmp_path and use deterministic fake sources."""
    cfg_file = tmp_path / "s-tui.conf"

    mocker.patch("s_tui.s_tui.user_config_dir_exists", return_value=True)
    mocker.patch("s_tui.s_tui.make_user_config_dir", return_value=str(tmp_path))
    mocker.patch("s_tui.s_tui.get_user_config_dir", return_value=str(tmp_path))
    mocker.patch(
        "s_tui.s_tui.user_config_file_exists",
        side_effect=lambda: cfg_file.exists(),
    )
    mocker.patch("s_tui.s_tui.get_user_config_file", return_value=str(cfg_file))

    classes = [
        mocker.patch(f"s_tui.s_tui.{cls}")
        for cls in (
            "TempSource",
            "FreqSource",
            "UtilSource",
            "RaplPowerSource",
            "FanSource",
        )
    ]
    for cls_mock in classes:
        cls_mock.return_value.get_is_available.return_value = False
    # Map the first three classes to our fake sources in order.
    classes[0].return_value = sources[0]
    classes[0].return_value.get_is_available.return_value = True
    classes[1].return_value = sources[1]
    classes[1].return_value.get_is_available.return_value = True
    classes[2].return_value = sources[2]
    classes[2].return_value.get_is_available.return_value = True

    def _new_controller():
        ctrl = GraphController.__new__(GraphController)
        ctrl.conf = None
        ctrl.script_hooks_enabled = True
        ctrl.script_loader = None
        ctrl.refresh_rate = "2.0"
        ctrl.smooth_graph_mode = False
        ctrl.temp_thresh = None
        ctrl.stress_strategy = None
        ctrl.stress_workers = None
        ctrl.graphs_default_conf = defaultdict(dict)
        ctrl.summary_default_conf = defaultdict(dict)
        return ctrl

    return SimpleNamespace(
        path=cfg_file, new_controller=_new_controller, sources=sources
    )


class TestLegacyGraphControllSection:
    def test_loads_general_settings_from_legacy_section(self, config_env):
        config_env.path.write_text(
            "[GraphControll]\nrefresh = 0.5\nutf8 = True\ntthresh = 82\n"
        )
        ctrl = config_env.new_controller()

        ctrl._load_config(None)

        assert ctrl.refresh_rate == "0.5"
        assert ctrl.smooth_graph_mode is True
        assert ctrl.temp_thresh == "82"

    def test_missing_legacy_options_keep_defaults(self, config_env):
        config_env.path.write_text("[GraphControll]\nutf8 = False\n")
        ctrl = config_env.new_controller()

        ctrl._load_config(None)

        assert ctrl.refresh_rate == "2.0"
        assert ctrl.smooth_graph_mode is False
        assert ctrl.temp_thresh is None

    def test_new_section_options_take_precedence_over_legacy(self, config_env):
        config_env.path.write_text(
            "[GraphControl]\n"
            "refresh = 1.5\n"
            "\n"
            "[GraphControll]\n"
            "refresh = 0.5\n"
            "tthresh = 77\n"
        )
        ctrl = config_env.new_controller()

        ctrl._load_config(None)

        assert ctrl.refresh_rate == "1.5"
        assert ctrl.temp_thresh == "77"

    def test_cli_t_thresh_overrides_legacy_config(self, config_env):
        config_env.path.write_text("[GraphControll]\ntthresh = 77\n")
        ctrl = config_env.new_controller()

        ctrl._load_config(95)

        assert ctrl.temp_thresh == 95

    def test_per_sensor_sections_still_load_with_legacy_section(self, config_env):
        config_env.path.write_text(
            "[GraphControll]\n"
            "refresh = 1.0\n"
            "\n"
            "[Temp,Graphs]\n"
            "core0,0 = False\n"
            "core1,0 = True\n"
            "\n"
            "[Temp,Summaries]\n"
            "core0,0 = True\n"
            "core1,0 = False\n"
        )
        ctrl = config_env.new_controller()
        ctrl._load_config(None)

        assert ctrl.graphs_default_conf["Temp"] == {
            "core0,0": False,
            "core1,0": True,
        }
        assert ctrl.summary_default_conf["Temp"] == {
            "core0,0": True,
            "core1,0": False,
        }

    def test_raw_values_copied_without_double_interpolation(self, config_env):
        # A value stored as "50%%" is read back as "50%" by interpolation.
        # Copying interpolated values via set() would fail validation, while
        # copying raw=True must preserve the exact stored value.
        config_env.path.write_text("[GraphControll]\nnote = 50%%\n")
        ctrl = config_env.new_controller()

        ctrl._load_config(None)

        assert ctrl.conf.get("GraphControl", "note", raw=True) == "50%%"
        assert ctrl.conf.get("GraphControl", "note") == "50%"

    def test_save_after_migration_writes_new_section_and_roundtrips(self, config_env):
        config_env.path.write_text(
            "[GraphControll]\n"
            "refresh = 0.7\n"
            "utf8 = True\n"
            "tthresh = 81\n"
            "\n"
            "[Temp,Graphs]\n"
            "core0,0 = False\n"
            "core1,0 = True\n"
        )

        ctrl = config_env.new_controller()
        possible_sources = ctrl._load_config(None)
        ctrl.sources = [s for s in possible_sources if s.get_is_available()]

        from s_tui.sensors_menu import SensorsMenu

        graphs_menu = SensorsMenu(MagicMock(), ctrl.sources, ctrl.graphs_default_conf)
        summary_menu = SensorsMenu(MagicMock(), ctrl.sources, ctrl.summary_default_conf)
        # Unhide the first Temp sensor in Graphs before saving.
        graphs_menu.sensor_button_dict["Temp"][0].set_state(True)
        graphs_menu.on_apply(None)
        ctrl.view = SimpleNamespace(
            graphs_menu=graphs_menu,
            summary_menu=summary_menu,
            builtin_stress_menu=SimpleNamespace(
                get_strategy=lambda: "hashlib",
                get_num_workers=lambda: 4,
            ),
        )
        ctrl.save_settings()

        saved_text = config_env.path.read_text()
        assert "[GraphControl]" in saved_text
        assert "[GraphControll]" not in saved_text

        # A fresh load from the migrated file must preserve the values.
        fresh = config_env.new_controller()
        fresh._load_config(None)
        assert fresh.refresh_rate == "0.7"
        assert fresh.smooth_graph_mode is True
        assert fresh.temp_thresh == "81"
        assert fresh.graphs_default_conf["Temp"]["core0,0"] is True
        assert fresh.graphs_default_conf["Temp"]["core1,0"] is True

    def test_missing_config_file_still_works(self, config_env):
        # No file written: user_config_file_exists() is False.
        ctrl = config_env.new_controller()
        ctrl._load_config(None)

        assert ctrl.conf is None
        assert ctrl.refresh_rate == "2.0"
