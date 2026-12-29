"""Runtime disruption tests -- simulating mid-run sensor/core changes.

These tests mock psutil to return normal data during __init__, then change
the mock before calling update() to simulate real-world events like CPU
hotplug, sensor disconnection, or permission changes.

All tests are marked @pytest.mark.xfail(strict=True) to document current
crashes without blocking CI.  When each crash is fixed, remove the xfail
marker so the test becomes a regression guard.
"""

from collections import OrderedDict
from unittest.mock import MagicMock

import pytest

from s_tui.sources.fan_source import FanSource
from s_tui.sources.freq_source import FreqSource
from s_tui.sources.rapl_power_source import RaplPowerSource
from s_tui.sources.temp_source import TempSource
from s_tui.sources.util_source import UtilSource
from tests.conftest import (
    RaplStats,
    SensorTemperature,
    make_cpu_freq_list,
    make_cpu_freq_overall,
    make_fans_dict,
)

# =====================================================================
# UtilSource -- core count changes
# =====================================================================


class TestUtilCoreCountChanges:
    def test_core_count_grows(self, mocker):
        """Simulate a core coming online mid-run (e.g. CPU hotplug)."""
        mocker.patch("psutil.cpu_count", return_value=4)
        mocker.patch("psutil.cpu_percent", return_value=[25.0, 30.0, 20.0, 15.0])
        mocker.patch(
            "s_tui.sources.source.Source._get_total_core_count", return_value=5
        )
        mocker.patch(
            "s_tui.sources.source.Source._get_online_cpu_ids",
            return_value=[0, 1, 2, 3],
        )
        src = UtilSource()
        assert len(src.get_sensor_list()) == 6  # Avg + 5 cores

        # Core comes online: 5 values now returned
        mocker.patch("psutil.cpu_percent", return_value=[25.0, 30.0, 20.0, 15.0, 10.0])
        mocker.patch(
            "s_tui.sources.source.Source._get_online_cpu_ids",
            return_value=[0, 1, 2, 3, 4],
        )
        src.update()

        # This should not crash
        summary = src.get_sensors_summary()
        assert summary is not None

    def test_taskset_affinity_does_not_mark_cores_offline(self, mocker):
        """Regression for issue #303.

        Running under `taskset -c ...` restricts the process's cpu_affinity()
        to a subset, but psutil.cpu_percent(percpu=True) still returns every
        online CPU. All cores must remain available.
        """
        mocker.patch("psutil.cpu_count", return_value=8)
        mocker.patch(
            "psutil.cpu_percent",
            return_value=[10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0],
        )
        mocker.patch(
            "s_tui.sources.source.Source._get_total_core_count", return_value=8
        )
        mocker.patch(
            "s_tui.sources.source.Source._get_online_cpu_ids",
            return_value=[3, 4, 5, 6],
        )
        src = UtilSource()
        src.update()

        readings = src.get_reading_list()
        assert readings[1:] == [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0]
        assert src.sensor_available[1:] == [True] * 8

    def test_taskset_with_offline_cpu_uses_system_online_ids(self, mocker, tmp_path):
        """Only the actually offline core is unavailable under taskset."""
        mocker.patch("psutil.cpu_count", return_value=8)
        mocker.patch(
            "psutil.cpu_percent",
            return_value=[10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0],
        )
        mocker.patch(
            "s_tui.sources.source.Source._get_total_core_count", return_value=8
        )
        online_cpu_file = tmp_path / "online"
        online_cpu_file.write_text("0-3,5-7\n")
        mocker.patch("s_tui.sources.source.ONLINE_CPU_LIST_PATH", online_cpu_file)
        affinity = mocker.patch("psutil.Process").return_value.cpu_affinity
        affinity.return_value = [3, 5, 6]

        src = UtilSource()
        src.update()

        summary = src.get_sensors_summary()
        assert summary == {
            "Avg": "40.0",
            "Core 0": "10.0",
            "Core 1": "20.0",
            "Core 2": "30.0",
            "Core 3": "40.0",
            "Core 4": "N/A",
            "Core 5": "50.0",
            "Core 6": "60.0",
            "Core 7": "70.0",
        }
        affinity.assert_not_called()

    def test_online_core_changes_without_count_change(self, mocker, tmp_path):
        """A core can replace another between two samples of the same length."""
        mocker.patch.object(UtilSource, "_get_total_core_count", return_value=3)
        mocker.patch("psutil.cpu_percent", side_effect=[[10, 20], [30, 40]])
        online = tmp_path / "online"
        mocker.patch("s_tui.sources.source.ONLINE_CPU_LIST_PATH", online)
        src = UtilSource()

        online.write_text("0,2\n")
        src.update()
        assert src.get_sensors_summary()["Core 1"] == "N/A"

        online.write_text("0-1\n")
        src.update()
        assert src.get_sensors_summary() == {
            "Avg": "35.0",
            "Core 0": "30.0",
            "Core 1": "40.0",
            "Core 2": "N/A",
        }

    @pytest.mark.parametrize("ids", [None, [0, 1, 2]])
    def test_online_ids_unavailable_then_recover(self, mocker, ids):
        """A failed lookup must not shrink the reading list or stick forever."""
        mocker.patch.object(UtilSource, "_get_total_core_count", return_value=3)
        mocker.patch(
            "psutil.cpu_percent", side_effect=[[10, 20], [30, 40], [50, 60, 70]]
        )
        mocker.patch.object(
            UtilSource, "_get_online_cpu_ids", side_effect=[ids, [0, 2]]
        )
        src = UtilSource()

        src.update()
        assert len(src.get_reading_list()) == len(src.get_sensor_list())
        assert src.get_sensors_summary()["Avg"] == "15.0"
        assert src.sensor_available[1:] == [False] * 3

        src.update()
        assert src.get_sensors_summary()["Core 1"] == "N/A"
        assert src.get_sensors_summary()["Core 2"] == "40.0"

        src.update()
        assert src.get_reading_list() == [60.0, 50.0, 60.0, 70.0]
        assert all(src.sensor_available)

    def test_core_count_shrinks(self, mocker):
        """Simulate a core going offline mid-run.

        The code marks offline cores as N/A and keeps the sensor list
        at its original length.
        """
        mocker.patch("psutil.cpu_count", return_value=4)
        mocker.patch("psutil.cpu_percent", return_value=[25.0, 30.0, 20.0, 15.0])
        mocker.patch(
            "s_tui.sources.source.Source._get_total_core_count", return_value=4
        )
        mocker.patch(
            "s_tui.sources.source.Source._get_online_cpu_ids",
            return_value=[0, 1, 2, 3],
        )
        src = UtilSource()
        assert len(src.get_sensor_list()) == 5

        # Core goes offline: only 3 values, online_ids shrinks
        mocker.patch("psutil.cpu_percent", return_value=[25.0, 30.0, 20.0])
        mocker.patch(
            "s_tui.sources.source.Source._get_online_cpu_ids",
            return_value=[0, 1, 2],
        )
        src.update()

        # Does not crash; sensor_list keeps original length
        summary = src.get_sensors_summary()
        assert summary is not None


