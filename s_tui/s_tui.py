#!/usr/bin/python

# Copyright (C) 2017-2025 Alex Manuskin, Gil Tsuker
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301, USA
#
# This implementation was inspired by Ian Ward
# Urwid web site: http://excess.org/urwid/

"""CPU stress and monitoring utility"""

import argparse
import atexit
import configparser
import contextlib
import logging
import os
import signal
import subprocess
import sys
import time
import timeit
from collections import OrderedDict, defaultdict

import psutil
import urwid

# Menus
from s_tui.about_menu import AboutMenu
from s_tui.builtin_stress_menu import BuiltinStressMenu
from s_tui.builtin_stresser import BuiltinStresser
from s_tui.help_menu import HELP_MESSAGE, HelpMenu

# Helpers
from s_tui.helper_functions import (
    __version__,
    cat,
    get_processor_name,
    get_user_config_dir,
    get_user_config_file,
    kill_child_processes,
    make_user_config_dir,
    output_to_csv,
    output_to_json,
    output_to_terminal,
    seconds_to_text,
    str_to_bool,
    user_config_dir_exists,
    user_config_file_exists,
    which,
)
from s_tui.power_profile_menu import (
    SYSFS_AVAIL_EPP,
    SYSFS_AVAIL_GOVERNORS,
    SYSFS_EPP,
    SYSFS_GOVERNOR,
    PowerProfileMenu,
    read_available,
)
from s_tui.sensors_menu import SensorsMenu
from s_tui.sources.fan_source import FanSource
from s_tui.sources.freq_source import FreqSource
from s_tui.sources.rapl_power_source import RaplPowerSource
from s_tui.sources.script_hook_loader import ScriptHookLoader
from s_tui.sources.temp_source import TempSource

# Sources
from s_tui.sources.util_source import UtilSource
from s_tui.stress_menu import StressMenu
from s_tui.sturwid.bar_graph_vector import BarGraphVector
from s_tui.sturwid.summary_text_list import SummaryTextList

# Ui Elements
from s_tui.sturwid.ui_elements import DEFAULT_PALETTE, ViListBox, button, radio_button

UPDATE_INTERVAL = 1
HOOK_INTERVAL = 30 * 1000
DEGREE_SIGN = "\N{DEGREE SIGN}"
ZERO_TIME = seconds_to_text(0)

DEFAULT_LOG_FILE = "_s-tui.log"

DEFAULT_CSV_FILE = "s-tui_log_" + time.strftime("%Y-%m-%d_%H_%M_%S") + ".csv"

VERSION_MESSAGE = (
    "s-tui "
    + __version__
    + " - (C) 2017-2025 Alex Manuskin, Gil Tsuker\n\
    Released under GNU GPLv2"
)

ERROR_MESSAGE = "\n\
        Oops! s-tui has encountered a fatal error\n\
        Please report this bug here: https://github.com/amanusk/s-tui"

graph_controller = None


