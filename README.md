# Seth's Openroast

Control a FreshRoast home coffee roaster from your computer. Set temperature,
fan and time by hand, or run a recipe and watch the roast on a live graph.

![A recipe running on the simulated roaster](docs/images/roast.png)

This is a fork of [Roastero/Openroast](https://github.com/Roastero/Openroast),
updated for current systems. See the [changelog](CHANGELOG.md) for what changed.

## Features

- Holds a target temperature instead of just low, medium or high heat
- Create, edit, import and export multi-step recipes
- Live graph of temperature and rate of rise (RoR)
- Mark first crack and other events, see phase times and percentages
- Compare with an earlier roast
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
on Windows. The installer scripts in this repository are for Openroast 1.2 and
do not work with this version.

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

The tests run the SR900 driver against a simulated roaster and the SR700 driver
against a fake serial port, and try awkward roast curves, failing sensors and bad recipes. Versions follow
[Semantic Versioning](https://semver.org/).

## First roast with an SR700

Run it without beans first, at a low target such as 250 °F. Some SR700s ignore
"heat off" and climb far above the target. If yours does, turn on **Roaster >
SR700: cool between heat pulses** and try again without beans.

## Credits and license

Openroast was created by [Mark Spicer](https://markspicer.me) and
[Caleb Coffie](https://CalebCoffie.com), with many
[contributors](https://github.com/Roastero/Openroast/graphs/contributors). It is
licensed under the [GPL v3](LICENSE).

The font VT323 is under the SIL Open Font License, see
`openroast/static/fonts/pixel`.

The SR700 driver (`openroast/sr700.py`) is the
[freshroastsr700](https://github.com/Roastero/freshroastsr700) package by Mark
Spicer with changes, under the
[MIT license](openroast/static/License/LICENSE.MIT).

The SR900 driver and simulator (`openroast/sr900.py` and
`openroast/sr900_sim.py`) are derived from
[Artisan](https://github.com/artisan-roaster-scope/artisan) and are licensed
under the [AGPL v3 or later](openroast/static/License/LICENSE.AGPL).