# =====================================================================
# FreqSource -- core count changes
# =====================================================================


class TestFreqCoreCountChanges:
    def test_freq_core_count_shrinks(self, mocker):
        """cpu_freq(percpu=True) returns fewer cores after init.

        The code marks disappeared cores as N/A without crashing.
        """
        per_cpu_4 = make_cpu_freq_list(4)
        overall = make_cpu_freq_overall()

        def _freq_init(percpu=False):
            return per_cpu_4 if percpu else overall

        mocker.patch("psutil.cpu_freq", side_effect=_freq_init)
        mocker.patch(
            "s_tui.sources.source.Source._get_total_core_count", return_value=4
        )
        mocker.patch(
            "s_tui.sources.source.Source._get_online_cpu_ids",
            return_value=[0, 1, 2, 3],
        )
        src = FreqSource()
        assert len(src.get_sensor_list()) == 5

        # Now fewer cores
        per_cpu_2 = make_cpu_freq_list(2)

        def _freq_shrunk(percpu=False):
            return per_cpu_2 if percpu else overall

        mocker.patch("psutil.cpu_freq", side_effect=_freq_shrunk)
        mocker.patch(
            "s_tui.sources.source.Source._get_online_cpu_ids",
            return_value=[0, 1],
        )
        src.update()

        summary = src.get_sensors_summary()
        assert summary is not None


# =====================================================================
# TempSource -- sensor appear / disappear
# =====================================================================