class MainLoop(urwid.MainLoop):
    """Inherit urwid Mainloop to catch special character inputs"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

    def _signal_handler(self, signum: int, frame: object) -> None:
        """signal handler for properly exiting Ctrl+C"""
        if graph_controller is not None:
            graph_controller.stress_controller.kill_stress_process()
        raise urwid.ExitMainLoop()

    def unhandled_input(self, data):
        logging.debug("Caught %s", data)
        if graph_controller is None:
            return
        if data == "q":
            graph_controller.stress_controller.kill_stress_process()
            raise urwid.ExitMainLoop()

        if data == "f1":
            graph_controller.view.on_help_menu_open(graph_controller.view.main_window_w)

        if data == "esc":
            graph_controller.view.on_menu_close()


class StressController:
    """
    Responsible for storing the data related to stress test options
    and operation
    """

    def __init__(self, stress_installed):
        self.stress_modes = ["Monitor"]
        self.stress_modes.append("s-tui stress")

        if stress_installed:
            self.stress_modes.append("Stress (ext)")

        self.current_mode = self.stress_modes[0]
        self.stress_process = None
        self._builtin_stresser = None

    def get_modes(self):
        """Returns all possible stress_modes for stress operations"""
        return self.stress_modes

    def get_current_mode(self):
        """Returns the current stress test mode, monitor/stress/other"""
        return self.current_mode

    def set_mode(self, mode):
        """Sets a stress test mode monitor/stress/other"""
        self.current_mode = mode

    def get_stress_process(self):
        """Returns the current external stress process running"""
        return self.stress_process

    def set_stress_process(self, proc):
        """Sets the current stress process running"""
        self.stress_process = proc

    @property
    def builtin_stresser(self):
        """Lazy-init BuiltinStresser on first use.

        Avoids creating multiprocessing primitives at startup, which can
        fail in restricted environments (e.g. containers without
        /dev/shm).
        """
        if self._builtin_stresser is None:
            self._builtin_stresser = BuiltinStresser()
        return self._builtin_stresser

    def kill_stress_process(self):
        """Kills the current running stress process"""
        try:
            kill_child_processes(self.stress_process)
        except psutil.NoSuchProcess:
            logging.debug("Stress process no longer exists")
        self.stress_process = None
        if self._builtin_stresser is not None:
            self._builtin_stresser.stop()

    def start_stress(self, stress_cmd):
        """Starts a new stress process with a given cmd"""
        with open(os.devnull, "w") as dev_null:
            try:
                stress_proc = subprocess.Popen(
                    stress_cmd,
                    stdout=dev_null,
                    stderr=dev_null,
                    start_new_session=True,
                )
                self.set_stress_process(psutil.Process(stress_proc.pid))
            except OSError:
                logging.debug("Unable to start stress")

    def start_builtin_stress(self, num_workers, strategy=None):
        """Starts the built-in Python CPU stresser."""
        try:
            self.builtin_stresser.start(num_workers, strategy=strategy)
        except OSError as err:
            logging.error("Unable to start built-in stresser: %s", err)
            self.current_mode = "Monitor"


class GraphView(urwid.WidgetPlaceholder):
    """
    A class responsible for providing the application's interface and
    graph display.
    The GraphView can change the state of the graph, since it provides the UI
    The change is state should be reflected in the GraphController
    """

    def __init__(self, controller):
        # constants
        self.left_margin = 0
        self.top_margin = 0

        # main control
        self.controller = controller
        self.main_window_w = []
        # Track per-source update failures to avoid log spam while preserving
        # actionable logs when failures start/stop.
        self.source_update_errors = {}

        # general urwid items
        self.clock_view = urwid.Text(ZERO_TIME, align="center")
        self.governor_view = urwid.Text("", align="center")
        self.epp_view = urwid.Text("", align="center")
        self._update_cpu_policy()
        self.refresh_rate_ctrl = urwid.Edit(
            ("Refresh[s]:"), self.controller.refresh_rate
        )
        self.hline = urwid.AttrMap(urwid.SolidFill(" "), "line")
        self.vline = urwid.WidgetPlaceholder(
            urwid.AttrMap(urwid.SolidFill("|"), "line")  # pyright: ignore[reportCallIssue]
        )

        self.mode_buttons = []

        self.summary_widget_index = None

        # Visible graphs are the graphs currently displayed, this is a
        # subset of the available graphs for display
        self.graph_place_holder = urwid.WidgetPlaceholder(urwid.Pile([]))  # pyright: ignore[reportCallIssue]

        # construct the various menus during init phase
        self.stress_menu = StressMenu(self.on_menu_close, self.controller.stress_exe)
        self.builtin_stress_menu = BuiltinStressMenu(
            self.on_menu_close,
            self.controller.stress_strategy,
            self.controller.stress_workers,
        )
        self.help_menu = HelpMenu(self.on_menu_close)
        self.about_menu = AboutMenu(self.on_menu_close)
        self.graphs_menu = SensorsMenu(
            self.on_graphs_menu_close,
            self.controller.sources,
            self.controller.graphs_default_conf,
        )
        self.summary_menu = SensorsMenu(
            self.on_summary_menu_close,
            self.controller.sources,
            self.controller.summary_default_conf,
        )

        # Create power profile menu if at least one setting is controllable
        self.power_profile_menu = self._create_power_profile_menu()

        # call super
        urwid.WidgetPlaceholder.__init__(self, self.main_window())  # pyright: ignore[reportCallIssue]
        urwid.connect_signal(self.refresh_rate_ctrl, "change", self.update_refresh_rate)

    def update_refresh_rate(self, _, new_refresh_rate):
        # Special case of 'q' in refresh rate
        if "q" in new_refresh_rate:
            self.on_exit_program()

        try:
            if float(new_refresh_rate) <= 0.001:
                pass
            else:
                self.controller.refresh_rate = new_refresh_rate
        except ValueError:
            self.controller.refresh_rate = "2.0"

    def update_displayed_information(self):
        """Update all the graphs that are being displayed"""

        recoverable_source_errors = (OSError, IOError, TypeError, ValueError)
        debug_mode = self.controller.args.debug or self.controller.args.debug_run

        for source in self.controller.sources:
            source_name = source.get_source_name()
            if any(self.graphs_menu.active_sensors[source_name]) or any(
                self.summary_menu.active_sensors[source_name]
            ):
                try:
                    source.update()
                    previous_error = self.source_update_errors.pop(source_name, None)
                    if previous_error is not None:
                        logging.info(
                            "Source %s recovered from update errors (%s)",
                            source_name,
                            previous_error,
                        )
                except recoverable_source_errors as err:
                    error_name = err.__class__.__name__
                    previous_error = self.source_update_errors.get(source_name)
                    self.source_update_errors[source_name] = error_name
                    if previous_error != error_name:
                        logging.warning(
                            "Source %s update failed with recoverable %s: %s",
                            source_name,
                            error_name,
                            err,
                        )
                    else:
                        logging.debug(
                            "Source %s update still failing with %s",
                            source_name,
                            error_name,
                        )
                except Exception as err:
                    error_name = err.__class__.__name__
                    self.source_update_errors[source_name] = error_name
                    logging.exception(
                        "Source %s update failed with unexpected %s",
                        source_name,
                        error_name,
                    )
                    if debug_mode:
                        raise

        for graph in self.visible_graphs.values():
            try:
                graph.update()
            except IndexError:
                logging.debug("Graph update failed")
            except Exception:
                logging.exception("Graph update failed with unexpected error")
                if debug_mode:
                    raise

        # update graph summery
        for summary in self.visible_summaries.values():
            try:
                summary.update()
            except IndexError:
                logging.debug("Summary update failed")
            except Exception:
                logging.exception("Summary update failed with unexpected error")
                if debug_mode:
                    raise

        self._update_cpu_policy()

        # Only update clock if not is stress mode
        if self.controller.stress_controller.get_current_mode() != "Monitor":
            self.clock_view.set_text(
                seconds_to_text(
                    timeit.default_timer() - self.controller.stress_start_time
                )
            )

    def on_reset_button(self, _):
        """Reset graph data and display empty graph"""
        for graph in self.visible_graphs.values():
            graph.reset()
        for graph in self.graphs.values():
            with contextlib.suppress(NotImplementedError):
                graph.source.reset()
        # Reset clock
        self.clock_view.set_text(ZERO_TIME)

        self.update_displayed_information()

    def on_menu_close(self):
        """Return to main screen"""
        self.original_widget = self.main_window_w

    def on_graphs_menu_close(self, update):
        """Return to main screen and update sensor that
        are active in the view"""
        logging.info("closing sensor menu, update=%s", update)
        if update:
            for sensor, visible_sensors in self.graphs_menu.active_sensors.items():
                self.graphs[sensor].set_visible_graphs(visible_sensors)
                # Update visible_graphs based on sensor selection
                if any(visible_sensors):
                    self.visible_graphs[sensor] = self.graphs[sensor]
                elif sensor in self.visible_graphs:
                    del self.visible_graphs[sensor]
            self.show_graphs()

        self.original_widget = self.main_window_w

    def on_summary_menu_close(self, update):
        """Return to main screen and update sensor that
        are active in the view"""
        logging.info("closing summary_menu menu, update=%s", update)
        if update:
            for sensor, visible_sensors in self.summary_menu.active_sensors.items():
                self.visible_summaries[sensor].update_visibility(visible_sensors)

        self.main_window_w.base_widget[0].body[  # pyright: ignore[reportIndexIssue, reportAttributeAccessIssue]
            self.summary_widget_index
        ] = self._generate_summaries()

        self.original_widget = self.main_window_w

    def _open_menu_overlay(self, menu):
        """Helper to open a menu overlay with cached size"""
        height, width = menu.get_size()
        self.original_widget = urwid.Overlay(
            menu.main_window,
            self.original_widget,
            ("fixed left", 1),
            width,
            "top",
            height,
        )

    def on_stress_menu_open(self, widget):
        """Open stress options"""
        self._open_menu_overlay(self.stress_menu)

    def on_builtin_stress_menu_open(self, widget):
        """Open built-in stress options"""
        self._open_menu_overlay(self.builtin_stress_menu)

    def on_help_menu_open(self, widget):
        """Open Help menu"""
        self._open_menu_overlay(self.help_menu)

    def on_about_menu_open(self, widget):
        """Open About menu"""
        self._open_menu_overlay(self.about_menu)

    def on_graphs_menu_open(self, widget):
        """Open Sensor menu on top of existing frame"""
        self._open_menu_overlay(self.graphs_menu)

    def on_summary_menu_open(self, widget):
        """Open Sensor menu on top of existing frame"""
        self._open_menu_overlay(self.summary_menu)

    def _create_power_profile_menu(self) -> PowerProfileMenu | None:
        """Create the power profile menu if at least one setting is controllable."""
        available_governors = read_available(SYSFS_AVAIL_GOVERNORS)
        available_epp = read_available(SYSFS_AVAIL_EPP)
        can_write_governor = os.access(SYSFS_GOVERNOR, os.W_OK)
        can_write_epp = os.access(SYSFS_EPP, os.W_OK)

        def _update_power_profile_menu_size(new_height: int, new_width: int) -> None:
            if isinstance(self.original_widget, urwid.Overlay):
                self.original_widget = self.original_widget.bottom_w
                self._open_menu_overlay(menu)

        menu = PowerProfileMenu(
            return_fn=self.on_menu_close,
            powerprofilesctl_exe=self.controller.powerprofilesctl_exe,
            can_write_governor=can_write_governor,
            can_write_epp=can_write_epp,
            available_governors=available_governors,
            available_epp=available_epp,
            update_size_fn=_update_power_profile_menu_size,
        )
        if not menu.is_controllable():
            logging.info("Power profile menu: nothing controllable, hiding")
            return None
        return menu

    def on_power_profile_menu_open(self, widget):
        """Open Power Profile menu"""
        if self.power_profile_menu is not None:
            self.power_profile_menu.refresh_state()
            self._open_menu_overlay(self.power_profile_menu)

    def on_mode_button(self, my_button, state):
        """Notify the controller of a new mode setting."""
        if state:
            # The new mode is the label of the button
            self.controller.set_mode(my_button.get_label())

    def on_unicode_checkbox(self, w=None, state=False):
        """Enable smooth edges if utf-8 is supported"""
        logging.debug("unicode State is %s", state)

        # Update the controller to the state of the checkbox
        self.controller.smooth_graph_mode = state
        if state:
            self.hline = urwid.AttrMap(
                urwid.SolidFill("\N{LOWER ONE QUARTER BLOCK}"), "line"
            )
            self.vline.original_widget = urwid.AttrMap(urwid.SolidFill("│"), "line")
        else:
            self.hline = urwid.AttrMap(urwid.SolidFill(" "), "line")
            self.vline.original_widget = urwid.AttrMap(urwid.SolidFill("|"), "line")

        for graph in self.graphs.values():
            graph.set_smooth_colors(state)
            graph.set_visible_graphs()

        self.show_graphs()

    def on_save_settings(self, w=None):
        """Calls controller save settings method"""
        self.controller.save_settings()

    def on_exit_program(self, w=None):
        """Calls controller exit_program method"""
        self.controller.exit_program()

    def _generate_graph_controls(self):
        """Display sidebar controls. i.e. buttons, and controls"""
        # setup mode radio buttons
        stress_modes = self.controller.stress_controller.get_modes()
        group = []
        for mode in stress_modes:
            self.mode_buttons.append(radio_button(group, mode, self.on_mode_button))

        # Set default radio button to "Monitor" mode
        self.mode_buttons[0].original_widget.set_state(True, do_callback=False)

        # Create list of buttons
        control_options = []
        control_options.append(button("Graphs", self.on_graphs_menu_open))
        control_options.append(button("Summaries", self.on_summary_menu_open))
        control_options.append(button("s-tui stress", self.on_builtin_stress_menu_open))
        if self.controller.stress_exe:
            control_options.append(button("Stress (ext)", self.on_stress_menu_open))
        if self.power_profile_menu is not None:
            control_options.append(
                button("Power Profile", self.on_power_profile_menu_open)
            )
        control_options.append(button("Reset", self.on_reset_button))
        control_options.append(button("Help", self.on_help_menu_open))
        control_options.append(button("About", self.on_about_menu_open))
        control_options.append(button("Save Settings", self.on_save_settings))
        control_options.append(button("Quit", self.on_exit_program))

        # Create the menu
        animate_controls = urwid.GridFlow(control_options, 18, 2, 0, "center")

        # Create smooth graph selection button
        default_smooth = self.controller.smooth_graph_mode
        if urwid.get_encoding_mode() == "utf8":
            unicode_checkbox = urwid.CheckBox(
                "UTF-8", state=default_smooth, on_state_change=self.on_unicode_checkbox
            )
            # Init the state of the graph according to the selected mode
            self.on_unicode_checkbox(state=default_smooth)
        else:
            unicode_checkbox = urwid.Text("[N/A] UTF-8")
            self.controller.smooth_graph_mode = False

        clock_widget = [
            urwid.Text(("bold text", "Stress Timer"), align="center"),
            self.clock_view,
        ]

        controls = [urwid.Text(("bold text", "Modes"), align="center")]
        controls += self.mode_buttons
        controls += [urwid.Divider()]
        controls += clock_widget
        controls += [
            urwid.Divider(),
            urwid.Text(("bold text", "Control Options"), align="center"),
            animate_controls,
            urwid.Divider(),
            urwid.Text(("bold text", "Visual Options"), align="center"),
            unicode_checkbox,
            self.refresh_rate_ctrl,
            urwid.Divider(),
            urwid.Text(("bold text", "Summaries"), align="center"),
        ]

        return controls

    def _update_cpu_policy(self):
        """Read CPU governor and energy performance preference from sysfs."""
        try:
            self.governor_view.set_text(cat(SYSFS_GOVERNOR, binary=False).strip())
        except OSError:
            self.governor_view.set_text("N/A")
        try:
            self.epp_view.set_text(cat(SYSFS_EPP, binary=False).strip())
        except OSError:
            self.epp_view.set_text("N/A")

    @staticmethod
    def _generate_cpu_stats():
        """Read and display processor name"""
        cpu_name = urwid.Text("CPU Name N/A", align="center")
        try:
            cpu_name = urwid.Text(get_processor_name().strip(), align="center")
        except OSError:
            logging.info("CPU name not available")
        return [
            urwid.Text(("bold text", "CPU Detected"), align="center"),
            cpu_name,
            urwid.Divider(),
        ]

    def _generate_summaries(self):
        fixed_stats = []
        for summary in self.visible_summaries.values():
            fixed_stats += summary.get_text_item_list()
            fixed_stats += [urwid.Text("")]

        # return fixed_stats pile widget
        return urwid.Pile(fixed_stats)

    def show_graphs(self):
        """Show a pile of the graph selected for display"""
        self.graph_place_holder.original_widget = urwid.Pile(
            list(self.visible_graphs.values())
        )

    def main_window(self):
        # initiating the graphs
        self.graphs = OrderedDict()
        self.summaries = OrderedDict()

        for source in self.controller.sources:
            source_name = source.get_source_name()
            color_pallet = source.get_pallet()
            alert_pallet = source.get_alert_pallet()
            self.graphs[source_name] = BarGraphVector(
                source,
                color_pallet,
                len(source.get_sensor_list()),
                self.graphs_menu.active_sensors[source_name],
                alert_colors=alert_pallet,
            )
            if self.controller.script_hooks_enabled:
                source.add_edge_hook(
                    self.controller.script_loader.load_script(
                        source.__class__.__name__, HOOK_INTERVAL
                    )
                )  # Invoke threshold script every 30s

            self.summaries[source_name] = SummaryTextList(
                self.graphs[source_name].source,
                self.summary_menu.active_sensors[source_name],
            )

        # Check if source is available and has selected sensors
        # Combine availability check and sensor selection in one pass
        self.visible_graphs = OrderedDict(
            (key, val)
            for key, val in self.graphs.items()
            if val.get_is_available() and any(self.graphs_menu.active_sensors[key])
        )

        self.visible_summaries = OrderedDict(
            (key, val) for key, val in self.summaries.items() if val.get_is_available()
        )

        cpu_stats = self._generate_cpu_stats()
        graph_controls = self._generate_graph_controls()
        summaries = self._generate_summaries()

        cpu_policy = [
            urwid.Text(("bold text", "Governor"), align="center"),
            self.governor_view,
            urwid.Text(""),
            urwid.Text(("bold text", "Energy Pref"), align="center"),
            self.epp_view,
            urwid.Divider(),
        ]
        text_col = ViListBox(
            urwid.SimpleListWalker(
                cpu_stats + cpu_policy + graph_controls + [summaries]
            )
        )

        vline_char = "│" if self.controller.smooth_graph_mode else "|"
        self.vline.original_widget = urwid.AttrMap(urwid.SolidFill(vline_char), "line")
        widget = urwid.Columns(
            [
                ("fixed", 20, text_col),
                ("fixed", 1, self.vline),
                ("weight", 2, self.graph_place_holder),
            ],
            dividechars=0,
            focus_column=0,
        )

        widget = urwid.Padding(widget, ("fixed left", 1), ("fixed right", 1))
        self.main_window_w = widget

        base = self.main_window_w.base_widget[0].body  # pyright: ignore[reportIndexIssue]
        self.summary_widget_index = len(base) - 1
        logging.debug("Pile index: %s", self.summary_widget_index)

        return self.main_window_w


class GraphController:
    """
    The GraphController holds the state of the graph, this includes the current
    * Operation mode (stress/no-stress)
    * Current selected graphs for display,
    * The state of the radio and selector buttons
    * The current graphs refresh rate

    The controller is generated once, and is updated according to inputs

    GraphController and GraphView are closely intertwined, there is a reference
    to each in the other.
    This is not perfect, but changes in the View reflect on the graph state and
    visa versa
    """

    def _load_config(self, t_thresh):
        """
        Uses configurations defined by user to configure sources for display.
        This should be the only place where sources are initiated

        This returns a list of sources after configurations are applied
        """
        # Load and configure user config dir when controller starts
        if not user_config_dir_exists():
            user_config_dir = make_user_config_dir()
        else:
            user_config_dir = get_user_config_dir()

        if user_config_dir is None:
            logging.warning(
                "Failed to find or create scripts directory,\
                             proceeding without scripting support"
            )
            self.script_hooks_enabled = False
        else:
            self.script_loader = ScriptHookLoader(user_config_dir)

        # Use user config file if one was saved before
        self.conf: configparser.ConfigParser | None = None
        if user_config_file_exists():
            self.conf = configparser.ConfigParser(delimiters="=")
            self.conf.read(get_user_config_file())
            # Configs saved before the section name typo fix (up to 1.1.4)
            # used [GraphControll]. Merge its raw options into [GraphControl]
            # so settings survive upgrades; values already present in
            # [GraphControl] take precedence.
            if self.conf.has_section("GraphControll"):
                if not self.conf.has_section("GraphControl"):
                    self.conf.add_section("GraphControl")
                for option, value in self.conf.items("GraphControll", raw=True):
                    if not self.conf.has_option("GraphControl", option):
                        self.conf.set("GraphControl", option, value)
        else:
            logging.debug("Config file not found")

        # Load settings from config if available
        if self.conf is not None:
            try:
                self.refresh_rate = str(self.conf.getfloat("GraphControl", "refresh"))
                logging.debug("User refresh rate: %s", self.refresh_rate)
            except (
                ValueError,
                configparser.NoOptionError,
                configparser.NoSectionError,
            ):
                logging.debug("No refresh rate configured")

            try:
                if self.conf.getboolean("GraphControl", "UTF8"):
                    self.smooth_graph_mode = True
                else:
                    logging.debug(
                        "UTF8 selected as %s", self.conf.get("GraphControl", "UTF8")
                    )
            except (
                ValueError,
                configparser.NoOptionError,
                configparser.NoSectionError,
            ):
                logging.debug("No user config for utf8")

            if t_thresh is None:
                try:
                    self.temp_thresh = self.conf.get("GraphControl", "TTHRESH")
                    logging.debug("Temperature threshold set to %s", self.temp_thresh)
                except (
                    ValueError,
                    configparser.NoOptionError,
                    configparser.NoSectionError,
                ):
                    logging.debug("No user config for temp threshold")

            try:
                self.stress_strategy = self.conf.get("GraphControl", "strategy")
                logging.debug(
                    "Built-in stress strategy set to %s", self.stress_strategy
                )
            except (
                ValueError,
                configparser.NoOptionError,
                configparser.NoSectionError,
            ):
                logging.debug("No user config for stress strategy")

            try:
                self.stress_workers = self.conf.get("GraphControl", "workers")
                logging.debug("Built-in stress workers set to %s", self.stress_workers)
            except (
                ValueError,
                configparser.NoOptionError,
                configparser.NoSectionError,
            ):
                logging.debug("No user config for stress workers")

        if t_thresh is not None:
            self.temp_thresh = t_thresh

        # This should be the only place where sources are configured
        possible_sources = [
            TempSource(self.temp_thresh),
            FreqSource(),
            UtilSource(),
            RaplPowerSource(),
            FanSource(),
        ]

        # Load sensors config if available
        sources = [
            x.get_source_name() for x in possible_sources if x.get_is_available()
        ]
        if self.conf is not None:
            for source in sources:
                try:
                    for option_name, option_value in self.conf.items(
                        source + ",Graphs"
                    ):
                        self.graphs_default_conf[source][option_name] = str_to_bool(
                            option_value
                        )
                    for option_name, option_value in self.conf.items(
                        source + ",Summaries"
                    ):
                        self.summary_default_conf[source][option_name] = str_to_bool(
                            option_value
                        )
                except (
                    ValueError,
                    configparser.NoOptionError,
                    configparser.NoSectionError,
                ):
                    logging.debug("Error reading sensors config")

        return possible_sources

    def _config_stress(self):
        """Configures the possible stress processes and modes"""
        # Configure stress_process
        self.stress_exe = None
        stress_installed = False
        self.stress_exe = which("stress")
        if self.stress_exe:
            stress_installed = True
        else:
            self.stress_exe = which("stress-ng")
            if self.stress_exe:
                stress_installed = True

        return StressController(stress_installed)

    def __init__(self, args):
        self.conf = None
        self.script_hooks_enabled = True
        self.script_loader = None

        self.refresh_rate = "2.0"

        self.smooth_graph_mode = False

        self.summary_default_conf = defaultdict(dict)
        self.graphs_default_conf = defaultdict(dict)

        self.temp_thresh = None

        # Built-in stresser settings, restored from config if present
        self.stress_strategy = None
        self.stress_workers = None

        possible_sources = self._load_config(args.t_thresh)
        if args.refresh_rate is not None:
            self.refresh_rate = args.refresh_rate

        # Needed for use in view
        self.args = args

        self.stress_controller = self._config_stress()

        self.powerprofilesctl_exe = which("powerprofilesctl")

        self.handle_mouse = not args.no_mouse

        self.stress_start_time = 0

        # construct sources
        self.sources = [s for s in possible_sources if s.get_is_available()]

        # The view has a reference to the controller and visa versa
        self.view = GraphView(self)

        # Update csv file to save
        self.csv_file = None
        self.save_csv = args.csv
        if args.csv_file is not None:
            self.csv_file = args.csv_file
            logging.info("Printing output to csv %s", self.csv_file)
        elif args.csv_file is None and args.csv:
            self.csv_file = DEFAULT_CSV_FILE
        # Debug counter
        self.debug_run_counter = 0

    def set_mode(self, mode):
        """Allow our view to set the mode."""
        self.stress_controller.set_mode(mode)
        self.update_stress_mode()

    def main(self):
        """Starts the main loop and graph animation"""
        loop = MainLoop(
            self.view,
            DEFAULT_PALETTE,
            handle_mouse=self.handle_mouse,
            # screen=urwid.curses_display.Screen()
        )
        self.view.show_graphs()
        self.animate_graph(loop)
        try:
            loop.run()
        except ZeroDivisionError as err:
            # In case of Zero division, we want an error to return, and
            # get a clue where this happens
            logging.debug("Some stat caused divide by zero exception. Exiting")
            logging.error(err, exc_info=True)
            print(ERROR_MESSAGE)
        except AttributeError as err:
            # In this case we restart the loop, to address bug #50, where
            # urwid crashes on multiple presses on 'esc'
            logging.debug("Catch attribute Error in urwid and restart")
            logging.debug(err, exc_info=True)
            self.main()
        except psutil.NoSuchProcess as err:
            # This might happen if the stress process is not found, in this
            # case, we want to know why
            logging.error("No such process error")
            logging.error(err, exc_info=True)
            print(ERROR_MESSAGE)

    def update_stress_mode(self):
        """Updates stress mode according to radio buttons state"""

        self.stress_controller.kill_stress_process()

        # Start a new clock upon starting a new stress test
        self.view.clock_view.set_text(ZERO_TIME)
        self.stress_start_time = timeit.default_timer()

        if self.stress_controller.get_current_mode() == "s-tui stress":
            num_workers = self.view.builtin_stress_menu.get_num_workers()
            strategy = self.view.builtin_stress_menu.get_strategy()
            self.stress_controller.start_builtin_stress(num_workers, strategy)

        elif self.stress_controller.get_current_mode() == "Stress (ext)":
            stress_cmd = self.view.stress_menu.get_stress_cmd()
            self.stress_controller.start_stress(stress_cmd)

    def save_settings(self):
        """Save the current configuration to a user config file"""
        # Build source lookup dict once for O(1) access
        sources_by_name = {s.get_source_name(): s for s in self.sources}

        def _save_displayed_setting(conf, submenu):
            items = []
            if submenu == "Graphs":
                items = self.view.graphs_menu.active_sensors.items()
            elif submenu == "Summaries":
                items = self.view.summary_menu.active_sensors.items()

            for source, visible_sensors in items:
                section = source + "," + submenu
                conf.add_section(section)

                logging.debug("Saving settings for %s", source)
                logging.debug("Visible sensors %s", visible_sensors)
                curr_sensor = sources_by_name.get(source)
                if curr_sensor is None:
                    continue
                sensor_list = curr_sensor.get_sensor_list()
                for sensor_id, sensor in enumerate(sensor_list):
                    try:
                        conf.set(section, sensor, str(visible_sensors[sensor_id]))
                    except IndexError:
                        conf.set(section, sensor, str(True))

        if not user_config_dir_exists():
            make_user_config_dir()

        conf = configparser.ConfigParser(delimiters="=")
        config_file = get_user_config_file()
        with open(config_file, "w") as cfgfile:
            conf.add_section("GraphControl")
            # Save the configured refresh rete
            conf.set("GraphControl", "refresh", str(self.refresh_rate))
            # Save the configured UTF8 setting
            conf.set("GraphControl", "UTF8", str(self.smooth_graph_mode))
            # Save the configured t_thresh
            if self.temp_thresh:
                conf.set("GraphControl", "TTHRESH", str(self.temp_thresh))
            # Save the selected built-in stresser strategy and worker count
            conf.set(
                "GraphControl",
                "strategy",
                self.view.builtin_stress_menu.get_strategy(),
            )
            conf.set(
                "GraphControl",
                "workers",
                str(self.view.builtin_stress_menu.get_num_workers()),
            )

            _save_displayed_setting(conf, "Graphs")
            _save_displayed_setting(conf, "Summaries")
            conf.write(cfgfile)

    def exit_program(self):
        """Kill all stress operations upon exit"""
        self.stress_controller.kill_stress_process()
        raise urwid.ExitMainLoop()

    def animate_graph(self, loop, user_data=None):
        """
        Update the graph and schedule the next update
        This is where the magic happens
        """
        self.view.update_displayed_information()

        # Save to CSV if configured
        if (self.save_csv or self.csv_file is not None) and self.csv_file is not None:
            output_to_csv(self.view.summaries, self.csv_file)

        # Set next update
        self.animate_alarm = loop.set_alarm_in(
            float(self.refresh_rate), self.animate_graph
        )

        if self.args.debug_run:
            # refresh rate is a string in float format
            self.debug_run_counter += int(float(self.refresh_rate))
            if self.debug_run_counter >= 8:
                self.exit_program()


def main():
    args = get_args()
    # Print version and exit
    if args.version:
        print(VERSION_MESSAGE)
        sys.exit(0)

    # Setup logging util
    log_file = DEFAULT_LOG_FILE
    if args.debug_run:
        args.debug = True

    log_formatter = logging.Formatter(
        "%(asctime)s [%(funcName)s()] [%(levelname)-5.5s]  %(message)s"
    )
    root_logger = logging.getLogger()

    if args.debug or args.debug_file is not None:
        level = logging.DEBUG
        if args.debug_file is not None:
            log_file = args.debug_file
        file_handler = logging.FileHandler(log_file)
        file_handler.setFormatter(log_formatter)
        root_logger.addHandler(file_handler)
    else:
        level = logging.ERROR
    root_logger.setLevel(level)

    if args.terminal or args.json:
        logging.info("Printing single line to terminal")
        sources = [
            FreqSource(),
            TempSource(),
            UtilSource(),
            RaplPowerSource(),
            FanSource(),
        ]
        if args.terminal:
            output_to_terminal(sources)
        elif args.json:
            output_to_json(sources)

    global graph_controller
    graph_controller = GraphController(args)
    atexit.register(graph_controller.stress_controller.kill_stress_process)
    graph_controller.main()


def get_args():
    parser = argparse.ArgumentParser(
        description=HELP_MESSAGE, formatter_class=argparse.RawTextHelpFormatter
    )

    parser.add_argument(
        "-d",
        "--debug",
        default=False,
        action="store_true",
        help="Output debug log to _s-tui.log",
    )
    parser.add_argument(
        "--debug-file",
        default=None,
        help="Use a custom debug file. Default: " + "_s-tui.log",
    )
    # This is mainly to be used for testing purposes
    parser.add_argument(
        "-dr",
        "--debug_run",
        default=False,
        action="store_true",
        help="Run for 5 seconds and quit",
    )
    parser.add_argument(
        "-c", "--csv", action="store_true", default=False, help="Save stats to csv file"
    )
    parser.add_argument(
        "--csv-file",
        default=None,
        help="Use a custom CSV file. Default: " + "s-tui_log_<TIME>.csv",
    )
    parser.add_argument(
        "-t",
        "--terminal",
        action="store_true",
        default=False,
        help="Display a single line of stats without tui",
    )
    parser.add_argument(
        "-j",
        "--json",
        action="store_true",
        default=False,
        help="Display a single line of stats in JSON format",
    )
    parser.add_argument(
        "-nm",
        "--no-mouse",
        action="store_true",
        default=False,
        help="Disable Mouse for TTY systems",
    )
    parser.add_argument(
        "-v", "--version", default=False, action="store_true", help="Display version"
    )
    parser.add_argument(
        "-tt",
        "--t_thresh",
        default=None,
        help="High Temperature threshold. Default: 80",
    )
    parser.add_argument(
        "-r",
        "--refresh-rate",
        dest="refresh_rate",
        default=None,
        help="Refresh rate in seconds. Overrides saved settings. Default: 2.0",
    )
    args = parser.parse_args()
    return args


if __name__ == "__main__":
    main()
