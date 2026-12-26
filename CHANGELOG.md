# Changelog

This project follows [Semantic Versioning](https://semver.org/).

## [2.1.0-beta.3] - 2026-12-26

Fixes from testing with awkward roast curves, failing sensors and bad recipes.

### Safety
- SR700 and SR900: when a recipe step could not be carried out, the roaster went
  on heating with nothing left to end the roast. It now cools. This bug was also
  in 2.0.0 and in the original project.
- SR900: the roast stops when the bean probe does not follow the heat, for
  example because it is unplugged. The heater used to stay fully on.
- An unexpected error no longer closes the app during a roast.

### Changed
- Recipes are checked when they are opened. Unusable ones are refused with an
  explanation.
- SR900 heat control overshoots less in simulation.
- The graph ignores impossible readings and spikes of up to two seconds.
- The About window and Roaster menu say that SR900 support is in beta.

## [2.1.0-beta.2] - 2026-12-26

### Changed
- Python 3.10 or newer is required. On macOS, 2.1.0-beta.1 could not be
  installed with Python 3.9 because of a Bluetooth dependency.

## [2.1.0-beta.1] - 2026-12-26

Beta because SR900 support has only been tested against a simulated roaster.

### Added
- FreshRoast SR900 support over Bluetooth, selected in the new Roaster menu or
  with `OPENROAST_ROASTER=sr900`. The protocol is derived from Artisan, so
  `openroast/sr900.py` and `openroast/sr900_sim.py` are licensed under the
  AGPL v3 or later.
- Simulated SR900 (`OPENROAST_MOCK=1`) and tests for the driver.

### Fixed
- The rate-of-rise axis label was cut off when values were negative.

## [2.0.0] - 2026-12-26

First release of Seth's Openroast, forked from
[Roastero/Openroast](https://github.com/Roastero/Openroast) after 1.2.1.

### Changed (breaking)
- Qt 5 is replaced by Qt 6: PyQt6 by default, PySide6 with `OPENROAST_QT=pyside6`.
- Python 3.9 or newer and matplotlib 3.8 or newer are required.
- Graph CSV export has two more columns: `Seconds,Temperature,Smoothed,RoR`.
  `Temperature` is still the raw reading.

### Added
- Rate-of-rise (RoR) curve on the roast graph, and spike filtering of the
  plotted temperature. Inspired by Artisan; no Artisan code is included.
- Docker image that serves the app to a web browser.
- `OPENROAST_MOCK=1` runs against a simulated roaster.

### Fixed
- Crash at startup with current PyQt, matplotlib and Python on macOS.
- Asset loading on Linux no longer needs `pkg_resources`.
- The simulated roaster matches the current `freshroastsr700` interface.
- Default recipes are installed when the user folder exists but is empty.

### Performance
- The graph no longer redraws every second while no roast is running.

### Known issues
- The Windows and macOS installer scripts have not been updated for Qt 6.
