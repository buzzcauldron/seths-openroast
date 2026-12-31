# Changelog

This project follows [Semantic Versioning](https://semver.org/).

## [Unreleased] - branch pi

### Added
- A Raspberry Pi as roasting computer, see `pi/README.md`: the phone chooses the recipe,
  starts and marks, and a USB key at the roaster starts the heat and cools. Used for
  real roasts with an SR700.
- On the phone: recipes in a box for each bean, latest first or A-Z; grams or ounces and
  Celsius or Fahrenheit; the weights of the last roast; the chosen recipe stays until
  another is chosen, also when Openroast starts again.
- On the phone, where drying and first crack are expected and the curve of the beans,
  from the latest roast of the bean. For a new bean it is that of another one, at the
  same heat.
- On the phone, EXTEND when first crack is expected after the recipe cools. Without a tap
  it cools as planned.
- A recipe can say how long after first crack it cools (`coolAfterCrack`, in seconds),
  instead of the alarm. +0:30 after the mark adds to that.
- File > Save All Roasts for Artisan. Artisan reads them with File > Import > Artisan
  CSV: beans, air, the roaster's sensor, the recipe, heat, fan and the marks.
- A second probe, in the air, on the same Arduino or on one of its own (CS on pin
  10; that of the beans is on pin 9). The graph and the
  phone then have three curves with their names: BEANS, AIR and ROASTER, the sensor that
  controls the heat. AIR in the numbers is how much hotter it is than the beans, and in
  3D it is a line above their path.

### Changed
- The weight of the green coffee also changes how long a recipe takes, 10 % for an
  ounce (measured in two roasts), and a recipe learns its own value from its roasts. It
  can be entered during a roast. Temperatures stay. Less than the recipe was made for
  no longer makes the fan weaker: first crack came late and the probe read low.
- Suggested roasts and Starting Points follow one climb, measured on an SR700, at the
  speed of measured roasts of each kind of coffee, see `docs/roast-curves.md`. They
  end 75 to 130 seconds after first crack instead of 90 to 210.
- In 3D the latest roast is white. Of the earlier ones the beans are light brown, the
  air blue and the roaster's own sensor light red.
- 3D shows only roasts of the same bean, of all its recipes. The page of all roasts has
  a menu of beans.
- The beans are compared with the earlier roast of the nearest weight. In a small batch
  DRY END corrects for a probe that is not covered.

## [2.1.0-beta.7] - Unreleased

### Added
- **MANUAL**: set the heat (0 to 8) and the fan yourself. The recipe waits, and goes on
  from the present temperature when you press it again. It cools when the time is up,
  and the heat goes off above 520 °F (SR700) or 480 °F in the beans (SR900).
- Click **DRY / BROWN / DEV** under the graph to shade drying and browning, by your
  own marks.
- Click **HEAT** at the lower right to draw heat and fan along the bottom of the graph,
  from 0 to 9. The heat of a recipe is averaged over about 20 seconds.
- The space bar cools during a roast, while Openroast is the front window and no dialog
  is open.

### Changed
- With an alarm that cools up to 4:00 after 1C START, the end of the recipe waits for
  it. Without the mark the recipe ends as planned.

## [2.1.0-beta.6] - 2026-12-28

### Added
- Green coffee in ounces, next to +0:30. The fan of the recipe is one step stronger
  for each ounce more than the recipe was made for, and weaker for less. Heat and
  time stay. The weight goes into the roast notes.
- A warning before roasting more than 5 oz in an SR700, or 7 oz with **Extension
  Tube on the SR700** in the Roaster menu. The tube is noted with each roast.

### Changed
- First guess heats longer after first crack: 1:30 for City, 2:30 for City+, 3:00 for
  Full City and 3:30 for Full City+. Published SR700 roasts take about 3:10.

### Fixed
- The tests no longer use the roasts folder of the user.

## [2.1.0-beta.5] - 2026-12-28

### Safety
- COOL works after STOP on the SR700. The roaster ignored it, and the beans stayed
  hot.
- macOS stays awake during a roast. Closing the lid can still end that.

### Added
- The bean of a roast is taken from the title of the recipe, the part before the
  last comma. A bean typed in the notes stays.
- 3D shows the last four roasts of the same recipe. After each roast a page with
  them is saved in `Documents/Openroast/Roasts in 3D`, for any browser.

### Fixed
- SR700: a USB connection that drops while Openroast connects no longer keeps it from
  connecting until a restart.
- Openroast starts with PySide6 again (`OPENROAST_QT=pyside6`).

### Changed
- First crack for the suggestions is averaged over 20 seconds around the mark. The
  sensor swings by about 10 degrees.

## [2.1.0-beta.4] - 2026-12-28

Built and used, but not published as a release.

### Safety
- COOL ends the recipe and cools for three minutes, as in the first versions of
  Openroast. The recipe used to carry on, and its next step heated again.
- SR700: closing Openroast during a roast puts the roaster into cooling. It was
  left in the state it was in.
- SR700: a connection that can no longer be read ends the roast. Openroast used
  to go on heating by the last temperature it had read. It says so, connects
  again by itself, and then cools the roaster.
- SR700: the roast stops and cools if there is no usable temperature for 10
  seconds, if it reads 150 or less after two minutes of strong heat, or if it
  gets hotter far above the target with the heat off.
- SR700: one impossible temperature no longer stops the heat and the fan in the
  middle of a roast.
- SR700: if Openroast is killed or crashes, its remaining process cools the
  roaster and ends. It used to go on heating with nothing left to stop it.
- Only one Openroast at a time can use the SR700.

### Added
- If Openroast is closed or ends during a roast, opening it again within 15
  minutes connects, goes on cooling and shows the roast. For two minutes the
  roast can be continued with a button; the heat never comes back by itself.
- Packages for macOS (Apple silicon) and Linux that need no Python, and look for
  new versions, install them if you agree, and restart. Never during a roast.
- Buttons to mark charge, dry end, first crack and second crack on the graph.
  The end of the heat is marked by itself.
- Time and share of the drying, browning and development phases.
- Reference roast: an earlier roast shown behind the current one, aligned at the
  charge.
- The target line shows the whole recipe from the beginning, and only changes
  if you change the target, the time or the step.
- Projected rest of the roast, in orange, to the end of the cooling. A model of
  the roaster is fitted to the readings while they come in, begins with what
  your last three roasts of the same bean showed, and runs the real heat
  control ahead over the recipe. On 18 published SR700 roasts it missed by 3.6
  degrees on average two minutes ahead; the recipe's own target missed by 3.1,
  so it helps most when a roast does not follow its recipe.
- Learning from earlier roasts can be turned off: **Roast > Learn From Earlier
  Roasts**.
- **Roast > Improve Projection** fits the projection to five or more of your own
  roasts, and keeps the result only if it does better on roasts it held back.
- **Roast > Suggest a Roast**: enter a bean, choose a degree of roast from City
  to Full City+, and load or save the recipe. For the SR700. It moves with the
  first crack you marked in earlier roasts, if learning is on. It knows 37
  origins and their regions, washed, natural, honey, wet-hulled and decaf. It is
  also a button in the Recipes tab.
- **First guess** in that window: the recipe climbs until you mark first crack,
  plans the rest from the temperature you marked it at, cools, and saves what was
  roasted as a recipe. A first crack you already know can be typed in instead.
- Suggestions allow for a first crack up to 500 °F on the roaster's own sensor. One
  real SR700 had it near 470. The start of the recipe stays as it is.
- **Paste a Bean Page or Link** in that window reads the origin, process and
  recommended roast from the text of a seller's page that you copied, or just the
  name from its link. It fetches nothing.
- macOS: if the SR700 is plugged in without a driver for its USB chip, Openroast
  offers to download the maker's, checks its signature, opens it, and leads to the
  setting that allows it.
- Seven recipes in Starting Points, one per origin. Their temperatures come from
  60 published SR700 roasts; the differences between origins are common advice.
  None has been roasted.
- **Roast > Phone View**: the roast on an iPhone or Android phone in the same
  network, in its browser, with a COOL button. Off by default. It cannot heat.
- Score of the projection: how often the temperature was within 10 degrees of
  what was projected two minutes before, and the mean error. For the roast, in
  the roast log, and for each bean.
- Saved roasts also have the sensor, the heat level and the fan speed.
- The scale of the rate of rise has room for the start and the cooling.
- Heat level, distance from the target and the time until it is reached.
- Three views of the graph: STD, the temperature curve alone as in Openroast
  1.2, DETAIL, and 3D.
- The axes stay as they are during a roast.
- 3D view, a flight plan. Each roast is a path through
  time, temperature and rate of rise, with its events, target and projection.
  The target and the projection have their own rate of rise, and a trace on the
  floor.
- Target temperature on the graph, and a readout under the mouse.
- Roasts of a minute or more are saved in `Documents/Openroast/Roasts`, those with
  the simulated roaster in `Simulated Roasts`.
- The boxes above the controls show the temperature the recipe ends at and the time
  of the drop. Both follow a marked first crack, more time and the sliders.
- **+0:30** makes the present step longer. In the first minute of cooling it, or
  ROAST, goes back to the last heat for 30 seconds. ROAST used to go on with a
  target of 150, without any heat. Not after a fault.
- Alarms at a temperature, or a time after the start or an event. They beep and
  show a text, and can also press COOL.
- Second thermometer on a USB serial port, with a sketch for an Arduino. It is
  shown, saved and used for alarms, but never controls the heat.
- Air temperature on the graph, from the SR900 or with a second thermometer.
- Artisan files (`.alog`) can be opened as the reference roast.
- Notes with bean, weights, loss and rating for each roast, a roast log, and a
  list of beans that shows how much is left.
- P, I and D of the SR700's heat control can be changed in the Roaster menu.
- "SR700: cool between heat pulses" in the Roaster menu, for SR700s that ignore
  heat off and overheat (Roastero/Openroast issue 73). Off by default, and not
  yet tested on a real roaster.

### Changed
- The title is Seth's Openroast.
- New look in thin white lines on black, after the computer displays in 1970s
  films.
- Temperature and rate of rise have a panel each.
- The graph CSV file has three more columns: `Target,Event,Air`.
- The SR700 driver, `freshroastsr700` 0.2.4, is now part of Openroast as
  `openroast/sr700.py` (MIT license) and no longer a dependency.

### Fixed
- ROAST without a recipe or a section time stopped again within two seconds. It
  now begins with five minutes, and cools for three when the time is up.
- The target line and the projection count the extra second that every recipe step
  takes. They were up to 80 seconds early at the end of a recipe with many steps.
- The roast tab stopped updating during a step of zero seconds.
- Sections longer than 15 minutes were cut to 15 minutes.
- Refreshing the roast tab no longer writes times, temperatures and fan speeds
  back to the roaster, which could undo a step change.
- Section labels showed 1:05 as 1:5.
- Deleting the only step of a recipe shows its message, it used to fail.
- The graph's time labels and legend fit in a small window.
- A recipe without a name can no longer be saved, it became a hidden file.
- Saving a new recipe asks before it replaces another one with the same name.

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
