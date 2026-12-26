# Changelog

This project follows [Semantic Versioning](https://semver.org/).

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
