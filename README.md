# Seth's Openroast

Control a FreshRoast home coffee roaster from your computer. Set temperature,
fan and time by hand, or run a recipe and watch the roast on a live graph.

![A roast with example data](docs/images/roast.png)

This is a fork of [Roastero/Openroast](https://github.com/Roastero/Openroast),
updated for current systems. See the [changelog](CHANGELOG.md) for what changed.

## Features

- Holds a target temperature instead of just low, medium or high heat
- Create, edit, import and export multi-step recipes
- Live graph of temperature and rate of rise (RoR)
- Mark first crack and other events, see phase times and percentages
- Compare with an earlier roast, also one from Artisan (`.alog`)
- Alarms, roast notes, a roast log and a list of your beans
- Projected rest of the roast on the graph, with a score of how close it was
- Suggested recipe for a bean and a degree of roast (SR700)
- Watch and cool from an iPhone or Android phone
- Second thermometer of your own on a USB port
- Turning 3D view of the last four roasts of the same recipe, and 3D pages for any
  browser in `Documents/Openroast/Roasts in 3D`
- Every roast is saved, and the graph can be saved as an image or CSV
- Simulated roaster, so you can try it without hardware

## Supported roasters

| Roaster | Connection | Status |
|---|---|---|
| FreshRoast SR700 | USB | Supported by the original project; this fork has only been run with a simulated one |
| FreshRoast SR900 | Bluetooth | **Beta**, not yet tested on a real roaster |

Choose yours in the **Roaster** menu, then restart Openroast.

> [!WARNING]
> This software controls a heater. Never leave a roast unattended.

## Install

### Package

For Macs with Apple silicon and for Linux (x86_64), download the package from the
[releases](https://github.com/buzzcauldron/seths-openroast/releases). It needs no
Python, looks for new versions when it starts, and installs them if you agree.
Turn that off in the Help menu.

macOS blocks the first start, because the app is not signed with a paid Apple
certificate: open it once, then choose **System Settings > Privacy & Security >
Open Anyway**. Keep it in the Applications folder.

There is no package for Windows. The SR700 driver does not start there yet.

### With Python

You need Python 3.10 or newer. The one that comes with macOS is too old.

```sh
git clone https://github.com/buzzcauldron/seths-openroast.git
cd seths-openroast
python3 -m venv venv
venv/bin/pip install .
venv/bin/openroast
```

To try it without a roaster:

```sh
OPENROAST_MOCK=1 venv/bin/openroast
```

This fork has been run on macOS and, in Docker, on Linux. It has not been tested
on Windows. `build_mac.sh`, `build_win.ps1` and `build_tools` are for Openroast
1.2 and do not work with this version.

**SR700 on a Mac:** macOS has no driver for its USB chip (CH341, `1A86:5523`). When
the roaster is plugged in, Openroast offers to get the one from the chip's maker,
[WCH](https://github.com/WCHSoftGroup/ch34xser_macos), checks its signature and
opens it. Click **Install** there, then allow it in System Settings.

**SR700 on Linux:** allow access to the USB port once, then plug the roaster in
again:

```sh
sudo cp 99-openroast.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
```

## Run it in Docker

Docker runs Openroast in your browser:

```sh
OPENROAST_MOCK=1 docker compose up -d --build
```

Open <http://localhost:6080/vnc.html?autoconnect=1&resize=scale>. The page has no
password and can only be reached from the same computer. Recipes and saved files
are kept in a Docker volume.

A real roaster in Docker works only with an SR700 on a Linux host, and is
untested. Plug it in first:

```sh
docker compose -f compose.yaml -f compose.hardware.yaml up -d --build
```

On macOS and Windows, or with an SR900, install Openroast as described above.

## Using an SR900

**Make your first run without beans, and stay next to the roaster.** The
temperature control has not been tuned on a real SR900 and may overshoot.

- **Bluetooth:** macOS asks for permission the first time. Allow it.
- **Bean probe:** it has to be in place, because it controls the heat. Openroast
  stops the roast if the reading does not move while the air gets hot, but it
  cannot notice a probe that moves and reads too low.
- **Voltage:** connecting sets the roaster to 113–118 V. Change this with the
  setting below if your supply differs.
- **Time limit:** the roaster ends every roast after 15 minutes and starts cooling.
- **Lost connection:** the roaster keeps heating at its last level until Openroast
  reconnects or the 15 minutes are over. Use the controls on the roaster.
- **Cooling:** the roaster runs its own fan speed.
- **Recipes:** those made for the SR700 need adjusting.

## Settings

Set these as environment variables.

| Variable | Values | Default |
|---|---|---|
| `OPENROAST_ROASTER` | `sr700`, `sr900` | the choice in the Roaster menu |
| `OPENROAST_MOCK` | `1` for a simulated roaster | `0` |
| `OPENROAST_SR900_VOLTAGE` | `0` below 113 V, `1` 113–118 V, `2` above 118 V | `1` |
| `OPENROAST_SR900_HIGH_ALTITUDE` | `1` above 3000 ft | `0` |
| `OPENROAST_QT` | `pyqt6`, `pyside6` (install with `pip install ".[pyside6]"`) | `pyqt6` |

For Docker, `OPENROAST_PORT` (default `6080`) and `SCREEN_SIZE` (default
`1280x720`) set the port and window size.

## Development

```sh
venv/bin/python -m unittest discover tests
```

Packages are built by `packaging/build.sh`. Pushing a tag such as `v2.1.0-beta.5`
tests and builds them on GitHub and makes a draft release; the app offers it
once you publish the draft.

The tests run the SR900 driver against a simulated roaster and the SR700 driver
against a fake serial port, and try awkward roast curves, failing sensors and bad recipes. Versions follow
[Semantic Versioning](https://semver.org/).

## First roast with an SR700

Run it without beans first, at a low target such as 250 °F. Some SR700s ignore
"heat off" and climb far above the target. If yours does, turn on **Roaster >
SR700: cool between heat pulses** and try again without beans.

## Suggested roasts

**Suggest a Roast**, in the Recipes tab and the Roast menu, makes a recipe from the name of a bean and a degree
of roast. The same recipes, one per origin, are under **Recipes > Starting
Points**. They are places to begin, not tested profiles: how fast each kind of
coffee is roasted comes from [measured roasts](docs/roast-curves.md), the temperatures
from [published SR700 roasts](https://github.com/philstyle/roast_log), where the
built-in sensor read about 427 °F at first crack, and yours can differ. Mark
first crack in two or more roasts and the suggestions move to your roaster.

The bean of a roast is the title of its recipe up to the last comma: `Peru Chirinos,
City+` is the bean `Peru Chirinos`. Another one can be typed in the notes.

macOS stays awake during a roast as long as the lid is open. On Linux, turn
automatic sleep off before you roast.

Enter the weight of the green coffee next to **+0:30**. The fan of the recipe is
then one step stronger for each ounce more than the recipe was made for (4 oz unless
it says so), and weaker for less. That is a rule of thumb: watch that all beans move.
With an extension tube, choose **Extension Tube on the SR700** in the Roaster menu.

During a roast the **space bar** cools, while Openroast is the front window and no
dialog is open.

To cool a set time after first crack, whenever that comes, add an alarm: `1C START`,
`2:15`, `COOL`. The recipe then does not end before it. Press **1C START** at the
first cracks; without the mark the recipe ends as planned.

**MANUAL** lets you set the heat (0 to 8) and the fan yourself, and the recipe waits.
Press it again to go on with the recipe from the present temperature. It cools when
the time is up; +0:30 adds more. On the SR700 the heat goes off at 520 °F.

For a bean you do not know, choose **First guess**. It climbs until you press
**1C START** at the first cracks, plans the rest from there, and saves the roast as
a recipe. Without a mark it cools after 500 °F.

For beans from a shop, open the bean's page in your browser, select all, copy, and
press **Paste a Bean Page or Link**: it picks out the origin, process and
recommended roast. A copied link gives only the name. Check what it found. The suggestion window is for the SR700 only.

## Phone

**Roast > Phone View** shows a code to scan. The phone has to be in the same
network. The page is not encrypted, and anyone with its address can watch and
press COOL, so use it at home only. It has not been tried on a real phone yet.

## Second thermometer

A probe of your own can be shown next to the built-in sensor. Openroast reads any
USB serial board that sends one temperature per line at 115200 baud, or a TC4
board. `arduino/thermometer` has a sketch for an Arduino with a MAX6675 or
MAX31855, or with two of them for a probe in the beans and one in the air; it has
not been tried on a board yet.

Plug it in and choose the port, the unit, and where the probe is under **Roaster >
Second Thermometer**. A probe in the beans becomes the BEANS curve, with the
rate of rise and the alarms, and the built-in sensor becomes AIR, unless a second
probe is there for that.

The second thermometer never controls the heat. Recipe targets still refer to the
built-in sensor, so the two will not agree.

## Credits and license

Openroast was created by [Mark Spicer](https://markspicer.me) and
[Caleb Coffie](https://CalebCoffie.com), with many
[contributors](https://github.com/Roastero/Openroast/graphs/contributors). It is
licensed under the [GPL v3](LICENSE).

The font, cut from Inconsolata, is under the SIL Open Font License, see
`openroast/static/fonts/mono`.

The SR700 driver (`openroast/sr700.py`) is the
[freshroastsr700](https://github.com/Roastero/freshroastsr700) package by Mark
Spicer with changes, under the
[MIT license](openroast/static/License/LICENSE.MIT).

The SR900 driver and simulator (`openroast/sr900.py` and
`openroast/sr900_sim.py`) are derived from
[Artisan](https://github.com/artisan-roaster-scope/artisan) and are licensed
under the [AGPL v3 or later](openroast/static/License/LICENSE.AGPL).