class TestTempSensorChanges:
    def test_temp_sensor_disappears(self, mocker):
        """sensors_temperatures() returns fewer sensors mid-run.

        Disappeared sensor is marked N/A via sensor_available.
        """
        sensors_2 = [
            SensorTemperature(label="Core 0", current=55.0, high=80.0, critical=100.0),
            SensorTemperature(label="Core 1", current=60.0, high=80.0, critical=100.0),
        ]
        temps_2 = OrderedDict([("coretemp", sensors_2)])
        mocker.patch("psutil.sensors_temperatures", return_value=temps_2)
        src = TempSource()
        assert len(src.get_sensor_list()) == 2

        # Sensor disappears
        sensors_1 = [
            SensorTemperature(label="Core 0", current=55.0, high=80.0, critical=100.0),
        ]
        temps_1 = OrderedDict([("coretemp", sensors_1)])
        mocker.patch("psutil.sensors_temperatures", return_value=temps_1)
        src.update()

        summary = src.get_sensors_summary()
        assert summary is not None
        assert len(src.get_sensor_list()) == 2
        # Core 0 still available, Core 1 disappeared
        assert src.sensor_available[0] is True
        assert src.sensor_available[1] is False
        # Summary shows N/A for disappeared sensor
        values = list(summary.values())
        assert values[1] == "N/A"

    def test_temp_sensor_appears(self, mocker):
        """New sensor shows up in sensors_temperatures() mid-run."""
        sensors_1 = [
            SensorTemperature(label="Core 0", current=55.0, high=80.0, critical=100.0),
        ]
        temps_1 = OrderedDict([("coretemp", sensors_1)])
        mocker.patch("psutil.sensors_temperatures", return_value=temps_1)
        src = TempSource()
        assert len(src.get_sensor_list()) == 1

        # New sensor appears
        sensors_2 = [
            SensorTemperature(label="Core 0", current=55.0, high=80.0, critical=100.0),
            SensorTemperature(label="Core 1", current=60.0, high=80.0, critical=100.0),
        ]
        temps_2 = OrderedDict([("coretemp", sensors_2)])
        mocker.patch("psutil.sensors_temperatures", return_value=temps_2)
        src.update()

        summary = src.get_sensors_summary()
        assert len(summary) == len(src.get_reading_list())


# =====================================================================
# FanSource -- sensor disappear / None
# =====================================================================


class TestFanSensorChanges:
    def test_fan_returns_none_during_update(self, mocker):
        """sensors_fans() returns None mid-run — keeps stale data (GH-256)."""
        fans = make_fans_dict(count=1)
        mocker.patch("psutil.sensors_fans", return_value=fans)
        src = FanSource()
        assert src.get_is_available() is True
        src.update()
        prev_measurement = list(src.last_measurement)

        # Mid-run: returns None
        mocker.patch("psutil.sensors_fans", return_value=None)
        src.update()  # should not crash
        # Stale data preserved
        assert src.last_measurement == prev_measurement

    def test_fan_typeerror_during_update(self, mocker):
        """sensors_fans() raises TypeError mid-run — keeps stale data (GH-256)."""
        fans = make_fans_dict(count=1)
        mocker.patch("psutil.sensors_fans", return_value=fans)
        src = FanSource()
        assert src.get_is_available() is True
        src.update()
        prev_measurement = list(src.last_measurement)

        # Mid-run: psutil raises TypeError (sysfs None bug)
        mocker.patch("psutil.sensors_fans", side_effect=TypeError)
        src.update()  # should not crash
        # Stale data preserved
        assert src.last_measurement == prev_measurement

    def test_fan_sensor_disappears(self, mocker):
        """sensors_fans() returns empty dict mid-run.

        Disappeared fan sensor is marked N/A via sensor_available.
        """
        fans = make_fans_dict(count=1)
        mocker.patch("psutil.sensors_fans", return_value=fans)
        src = FanSource()
        assert len(src.get_sensor_list()) == 1

        # Sensor disappears
        mocker.patch("psutil.sensors_fans", return_value={})
        src.update()

        summary = src.get_sensors_summary()
        assert summary is not None
        assert len(src.get_sensor_list()) == 1
        assert src.sensor_available[0] is False
        # Summary shows N/A for disappeared sensor
        values = list(summary.values())
        assert values[0] == "N/A"


# =====================================================================
# RaplPowerSource -- reader failure mid-run
# =====================================================================


class TestRaplReaderFailsMidRun:
    def test_rapl_reader_fails_during_update(self, mocker):
        """RAPL energy file becomes unreadable mid-run."""
        reader = MagicMock()
        reader.read_power.return_value = [
            RaplStats(label="pkg", current=1000000.0, max=0.0),
        ]
        mocker.patch(
            "s_tui.sources.rapl_power_source.get_power_reader", return_value=reader
        )
        src = RaplPowerSource()
        assert src.get_is_available() is True

        # File disappears
        reader.read_power.side_effect = OSError("permission denied")
        src.update()  # should not crash
        assert src.get_is_available() is True  # or False, but no crash


# =====================================================================
# Source.update() exception propagation
# =====================================================================


class TestSourceUpdateExceptionPropagation:
    def test_source_update_raises_oserror(self, mocker):
        """Any psutil call raises OSError during update() — should not propagate."""
        mocker.patch("psutil.cpu_count", return_value=4)
        mocker.patch("psutil.cpu_percent", return_value=[25.0, 30.0, 20.0, 15.0])
        mocker.patch(
            "s_tui.sources.source.Source._get_total_core_count", return_value=4
        )
        mocker.patch(
            "s_tui.sources.source.Source._get_online_cpu_ids",
            return_value=[0, 1, 2, 3],
        )
        src = UtilSource()

        mocker.patch("psutil.cpu_percent", side_effect=OSError("device gone"))
        # In current code this propagates unhandled
        # The test verifies we want it to NOT propagate
        try:
            src.update()
        except OSError:
            pytest.fail("update() should not propagate OSError to caller")
