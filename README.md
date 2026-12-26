# The Stress Terminal UI: s-tui

[![PyPI version](https://badge.fury.io/py/s-tui.svg)](https://badge.fury.io/py/s-tui)
[![Downloads](https://pepy.tech/badge/s-tui/month)](https://pepy.tech/project/s-tui)

![](https://github.com/amanusk/s-tui/blob/master/ScreenShots/s-tui-logo-small.png?raw=true)

Stress-Terminal UI, s-tui, monitors CPU temperature, frequency, power and utilization in a graphical way from the terminal.

## Screenshot

![](https://github.com/amanusk/s-tui/blob/master/ScreenShots/s-tui-1.0.gif?raw=true)

# Table of Contents

- [The Stress Terminal UI: s-tui](#the-stress-terminal-ui-s-tui)
  - [Screenshot](#screenshot)
  - [What it does](#what-it-does)
  - [Usage](#usage)
  - [Simple installation](#simple-installation)
    - [pip (x86 + ARM)](#pip-x86--arm)
  - [More installation methods](#more-installation-methods)
    - [Ubuntu (18.10 and newer)](#ubuntu-1810-and-newer)
    - [Ubuntu (18.04, 16.04)](#ubuntu-1804-1604)
    - [Debian (10 and newer)](#debian-10-and-newer)
    - [Arch Linux, Manjaro](#arch-linux-manjaro)
    - [OpenSUSE](#opensuse)
    - [Fedora](#fedora)
  - [Options](#options)
  - [Power readings](#power-readings)
  - [Throttle Indicators](#throttle-indicators)
  - [Dependencies](#dependencies)
  - [Configuration](#configuration)
    - [Saving a configuration](#saving-a-configuration)
    - [Adding threshold scripts](#adding-threshold-scripts)
  - [Run from source code](#run-from-source-code)
  - [Compatibility](#compatibility)
  - [FAQ](#faq)
  - [Development](#development)
  - [Contributing](#contributing)

## What it does

- Monitoring your CPU temperature/utilization/frequency/power
- Shows performance dips caused by thermal throttling
- Requires no X-server
- Built-in CPU stress test (zero dependencies, works out of the box)
- Optional integration with external stress tools (stress/stress-ng)

## Usage

```
s-tui
```

## Simple installation

### pip (x86 + ARM)

The most up to date version of s-tui is available with pip.

Install with:

```
pip install s-tui --user
```

(This usually creates an executable in ~/.local/bin/ dir. Make sure it is in your PATH)

To install as root

```
sudo pip install s-tui
```

You might need to install `python-dev` first

Installation in an isolated environment with [pipx](https://github.com/pypa/pipx):

```
pipx install s-tui
```

## More installation methods

### Ubuntu (18.10 and newer)

```
sudo apt install s-tui
```

### Ubuntu (18.04, 16.04)

A PPA is available but is not up to date

```
sudo add-apt-repository ppa:amanusk/python-s-tui
sudo apt-get update
sudo apt-get install python3-s-tui
```

### Debian (10 and newer)

```
sudo apt install s-tui
```

### Arch Linux, Manjaro

`s-tui` is in the Arch repository:

```
sudo pacman -S s-tui
```

`s-tui-git` follows the master branch, maintained by [@MauroMombelli](https://github.com/MauroMombelli)

Install it with:
`yay -S s-tui-git`

### OpenSUSE

```
sudo zypper install s-tui
```

### Fedora

`s-tui` is in the Fedora [repository](https://src.fedoraproject.org/rpms/s-tui):

```
sudo dnf install s-tui
```

## Options

```
TUI interface:

The side bar houses the controls for the displayed graphs.
At the bottom, all sensors reading are presented in text form.

* Use the arrow keys or 'hjkl' to navigate the side bar
* Toggle between stressed and regular operation using the radio buttons in 'Modes'.
* If you wish to alternate stress defaults, you can do it in <Stress options>
* Select graphs to display in the <Graphs> menu
* Select summaries to display in the <Summaries> menu
* Change time between updates using the 'Refresh' field
* Use the <Reset> button to reset graphs and statistics
* If your system supports it, you can use the UTF-8 button to get a smoother graph
* Save your current configuration with the <Save Settings> button
* Press 'q' or the <Quit> button to quit

* Run `s-tui --help` to get this message and additional cli options

options:
  -h, --help            show this help message and exit
  -d, --debug           Output debug log to _s-tui.log
  --debug-file DEBUG_FILE
                        Use a custom debug file. Default: _s-tui.log
  -dr, --debug_run      Run for 5 seconds and quit
  -c, --csv             Save stats to csv file
  --csv-file CSV_FILE   Use a custom CSV file. Default: s-tui_log_<TIME>.csv
  -t, --terminal        Display a single line of stats without tui
  -j, --json            Display a single line of stats in JSON format
  -nm, --no-mouse       Disable Mouse for TTY systems
  -v, --version         Display version
  -tt T_THRESH, --t_thresh T_THRESH
                        High Temperature threshold. Default: 80
  -r REFRESH_RATE, --refresh-rate REFRESH_RATE
                        Refresh rate in seconds. Overrides saved settings. Default: 2.0
```

## Power readings

The Power section displays watts (W), calculated from the change in energy
between readings divided by the elapsed time. The available domains depend on
your processor, kernel driver and access to its energy counters.

Typical Intel RAPL labels are:

| Label | What it measures |
| ----- | ---------------- |
| `package-0,0` | The reported power of CPU package 0. |
| `core,0` | The core power domain of a package, not just CPU core 0. |
| `uncore,0` | A non-core power domain (often integrated graphics, depending on the processor). |
| `dram,0` | The memory power domain, on CPUs that expose it. |
| `psys,0` | Platform-level power; its coverage depends on the system and is not a wall-outlet measurement. |

The number before the comma in `package-0,0` comes from the driver. The suffix
`,0` is s-tui's zero-based occurrence index for a given sensor name: a second
sensor also named `core` becomes `core,1`. It is not a core or socket ID.

You can inspect the actual names of the RAPL domains exposed on a Linux system
with this read-only command:

```sh
for zone in /sys/class/powercap/intel-rapl:*/name; do
    [ -r "$zone" ] && printf '%s: %s\n' "${zone%/name}" "$(cat "$zone")"
done
```

See the [Linux powercap documentation](https://www.kernel.org/doc/html/latest/power/powercap/powercap.html)
for how the zones relate to each other. Some domains overlap (a package can
include its core domain), so adding every displayed value is not a reliable
way to calculate total system power. AMD energy sensors can use different
names, such as `Esocket0`, `Ecore0`, `Package 1` or `Core 1`, depending on the
reader used.

## Throttle Indicators

When CPU throttling is detected, s-tui changes the frequency graph and summary text color and appends a reason label. Labels may be combined with `/` (e.g. `T/W`).

**Intel, with root + `msr` module** (detailed per-core reasons via `IA32_THERM_STATUS`):

| Label | Meaning                                               |
| ----- | ----------------------------------------------------- |
| `T`   | Thermal — core temperature exceeded TjMax             |
| `H`   | PROCHOT — external thermal signal (VRM, GPU, battery) |
| `C`   | Critical — near emergency shutdown temperature        |
| `W`   | Power limit — PL1/PL2 watt budget exceeded            |
| `A`   | Current limit — electrical current (amps) limit hit   |
| `X`   | Cross-domain — throttled by another domain (e.g. GPU) |

**AMD, with root + `msr` module** (per-core P-state cap via `PStateCurLim`):

| Label | Meaning                                                     |
| ----- | ----------------------------------------------------------- |
| `Pc`  | P-state cap — the SMU has barred the core from its top P-state |

AMD exposes no equivalent of Intel's reason breakdown through MSRs. The
thermal/power/current limits themselves (PPT, TDC, EDC, THM, STAPM) live in the
SMU power-management table, which needs an out-of-tree kernel module to reach,
so `PStateCurLim` is what remains: it indicates that a cap is in force, not why.
It behaves as a severity threshold rather than a reason code — the same chip
pinned at the same temperature was observed showing `Pc` under a load heavy
enough to drive it below its rated base clock, and nothing under a lighter one.
Expect it to stay clear on a well-cooled part that is boost-limited but never
forced that far down.

**Without root** (sysfs fallback, thermal only):

| Label | Meaning                                      |
| ----- | -------------------------------------------- |
| `Tc`  | Core thermal throttle                        |
| `Tp`  | Package thermal throttle (affects all cores) |

When a temperature sensor exceeds the `high` value defined by the sensor, or a user configured threshold (default 80°C), the sensor summary text and associated graph will change color to indicate this.

## Dependencies

s-tui includes a built-in CPU stress test that works out of the box with no extra dependencies. For better stress performance, install numpy:

```
pip install s-tui[stress]
```

or install numpy directly:

```
pip install numpy
```

When numpy is available, the built-in stresser uses repeated dense matrix multiplication (BLAS) for maximum thermal output. Without numpy, it falls back to hashlib SHA-256 hashing which still provides good CPU load.

For additional stress options (memory, I/O, sync workers), you can optionally install the external `stress` or `stress-ng` tool:

```
sudo apt-get install stress
```

## Configuration

s-tui is a self-contained application that can run out-of-the-box and doesn't need config files to drive its core features. However, additional features like running scripts when a certain threshold has been exceeded (e.g. CPU temperature) does necessitate creating a config directory. This directory will be made in `~/.config/s-tui` by default.

### Saving a configuration

Selecting \<Save Settings\> will save the current configuration to `~/.config/s-tui/s-tui.conf`. If you would like to restore defaults, simply remove the file.

### Adding threshold scripts

s-tui gives you the ability to run arbitrary shell scripts when a certain threshold is surpassed, like your CPU temperature. You can define this custom behaviour by adding a shell file to the directory `~/.config/s-tui/hooks.d` with one of the following names, depending on what threshold you're interested in reacting to:

- `tempsource.sh`: triggered when the CPU temperature threshold is exceeded

If s-tui finds a script in the hooks directory with the name of a source it supports, it will run that script every 30 seconds as long as the current value of the source remains above the threshold.

Note that at the moment only CPU temperature threshold hooks are supported.

## Run from source code

Start by cloning the repository

```
git clone https://github.com/amanusk/s-tui.git
cd s-tui
```

Install required dependencies as \[root\] or as (local user)

```
[sudo] pip install urwid (--user)
[sudo] pip install psutil (--user)
```

Install stress (optional)

```
sudo apt-get install stress
```

Run the .py file

```
python -m s_tui.s_tui
```

## Compatibility

s-tui uses [psutil](https://github.com/giampaolo/psutil) to probe hardware information. If your hardware is not supported, you might not see all the information.

s-tui uses [urwid](https://github.com/urwid/urwid) as a graphical engine. urwid only works with UNIX-like systems

- Power read is supported on Intel Core CPUs of the second generation and newer (Sandy Bridge)
  and on AMD Family 17h CPUs through the [amd_energy](https://www.kernel.org/doc/html/latest/hwmon/amd_energy.html) driver.
- s-tui tested to run on Raspberry-Pi 4,3,2,1

## FAQ

**Q**: How is this different from htop?  
**A**: s-tui is not a process monitor like htop. The purpose is to monitor your CPU statistics and have an option to test the system under heavy load. (Think AIDA64 stress test, not task manager).

**Q**: I am using the TTY with no X server and s-tui crashes on start  
**A**: By default, s-tui handles mouse inputs. This causes some systems to crash. Try running `s-tui --no-mouse`

**Q**: I am not seeing all the stats in the sidebar.  
**A**: The sidebar is scrollable, you can scroll down with `DOWN` or `j` or scroll to the bottom with `PG-DN` or `G`. You might consider also decreasing the size of the font that you use in your terminal.:)

## Development

Install dev dependencies:

```
pip install -e ".[test]"
pip install ruff==0.15.4 pyright==1.1.408
```

Set up pre-commit hooks (runs ruff + pyright automatically before each push):

```
pip install pre-commit
pre-commit install --hook-type pre-push
```

Run checks manually:

```
ruff check .          # lint
ruff format --check . # format check
pyright s_tui/        # type check
pytest                # tests
```

Auto-fix lint and formatting:

```
ruff check --fix .
ruff format .
```

## Contributing

New issues and Pull Requests are welcome :)

If you notice a bug, please report it as a new issue, using the provided template.

To open a Pull Request, please see [CONTRIBUTING](https://github.com/amanusk/s-tui/blob/master/CONTRIBUTING.md) for more information.
