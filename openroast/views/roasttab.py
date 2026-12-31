# -*- coding: utf-8 -*-
# Roastero, released under GPLv3

import logging
import os
import time
import datetime
from contextlib import contextmanager
from multiprocessing import sharedctypes

from openroast.qt import QtCore
from openroast.qt import QtGui
from openroast.qt import QtWidgets

from openroast import alarms
from openroast import analysis
from openroast import awake
from openroast import page3d
from openroast import phone
from openroast import projection
from openroast import roasters
from openroast import sr700
from openroast import sr900
from openroast import store
from openroast import suggest
from openroast.controllers.recipe import (COOL_SECONDS, USUAL_BATCH,
                                          batch_of, time_for,
                                          validate_recipe)
from openroast.views import customqtwidgets
from openroast.views import roastdialogs
from openroast.views import vector


@contextmanager
def signals_blocked(*widgets):
    """Show values without the widgets reporting them as user input."""
    previous = [w.blockSignals(True) for w in widgets]
    try:
        yield
    finally:
        for widget, state in zip(widgets, previous):
            widget.blockSignals(state)


class SpaceIsNoText(QtCore.QObject):
    """For number fields: they would keep the space bar for themselves."""
    def eventFilter(self, _widget, event):
        if (event.type() == QtCore.QEvent.Type.ShortcutOverride and
                event.key() == QtCore.Qt.Key.Key_Space):
            event.ignore()
            return True
        return False


class RoastTab(QtWidgets.QWidget):
    TIME_WITHOUT_RECIPE = 300       # seconds, if none was set
    MORE = 30               # seconds that the button adds
    HEAT_AGAIN = 60         # seconds in which a roast that cools can go on

    USUAL_CHARGE = 25       # second at which the beans go in
    LONGEST_AFTER_CRACK = 240       # seconds that an alarm can keep the heat

    MANUAL_TIME = 720       # seconds, if there is no recipe
    MANUAL_LEVEL = 4        # of the heat, to begin with

    MOST_GREEN = 5.0        # ounces that an SR700 is made for
    MOST_WITH_TUBE = 7.0    # what its user roasted, there is no official limit
    OUNCE = 28.35           # grams

    CONTINUE = 120          # seconds in which a roast can be continued

    def __init__(self, roaster, recipes):
        super(RoastTab, self).__init__()

        # Class variables.
        self.sectTimeSliderPressed = False
        self.tempSliderPressed = False

        # Use a blinker for connect_state == CS_CONNECTING...
        self._connecting_blinker = True
        self.manual_shown = False
        self._shown_fault = None
        self.awake = awake.Awake()
        self._climb = None          # what a first guess would have gone on with
        self._heat = None           # (step, target, fan, when) of the last heat
        self._last_state = None
        # A second thermometer, and if it is in the beans or in the air.
        self.thermometer = None
        self.thermometer_place = 'beans'
        self.alarms = alarms.Alarms()
        self.alarms.load()
        self._session = None            # a roast that can be continued
        self.phone = None               # a phone.Phone, set by the window
        self.station = None             # a station.Station, without a screen
        self.CONNECT_TXT_PLEASE_CONNECT = "Please connect your roaster."
        self.CONNECT_TXT_CONNECTING = "Found roaster, connecting. This could take >20 seconds "

        # process-safe flag to schedule controller vars update from recipe obj
        self._flag_update_controllers = sharedctypes.Value('i', 0)

        # store roaster object
        self.roaster = roaster
        # store recipes object
        self.recipes = recipes

        # Create the tab ui.
        self.create_ui()

        # Update initial GUI information
        self.update_section_time()
        self.update_total_time()

        # Create timer to update gui data.
        self.timer = QtCore.QTimer()
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.update_data)
        self.timer.start()

        # The space bar cools. It is only taken during a roast, and then never
        # presses a button that was used last, which could be ROAST.
        self.coolKey = QtGui.QShortcut(
            QtGui.QKeySequence(QtCore.Qt.Key.Key_Space), self)
        self.coolKey.setContext(QtCore.Qt.ShortcutContext.ApplicationShortcut)
        self.coolKey.setAutoRepeat(False)
        self.coolKey.setEnabled(False)
        self.coolKey.activated.connect(self.cool_by_key)
        self.startButton.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._no_text = SpaceIsNoText(self)
        for field in (self.tempSpinBox, self.sectTimeSpinBox, self.heatSpinBox,
                      self.fanSpeedSpinBox, self.green):
            field.installEventFilter(self._no_text)

        # Set the roast tab diabled when starting.
        self.setEnabled(False)

    def create_ui(self):
        # Create the main layout for the roast tab.
        self.layout = QtWidgets.QGridLayout()

        # Create graph widget.
        self.graphWidget = customqtwidgets.RoastGraphWidget(
            animated = True,
            updateMethod = self.graph_get_data,
            animatingMethod = self.check_roaster_status)
        self.graphWidget.new_control = self.new_control
        self.graphWidget.roaster = (
            'SR900' if hasattr(self.roaster, 'air_temp') else 'SR700')
        self.graphWidget.learned = store.learned
        self.graphWidget.learning = roasters.learning
        self.layout.addWidget(self.graphWidget.widget, 0, 0)
        self.layout.setColumnStretch(0, 1)

        # Create right pane.
        self.rightPane = self.create_right_pane()
        self.layout.addLayout(self.rightPane, 0, 1)

        # Create progress bar.
        self.progressBar = self.create_progress_bar()
        self.layout.addLayout(self.progressBar, 1, 0, 1, 2, QtCore.Qt.AlignCenter)

        # Create not connected label.
        self.connectionStatusLabel = QtWidgets.QLabel(self.CONNECT_TXT_PLEASE_CONNECT)
        self.connectionStatusLabel.setObjectName("connectionStatus")
        self.connectionStatusLabel.setAlignment(QtCore.Qt.AlignCenter)
        self.layout.addWidget(self.connectionStatusLabel, 0, 0)

        # Set main layout for widget.
        self.setLayout(self.layout)

    def check_roaster_status(self):
        if (self.roaster.get_roaster_state() == 'roasting' or
                self.roaster.get_roaster_state() == 'cooling'):
            return True
        else:
            return False

    def graph_get_data(self):
        # The target means nothing while cooling.
        roasting = self.roaster.get_roaster_state() == 'roasting'
        beans, air = self.temperatures()
        graph = self.graphWidget
        if self.two_probes():
            graph.notes['probes'] = 2
        elif (self.thermometer is not None and self.thermometer.active and
                self.thermometer_place == 'beans'):
            graph.notes['probes'] = 1
        graph.append_x(
            beans, self.roaster.target_temp if roasting else float('nan'), air,
            self.roaster.current_temp, self.heat_level(),
            self.roaster.fan_speed)
        self.use_after_crack()
        if roasting:
            for alarm in self.alarms.check(graph.graphXValueList[-1],
                                           graph.graphYValueList[-1],
                                           graph.events):
                self.sound_alarm(alarm)
        if graph.counter % 5 == 0:
            self.keep_session()

    def heat_level(self):
        """0 to 8, or None."""
        return getattr(self.roaster, 'heater_level', None)

    def new_control(self):
        """The heat control of this roaster, for the projection."""
        if self.manual():
            return projection.Held(self.heatSlider.value())
        if hasattr(self.roaster, 'air_temp'):
            return sr900.HeatControl()
        return sr700.PID(*getattr(self.roaster, 'gains', roasters.SR700_GAINS),
                         Output_max=8, Output_min=0)

    def show_plan(self):
        """The rest of the roast, for the target line and the projection."""
        state, graph = self.roaster.get_roaster_state(), self.graphWidget
        ahead = []
        ends_later = self.recipes.check_recipe_loaded()
        if state in ('roasting', 'cooling') or not graph.graphXValueList:
            now, steps = 0, []
            if self.recipes.check_recipe_loaded():
                now = self.recipes.get_current_step_number()
                steps = self.recipes.get_current_recipe()['steps'][now + 1:]
                cooling = self.recipes.get_current_cooling_status()
            else:
                cooling = False
            if state in ('roasting', 'cooling'):
                cooling = state == 'cooling'
            if self.manual():
                steps, cooling = [dict(cooling=True, fanSpeed=9,
                                       sectionTime=COOL_SECONDS)], False
            # A step lasts a second longer than it says: the timers count
            # down to 0, and go on a second later.
            ahead = [(self.roaster.time_remaining + 1 if ends_later else
                      self.roaster.time_remaining,
                      None if cooling else self.roaster.target_temp,
                      self.roaster.fan_speed)]
            ahead += [(s['sectionTime'] + 1, None if s.get('cooling') else
                       s.get('targetTemp') or 150, s['fanSpeed'])
                      for s in steps]
        self.show_end(ahead, state)
        beans = self.temperatures()[0]
        graph.set_plan(ahead, float('nan') if beans is None else beans)

    def show_end(self, ahead, state):
        """Where the recipe ends, as it is now: a mark, more time or a slider
        can change it."""
        heat = []
        for seconds, target, _ in ahead:
            if target is None:
                break
            heat.append((seconds, target))
        target, total = 'TARGET TEMP', 'TOTAL TIME'
        if heat and (state == 'roasting' or self.recipes.check_recipe_loaded()):
            if len(heat) > 1:
                target += ', ENDS AT %d' % heat[-1][1]
            began = self.roaster.total_time if state == 'roasting' else 0
            total += ', DROP AT ' + customqtwidgets.clock(
                began + sum(seconds for seconds, _ in heat))
        self.targetTempTitle.setText('MANUAL HEAT' if self.manual() else target)
        self.totalTimeTitle.setText(total)

    def keep_session(self):
        """Remember the roast under way, in case Openroast ends."""
        state = self.roaster.get_roaster_state()
        if state not in ('roasting', 'cooling'):
            return
        step = self.recipes.get_current_step_number()
        if self.manual() and self.recipes.check_recipe_loaded():
            # The time left is that of all the heat: only cool after it.
            step = max(0, self.recipes.get_num_recipe_sections() - 2)
        store.write_session(dict(
            state=state, step=step,
            recipe=self.recipes.get_current_recipe(),
            remaining=self.roaster.time_remaining,
            target=self.roaster.target_temp, fan=self.roaster.fan_speed,
            graph=self.graphWidget.dump()))

    def restore(self, session):
        """Show the roast that was under way when Openroast ended. It is
        cooling; the heat only comes back if the user wants it."""
        try:
            if session['recipe']:
                self.recipes.load_recipe_json(session['recipe'])
                with signals_blocked(self.green):
                    self.green.setValue(session['recipe'].get('ounces') or
                                        self.green.minimum())
                # nothing comes after the cooling
                self.recipes.currentRecipeStep.value = (
                    self.recipes.get_num_recipe_sections() - 1)
                self.recreate_progress_bar()
            graph = self.graphWidget
            graph.restore(session['graph'], session['age'])
            if 'DROP' not in graph.events:
                graph.events['DROP'] = len(session['graph']['raw'])
            for name, button in self.eventButtons.items():
                button.setChecked(name in graph.events)
            graph.graph_draw()
        except (KeyError, TypeError, ValueError, AttributeError):
            logging.exception('the last roast cannot be shown')
            self.recipes.clear_recipe()
            self.clear_roast_tab_gui()
            return
        self._last_state = self.roaster.get_roaster_state()
        if session['state'] == 'roasting':
            self._session = session
            self._offer_ends = time.monotonic() + self.CONTINUE - session['age']
            self.continueButton.setText('CONTINUE ROAST (%s, %d\u00b0)' % (
                customqtwidgets.clock(len(session['graph']['raw'])),
                session['target']))

    def continue_roast(self):
        session, self._session = self._session, None
        self.continueButton.hide()
        if session is None or self.roaster.get_roaster_state() != 'cooling':
            return
        if session['recipe']:
            self.recipes.currentRecipeStep.value = session['step']
        self.roaster.target_temp = session['target']
        self.roaster.fan_speed = session['fan']
        self.roaster.time_remaining = session['remaining']
        self.roaster.roast()
        self.update_controllers()

    def temperatures(self):
        """(beans, air). The air is None without a sensor for it."""
        built_in = self.roaster.current_temp
        if self.thermometer is None or not self.thermometer.active:
            return built_in, getattr(self.roaster, 'air_temp', None)
        if self.thermometer_place == 'beans':
            return self.thermometer.temp, (
                self.thermometer.second if self.two_probes() else built_in)
        return built_in, self.thermometer.temp

    def two_probes(self):
        """In the beans and in the air, besides the roaster's own sensor?"""
        return (self.thermometer is not None and self.thermometer.active and
                self.thermometer.two and self.thermometer_place == 'beans')

    def sound_alarm(self, alarm):
        text = alarms.describe(alarm)
        if alarm.action == alarms.COOL:
            text += ' - COOLING'
            self.cool_beans()
        self.alarmButton.setText(text)
        self.alarmButton.show()
        roastdialogs.beep()

    def show_temperatures(self):
        beans, air = self.temperatures()
        text = ['--' if t is None else '%.0f' % t for t in (beans, air)]
        both = air is not None or (self.thermometer is not None and
                                   self.thermometer.active)
        self.currentTempTitle.setText('BEANS / AIR' if both else 'CURRENT TEMP')
        self.currentTempLabel.setText('/'.join(text) if both else text[0])
        # The target is meant for the built-in sensor, wherever that is.
        graph = self.graphWidget
        self.status.show_values(
            self.roaster.current_temp, self.roaster.target_temp,
            graph.built_in_ror, self.heat_level(),
            self.roaster.get_roaster_state() == 'roasting',
            graph.score.result(), self.manual())

    def follow_roast_state(self):
        """Mark the end of the heat, and save the roast when it is over."""
        state, before = self.roaster.get_roaster_state(), self._last_state
        self._last_state = state
        if state == before:
            return
        self.awake.keep(state in ('roasting', 'cooling'))
        self.coolKey.setEnabled(state in ('roasting', 'cooling'))
        events = self.graphWidget.events
        if state == 'roasting':
            self.alarms.heat_starts()
            self.note_green()
            if (roasters.extension_tube() and
                    self.graphWidget.roaster == 'SR700'):
                self.graphWidget.notes['tube'] = True
        if before == 'roasting' and 'DROP' not in events:
            self.graphWidget.mark('DROP')
        elif state == 'roasting' and 'DROP' in events:
            self.graphWidget.mark('DROP')       # it went on after all
        if before == 'roasting' and self.manual_shown:
            self.set_manual(False)
        if state not in ('roasting', 'cooling'):
            self.graphWidget.autosave()
            self.save_first_guess()
            if before in ('roasting', 'cooling'):
                store.end_session()
                self.save_pages()

    def save_pages(self):
        """The roasts of this bean, and all, in 3D for a browser."""
        try:
            bean = store.bean_of(self.graphWidget.notes)
            if bean:
                page3d.write(bean)
            page3d.write()
        except Exception:       # the roast itself is saved
            logging.exception('no 3D page')

    def cool_by_key(self):
        # Again while it cools: nothing, that would begin the 3 minutes anew.
        if self.roaster.get_roaster_state() == 'roasting':
            self.cool_beans()

    def cool_from_phone(self):
        if self.roaster.get_roaster_state() == 'roasting':
            self.cool_beans()

    def mark_event(self, name):
        self.use_after_crack()
        marked = self.graphWidget.mark(name)
        self.eventButtons[name].setChecked(marked)
        if name == '1C START':
            try:
                self.follow_first_crack(marked)
            except Exception:       # the roast goes on as it was planned
                logging.exception('the rest could not be planned')
            if (marked and self.cools_at() is not None and
                    self.roaster.get_roaster_state() == 'roasting'):
                self.say('Cools at %s, %s after first crack' % tuple(
                    customqtwidgets.clock(s) for s in (
                        self.cools_at(), self.alarms.cools_after_crack())))

    _expected = None, []

    def expected_marks(self):
        """{event: second} where earlier roasts of this bean had them. For
        looking at only."""
        events = self.graphWidget.events
        if (not self.recipes.check_recipe_loaded() or
                not self.graphWidget.graphXValueList):
            self._expected = None, []       # read again for the next roast
            return {}
        name = self.recipes.get_current_recipe().get('roastName')
        if not isinstance(name, str):
            return {}
        if self._expected[0] != name:
            try:
                self._expected = name, [
                    (green, marks, curve, targets and analysis.climb(targets))
                    for green, marks, curve, targets in
                    store.marks_before(name)]
            except Exception:
                logging.exception('earlier roasts could not be read')
                self._expected = name, []
        found = {}
        for event in ('DRY END', '1C START'):
            times = [self._when(marks[event], green, targets)
                     for green, marks, _, targets in self._expected[1]
                     if event in marks]
            times = sorted(t for t in times if t is not None)
            if times and event not in events:
                found[event] = round(times[len(times) // 2])
        return found

    def _when(self, seconds, green, targets):
        """The second of this roast for one of an earlier one, both after the
        beans went in."""
        start = self.graphWidget.events.get('CHARGE', self.USUAL_CHARGE)
        if targets:         # another recipe: when this one is as hot
            now, plan = 0, []
            for end, temp in self.graphWidget.plan:
                if temp is not None:
                    plan += [(now - start, temp), (end - start, temp)]
                now = end
            plan = analysis.climb(plan)
            if plan:
                at = analysis.when_as_hot(seconds, targets, plan)
                return None if at is None else start + max(0, at)
        recipe = self.recipes.get_current_recipe()
        return start + seconds * time_for(self.ounces(), recipe=recipe) / (
            time_for(green, recipe=recipe))

    def expected_curve(self):
        """[(second, deg F)] of the beans, from the latest roast that can tell.
        Call it after expected_marks()."""
        known, low = self._guide(), self._reads_low()
        if known is None:
            return []
        green, _, curve, targets = known
        found = [(self._when(s, green, targets), t - low)
                 for s, t in curve[::5]]
        return [(s, t) for s, t in found if s is not None]

    SAME_WEIGHT = 0.5           # ounces

    def _guide(self):
        """The earlier roast to compare the beans with: a probe reads lower in
        a small batch, so that of the nearest weight, the latest of those."""
        known = [roast for roast in self._expected[1] if roast[2]]
        if not known:
            return None
        ounces = self.ounces()
        if ounces is None:
            return known[0]
        return min(known, key=lambda roast: max(
            self.SAME_WEIGHT, abs((roast[0] or USUAL_BATCH) - ounces)))

    def _reads_low(self):
        """Degrees that the probe reads too low because the batch is smaller
        than that of the guide and may not cover it. DRY END, marked by the color,
        tells."""
        guide, graph = self._guide(), self.graphWidget
        dry, ounces = graph.events.get('DRY END'), self.ounces()
        if (guide is None or dry is None or ounces is None or
                'DRY END' not in guide[1] or
                ounces > (guide[0] or USUAL_BATCH) - self.SAME_WEIGHT):
            return 0

        def near(points, second):
            temps = sorted(t for s, t in points
                           if abs(s - second) <= 5 and t == t)
            return temps[len(temps) // 2] if temps else None
        now = near(zip(graph.graphXValueList, graph.graphYValueList), dry)
        then = near(guide[2], guide[1]['DRY END'])
        if now is None or then is None:
            return 0
        return min(50, max(0, then - now))

    def learn_time(self):
        """How much longer more beans take, from the roasts of this recipe."""
        if not self.recipes.check_recipe_loaded():
            return
        learned, allowed = None, self.graphWidget.learning
        name = self.recipes.get_current_recipe().get('roastName')
        try:
            if isinstance(name, str) and (allowed is None or allowed()):
                learned = store.time_per_ounce(name)
        except Exception:
            logging.exception('earlier roasts could not be read')
        self.recipes.learn(learned)

    _extended = 0
    MOST_EXTENDED = 240         # seconds in one roast

    def behind(self):
        """If the recipe would cool before first crack: (second at which that
        is expected, second at which it cools, seconds that are missing). Else
        None. From where the beans are on the curve of an earlier roast."""
        graph = self.graphWidget
        if (self.roaster.get_roaster_state() != 'roasting' or self.manual() or
                '1C START' in graph.events or not graph.plan):
            return None
        self.expected_marks()
        now, start = graph.graphXValueList[-1:], graph.events.get(
            'CHARGE', self.USUAL_CHARGE)
        latest = sorted(t for t in graph.graphYValueList[-7:] if t == t)
        ends = max((end for end, temp in graph.plan if temp is not None),
                   default=None)
        guide = self._guide()
        if not (now and latest and ends and guide and '1C START' in guide[1]
                ) or now[0] < start + 180:
            return None
        green, marks, curve, _ = guide
        crack = marks['1C START']
        recipe = self.recipes.get_current_recipe()
        slower = time_for(self.ounces(), recipe=recipe) / (
            time_for(green, recipe=recipe))
        beans = latest[len(latest) // 2] + self._reads_low()
        cooler = [s for s, t in curve if s <= crack and t < beans]
        if not cooler or cooler[-1] < 120:
            return None
        at = round(now[0] + max(0, crack - cooler[-1]) * slower)
        missing = at + self.MORE // 2 - ends
        most = self.MOST_EXTENDED - self._extended
        if missing < 15 or most < self.MORE:
            return None
        return at, round(ends), min(most, 120, -(-missing // 30) * 30)

    def extend(self):
        """Heat so much longer as is missing. Returns the seconds."""
        found = self.behind()
        if found is None or not self.recipes.longer_heat(int(found[2])):
            return 0
        self._extended += int(found[2])
        self.recreate_progress_bar()
        self.update_section_time()
        self.show_plan()
        return int(found[2])

    def use_after_crack(self):
        """A recipe may say how long after first crack it cools."""
        recipe = self.recipes.get_current_recipe() if (
            self.recipes.check_recipe_loaded()) else {}
        after = recipe.get('coolAfterCrack')
        if type(after) is int and 0 <= after <= self.LONGEST_AFTER_CRACK:
            # The same part of a roast that takes longer with more beans.
            self.alarms.after_crack = min(self.LONGEST_AFTER_CRACK, round(
                after * time_for(
                    self.ounces(), batch_of(recipe), recipe)))
        else:
            self.alarms.after_crack = None

    def cools_at(self):
        """The second at which an alarm ends the heat after first crack."""
        after = self.alarms.cools_after_crack()
        crack = self.graphWidget.events.get('1C START')
        if crack is None or after is None or after > self.LONGEST_AFTER_CRACK:
            return None
        return crack + after

    def heat_until_alarm(self):
        """The recipe does not cool before the alarm that comes some time after
        first crack. Should the alarm fail, it does two seconds later."""
        at, graph = self.cools_at(), self.graphWidget
        if at is not None and graph.graphXValueList:
            left = at - graph.graphXValueList[-1]
            if left > 0:
                self.recipes.heat_at_least(int(left) + 2)

    def follow_first_crack(self, marked):
        """A first guess: plan the rest from where first crack is."""
        if (not self.recipes.check_recipe_loaded() or
                self.roaster.get_roaster_state() != 'roasting' or
                self.manual()):
            return
        recipe = self.recipes.get_current_recipe()
        level = recipe.get('firstGuess')
        if level not in suggest.LEVELS:
            return
        if marked:
            # The control's own sensor, over some seconds: it jumps.
            latest = [t for t in self.graphWidget.builtInValueList[-7:]
                      if t is not None]
            if not latest:
                return
            crack = sorted(latest)[len(latest) // 2]
            if crack < suggest.CRACK - suggest.MOST_SHIFT:
                self.say('Too cool for first crack: the recipe goes on.')
                return
            now = self.recipes.get_current_step_number()
            self._climb = recipe['steps'][now + 1:]
            rest = suggest.after_crack(level, crack)
            text = 'First crack at %d\u00b0. Cools in %s.' % (
                crack, customqtwidgets.clock(sum(
                    s['sectionTime'] + 1 for s in rest[:-1])))
        elif self._climb:
            rest, self._climb = self._climb, None
            text = 'Mark removed: it climbs on.'
        else:
            return
        if self.recipes.replace_rest(rest):
            self.recreate_progress_bar()
            self.update_controllers()
            self.say(text)

    def say(self, text):
        self.alarmButton.setText(text)
        self.alarmButton.show()

    def save_first_guess(self):
        """After the drop: what was roasted becomes a recipe."""
        graph, recipe = self.graphWidget, self.recipes.get_current_recipe()
        level = recipe.get('firstGuess') if recipe else None
        if not self._climb or '1C START' not in graph.events or (
                level not in suggest.LEVELS):
            return
        self._climb = None
        end = graph.events.get('DROP', len(graph.targetValueList))
        name = recipe['roastName'].replace('first guess', 'my ' + level)
        try:
            made = suggest.from_roast(name, level, graph.targetValueList[:end],
                                      graph.fanValueList[:end],
                                      recipe.get('ounces'))
            validate_recipe(made)
            store.save_recipe(made)
        except (OSError, ValueError, KeyError):
            logging.exception('the first guess was not saved')
            self.say('The recipe of this roast could not be saved.')
        else:
            self.say('Saved in My Recipes: ' + name)

    def save_roast_graph(self):
        self.graphWidget.save_roast_graph()

    def save_roast_graph_csv(self):
        self.graphWidget.save_roast_graph_csv()

    def update_data(self):
        self.follow_roast_state()
        self.follow_manual()
        self.heat_until_alarm()
        self.remember_heat()
        if self._session and (self._last_state != 'cooling' or
                              time.monotonic() > self._offer_ends):
            self._session = None
        self.continueButton.setVisible(self._session is not None)

        self.show_plan()

        # Update temperature widgets.
        self.show_temperatures()
        if self.phone is not None and self.phone.running:
            try:
                self.phone.publish(phone.snapshot(self))
            except Exception:       # the page then says it is out of date
                logging.exception('nothing for the phone')

        # Update timers. The recipe can have moved on just now.
        self.update_section_time()
        self.update_total_time()
        self.update_target_temp()
        self.update_fan_info()

        # Update current section progress bar.
        if(self.recipes.check_recipe_loaded()):
            section_time = self.recipes.get_current_section_time()
            # A step may last 0 seconds, and the time left can be changed to
            # more than the step has.
            value = 100
            if section_time > 0:
                value = round(100 * (section_time -
                                     self.roaster.time_remaining) / section_time)
                value = min(100, max(0, value))

            self.sectionBars[self.recipes.get_current_step_number()].setValue(value)

        # Check connection status of the openroast.roaster.
        if self.roaster.connected:
            self.connectionStatusLabel.setHidden(True)
            self.setEnabled(True)
        else:
            if (self.roaster.connect_state == self.roaster.CS_CONNECTING and
                    not hasattr(self.roaster, 'connect_message')):
                # this means that the roaster has just been plugged in
                # sometimes, it takes a while to complete the connection...
                connecting_str = self.CONNECT_TXT_CONNECTING
                if self._connecting_blinker:
                    connecting_str += "  ...   "
                else:
                    connecting_str += "     ..."
                self._connecting_blinker = not self._connecting_blinker
                self.connectionStatusLabel.setText(connecting_str)
            else:
                self.connectionStatusLabel.setText(getattr(
                    self.roaster, 'connect_message',
                    self.CONNECT_TXT_PLEASE_CONNECT))
            self.connectionStatusLabel.setHidden(False)
            self.setEnabled(False)

        # Tell the user why the roaster driver ended a roast.
        fault = getattr(self.roaster, 'fault', None)
        if fault != self._shown_fault:
            self._shown_fault = fault
            if fault:
                self.faultBox = QtWidgets.QMessageBox(
                    QtWidgets.QMessageBox.Icon.Critical, 'Roast stopped',
                    fault, parent=self)
                self.faultBox.open()    # does not block the timers

        # if openroast.roaster has moved the recipe to the next section,
        # update the controller-related info onscreen.
        # print("roasttab.update_data: f_u_c = %s" %  self._flag_update_controllers.value)
        if self._flag_update_controllers.value:
            self._flag_update_controllers.value = 0
            self.update_controllers()

    def create_right_pane(self):
        rightPane = QtWidgets.QVBoxLayout()

        # Create guage window.
        guageWindow = self.create_gauge_window()
        rightPane.addLayout(guageWindow)

        # Create sliders.
        sliderPanel = self.create_slider_panel()
        rightPane.addLayout(sliderPanel)

        # Create button panel.
        buttonPanel = self.create_button_panel()
        rightPane.addLayout(buttonPanel)
        rightPane.addLayout(self.create_event_panel())

        # After Openroast was closed in the middle of a roast.
        self.continueButton = QtWidgets.QPushButton()
        self.continueButton.setObjectName("alarm")
        self.continueButton.setToolTip('Heat again, from where it stopped')
        self.continueButton.clicked.connect(self.continue_roast)
        self.continueButton.hide()
        rightPane.addWidget(self.continueButton)

        # The last alarm, until it is clicked away.
        self.alarmButton = QtWidgets.QPushButton()
        self.alarmButton.setObjectName("alarm")
        self.alarmButton.setToolTip('Click to remove')
        self.alarmButton.clicked.connect(self.alarmButton.hide)
        self.alarmButton.hide()
        rightPane.addWidget(self.alarmButton)

        # The rest of the room, if there is any.
        self.status = vector.Status()
        self.status.setToolTip(
            'By the built-in sensor, which the target is meant for. The time '
            'follows from the present rate of rise. Click HEAT to draw heat '
            'and fan in the graph.')
        self.status.heatClicked = self.graphWidget.toggle_levels
        rightPane.addWidget(self.status, 1)

        return rightPane

    def create_progress_bar(self):
        progressBar = QtWidgets.QGridLayout()
        progressBar.setSpacing(0)

        # An array to hold all progress bars.
        self.sectionBars = []

        if(self.recipes.check_recipe_loaded()):
            counter = 0

            for i in range(0, self.recipes.get_num_recipe_sections()):
                # Calculate display time and generate label text.
                time = self.recipes.get_section_time(i)
                minutes, seconds = self.calc_display_time(time)
                labelText = (str(minutes) +  ":" + str(seconds) + "@" +
                    str(self.recipes.get_section_temp(i)))

               # Create label for section.
                label = QtWidgets.QLabel(labelText)
                label.setObjectName("progressLabel")
                label.setAlignment(QtCore.Qt.AlignCenter)
                progressBar.addWidget(label, 0, i)

               # Create progress bar for section.
                bar = QtWidgets.QProgressBar(self)
                bar.setTextVisible(False)

                # Add css styling based upon the order of the progress bars.
                if(i == 0):
                    bar.setObjectName("firstProgressBar")
                elif(i == self.recipes.get_num_recipe_sections() - 1):
                    bar.setObjectName("lastProgressBar")
                else:
                    bar.setObjectName("middleProgressBar")

                # Add progress bar to layout and array.
                self.sectionBars.append(bar)
                progressBar.addWidget(bar, 0, i)

                # Add stretch factor to column based upon minutes.
                progressBar.setColumnStretch(i, time)

                # Make the counter equal to i.
                counter = i

           # Create next button.
            nextButton = QtWidgets.QPushButton("NEXT")
            nextButton.setObjectName("nextButton")
            nextButton.clicked.connect(self.next_section)
            progressBar.addWidget(nextButton, 0, (counter + 1))

        return progressBar

    def recreate_progress_bar(self):
        # Remove all existing widgets from progressbar layout
        for i in reversed(range(self.progressBar.count())):
            self.progressBar.itemAt(i).widget().setParent(None)

        self.progressBar = self.create_progress_bar()
        self.layout.addLayout(self.progressBar, 1, 0, 1, 2, QtCore.Qt.AlignCenter)

    def calc_display_time(self, time):
        minutes, seconds = divmod(time, 60)
        return (minutes, '%02d' % seconds)

    def create_gauge_window(self):
        guageWindow = QtWidgets.QGridLayout()

        # Create current temp gauge.
        self.currentTempLabel = QtWidgets.QLabel("150")
        currentTemp = self.create_info_box("CURRENT TEMP", "tempGuage",
            self.currentTempLabel)
        self.currentTempTitle = currentTemp.title
        guageWindow.addWidget(currentTemp, 0, 0)

        # Create target temp gauge.
        self.targetTempLabel = QtWidgets.QLabel()
        targetTemp = self.create_info_box("TARGET TEMP", "tempGuage", self.targetTempLabel)
        self.targetTempTitle = targetTemp.title
        guageWindow.addWidget(targetTemp, 0, 1)

        # Create current time.
        self.sectionTimeLabel = QtWidgets.QLabel()
        currentTime = self.create_info_box("CURRENT SECTION TIME", "timeWindow", self.sectionTimeLabel)
        guageWindow.addWidget(currentTime, 1, 0)

        # Create totalTime.
        self.totalTimeLabel = QtWidgets.QLabel()
        totalTime = self.create_info_box("TOTAL TIME", "timeWindow", self.totalTimeLabel)
        self.totalTimeTitle = totalTime.title
        guageWindow.addWidget(totalTime, 1, 1)

        return guageWindow

    def create_button_panel(self):
        buttonPanel = QtWidgets.QGridLayout()

        # Create start roast button.
        self.startButton = QtWidgets.QPushButton("ROAST")
        self.startButton.setObjectName("roastButton")
        self.startButton.clicked.connect(self.start_roast)
        buttonPanel.addWidget(self.startButton, 0, 0)

        # Create cool button.
        self.coolButton = QtWidgets.QPushButton("COOL")
        self.coolButton.clicked.connect(self.cool_beans)
        self.coolButton.setToolTip('Or press the space bar during a roast')
        buttonPanel.addWidget(self.coolButton, 0, 1)

        # Create stop roast button.
        self.stopButton = QtWidgets.QPushButton("STOP")
        self.stopButton.setObjectName("stopButton")
        self.stopButton.clicked.connect(self.roaster.idle)
        buttonPanel.addWidget(self.stopButton, 0, 2)

        self.moreButton = QtWidgets.QPushButton("+0:30")
        self.moreButton.setObjectName("smallButton")
        self.moreButton.setToolTip(
            '30 seconds more of this step. In the first minute of cooling: '
            'back to the last heat for 30 seconds.')
        self.moreButton.clicked.connect(self.more_heat)
        buttonPanel.addWidget(self.moreButton, 1, 0)

        self.manualButton = QtWidgets.QPushButton("MANUAL")
        self.manualButton.setObjectName("smallButton")
        self.manualButton.setCheckable(True)
        self.manualButton.setToolTip(
            'Set the heat yourself, with HEAT LEVEL and FAN SPEED. The recipe '
            'waits. It cools when the time is up. Press again to go on with '
            'the recipe, from the present temperature.')
        self.manualButton.clicked.connect(self.set_manual)
        buttonPanel.addWidget(self.manualButton, 1, 1)

        # How much green coffee goes in. The lowest value: not entered.
        self.green = QtWidgets.QDoubleSpinBox()
        self.green.setObjectName("greenSpinBox")
        self.green.setRange(1.5, 9)
        self.green.setSingleStep(0.5)
        self.green.setDecimals(1)
        self.green.setSuffix(' OZ')
        self.green.setSpecialValueText('GREEN OZ')
        self.green.setAlignment(QtCore.Qt.AlignCenter)
        self.green.setKeyboardTracking(False)
        self.green.setAttribute(QtCore.Qt.WA_MacShowFocusRect, 0)
        self.green.setToolTip(
            'Green coffee for this roast. The fan of the recipe is one step '
            'stronger for each ounce more than it was made for, and weaker '
            'for less. Heat and time stay. During a roast it changes from the '
            'next step on. The weight goes into the notes.')
        self.green.valueChanged.connect(self.set_green)
        buttonPanel.addWidget(self.green, 1, 2)

        return buttonPanel

    # -- heat by hand ---------------------------------------------------------

    def manual(self):
        return bool(self.recipes.manual.value)

    def set_manual(self, on):
        if on and self.roaster.get_roaster_state() == 'cooling':
            on = False
        if on and not self.manual():
            state = self.roaster.get_roaster_state()
            level = (self.heat_level() if state == 'roasting' else None)
            level = self.MANUAL_LEVEL if level is None else level
            seconds = self.MANUAL_TIME
            if self.recipes.check_recipe_loaded():
                now = self.recipes.get_current_step_number()
                seconds = self.roaster.time_remaining + sum(
                    s['sectionTime'] + 1 for s in
                    self.recipes.get_current_recipe()['steps'][now + 1:]
                    if not s.get('cooling'))
            elif state == 'roasting':
                seconds = self.roaster.time_remaining
            self.recipes.start_manual(level, seconds)
            self.show_heat(level)
        elif not on:
            self.recipes.end_manual(self.latest_temp())
        self.show_manual()
        self.update_controllers()
        self.show_plan()

    def show_manual(self):
        on = self.manual_shown = self.manual()
        self.manualButton.setChecked(on)
        for widget in (self.tempTitle, self.tempSlider, self.tempSpinBox):
            widget.setVisible(not on)
        for widget in (self.heatTitle, self.heatSlider, self.heatSpinBox):
            widget.setVisible(on)
        self.graphWidget.use_control(self.heatSlider.value() if on else None)

    def show_heat(self, level):
        with signals_blocked(self.heatSlider, self.heatSpinBox):
            self.heatSlider.setValue(level)
            self.heatSpinBox.setValue(level)

    def set_heat(self, level):
        self.show_heat(level)
        if self.manual():
            self.targetTempLabel.setText('%d/8' % level)
            self.roaster.manual_level = level
            self.graphWidget.use_control(level)

    def latest_temp(self):
        """Of the control's sensor, over 10 seconds: it swings."""
        latest = [t for t in self.graphWidget.builtInValueList[-10:]
                  if t is not None]
        return sum(latest) / len(latest) if latest else None

    def follow_manual(self):
        if self.manual() != self.manual_shown:      # COOL, or the time is up
            self.show_manual()
        if not self.manual():
            self.show_heat(self.heat_level() or 0)
            return
        if self.roaster.get_roaster_state() != 'roasting':
            return
        self.graphWidget.notes['manual'] = True
        temp = self.latest_temp()
        if temp is not None:
            # What the thermostat holds if it takes over.
            self.roaster.target_temp = min(550, max(150, int(
                round(temp / 5.0) * 5)))
        if self.heatSlider.value() and self.heat_level() == 0 and (
                temp or 0) > 470:
            self.say('Too hot: the heat is off until it is cooler.')

    def ounces(self):
        """Of green coffee, or None if it was not entered."""
        value = self.green.value()
        return value if value > self.green.minimum() else None

    grams = None                # exactly, if that is what was entered

    def set_grams(self, grams):
        """The same as the ounces, which are rounded."""
        self.green.setValue(grams / self.OUNCE)
        self.grams = grams
        self.graphWidget.notes.pop('green', None)
        self.note_green()

    def set_green(self, _value=None):
        self.grams = None
        ounces = self.ounces()
        self.recipes.set_batch(ounces)
        self.graphWidget.notes.pop('green', None)
        self.note_green()
        if (self.recipes.check_recipe_loaded() and
                not self.check_roaster_status()):
            self.roaster.fan_speed = self.recipes.get_current_fan_speed()
            self.update_fan_info()
        self.show_plan()
        if self.too_much():
            self.say('%g oz is a lot, the most is %g oz.' % (
                ounces, self.most_green()))

    def note_green(self):
        if self.ounces() is not None:
            self.graphWidget.notes.setdefault(
                'green', '%.0f' % (self.grams or self.ounces() * self.OUNCE))

    def most_green(self):
        return (self.MOST_WITH_TUBE if roasters.extension_tube() else
                self.MOST_GREEN)

    def too_much(self):
        return (self.graphWidget.roaster == 'SR700' and
                (self.ounces() or 0) > self.most_green())

    def create_event_panel(self):
        """Buttons to mark what happens to the beans."""
        eventPanel = QtWidgets.QHBoxLayout()
        eventPanel.setSpacing(0)
        self.eventButtons = {}
        for name in analysis.EVENTS:
            if name == 'DROP':
                continue            # marked automatically
            button = QtWidgets.QPushButton(name)
            button.setObjectName("eventButton")
            button.setCheckable(True)
            button.setToolTip('Mark this moment on the graph. Press again to '
                              'remove the mark.')
            button.clicked.connect(
                lambda _checked, name=name: self.mark_event(name))
            self.eventButtons[name] = button
            eventPanel.addWidget(button)
        return eventPanel

    def create_slider_panel(self):
        sliderPanel = QtWidgets.QGridLayout()
        sliderPanel.setColumnStretch(0, 3)

        # Create temperature slider label.
        self.tempTitle = QtWidgets.QLabel("TARGET TEMP")
        sliderPanel.addWidget(self.tempTitle, 0, 0)

        # Create temperature slider.
        self.tempSlider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.tempSlider.setRange(150, 550)
        self.tempSlider.valueChanged.connect(self.update_target_temp_slider)
        sliderPanel.addWidget(self.tempSlider, 1, 0)

        # Create temperature spin box.
        self.tempSpinBox = QtWidgets.QSpinBox()
        self.tempSpinBox.setObjectName("miniSpinBox")
        self.tempSpinBox.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)      # Remove arrows.
        self.tempSpinBox.setAlignment(QtCore.Qt.AlignCenter)
        self.tempSpinBox.setRange(150, 550)
        self.tempSpinBox.valueChanged.connect(self.update_target_temp_spin_box)
        self.tempSpinBox.setAttribute(QtCore.Qt.WA_MacShowFocusRect, 0)
        sliderPanel.addWidget(self.tempSpinBox, 1, 1)

        # Update temperature data.
        self.update_target_temp()

        # Create timer slider label.
        timeSliderLabel = QtWidgets.QLabel("SECTION TIME")
        sliderPanel.addWidget(timeSliderLabel, 2, 0)

        # Create timer slider.
        self.sectTimeSlider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.sectTimeSlider.setRange(0, 900)
        self.sectTimeSlider.valueChanged.connect(self.update_sect_time_slider)
        sliderPanel.addWidget(self.sectTimeSlider, 3, 0)

        # Create mini timer spin box.
        self.sectTimeSpinBox = customqtwidgets.TimeEditNoWheel()
        self.sectTimeSpinBox.setObjectName("miniSpinBox")
        self.sectTimeSpinBox.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)      # Remove arrows.
        self.sectTimeSpinBox.setAlignment(QtCore.Qt.AlignCenter)
        self.sectTimeSpinBox.setAttribute(QtCore.Qt.WA_MacShowFocusRect, 0)
        self.sectTimeSpinBox.setDisplayFormat("mm:ss")
        self.sectTimeSpinBox.timeChanged.connect(self.update_sect_time_spin_box)
        sliderPanel.addWidget(self.sectTimeSpinBox, 3, 1)

        # Create fan speed slider.
        fanSliderLabel = QtWidgets.QLabel("FAN SPEED")
        sliderPanel.addWidget(fanSliderLabel, 4, 0)

        # Create fan speed slider.
        self.fanSlider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.fanSlider.setRange(1, 9)
        self.fanSlider.valueChanged.connect(self.update_fan_speed_slider)
        sliderPanel.addWidget(self.fanSlider, 5, 0)

        # Create mini fan spin box
        self.fanSpeedSpinBox = QtWidgets.QSpinBox()
        self.fanSpeedSpinBox.setObjectName("miniSpinBox")
        self.fanSpeedSpinBox.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)      # Remove arrows.
        self.fanSpeedSpinBox.setRange(1, 9)
        self.fanSpeedSpinBox.setAttribute(QtCore.Qt.WA_MacShowFocusRect, 0)
        self.fanSpeedSpinBox.setAlignment(QtCore.Qt.AlignCenter)
        self.fanSpeedSpinBox.valueChanged.connect(self.update_fan_spin_box)
        sliderPanel.addWidget(self.fanSpeedSpinBox, 5, 1)

        # In manual, in the place of the target.
        self.heatTitle = QtWidgets.QLabel("HEAT LEVEL")
        sliderPanel.addWidget(self.heatTitle, 0, 0)
        self.heatSlider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.heatSlider.setRange(0, 8)
        self.heatSlider.setPageStep(1)
        self.heatSlider.valueChanged.connect(self.set_heat)
        sliderPanel.addWidget(self.heatSlider, 1, 0)
        self.heatSpinBox = QtWidgets.QSpinBox()
        self.heatSpinBox.setObjectName("miniSpinBox")
        self.heatSpinBox.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.heatSpinBox.setRange(0, 8)
        self.heatSpinBox.setAlignment(QtCore.Qt.AlignCenter)
        self.heatSpinBox.setAttribute(QtCore.Qt.WA_MacShowFocusRect, 0)
        self.heatSpinBox.valueChanged.connect(self.set_heat)
        sliderPanel.addWidget(self.heatSpinBox, 1, 1)
        for widget in (self.heatTitle, self.heatSlider, self.heatSpinBox):
            widget.hide()

        return sliderPanel

    def create_info_box(self, labelText, objectName, valueLabel):
        # Create temp/time info boxes.
        panel = vector.Panel()
        infoBox = QtWidgets.QVBoxLayout(panel)
        infoBox.setContentsMargins(1, 1, 1, 1)
        infoBox.setSpacing(0)
        label = QtWidgets.QLabel(labelText)
        label.setObjectName("label")
        valueLabel.setAlignment(QtCore.Qt.AlignCenter)
        valueLabel.setObjectName(objectName)
        infoBox.addWidget(label)
        infoBox.addWidget(valueLabel)
        panel.title = label
        return panel

    def update_target_temp(self):
        target_temp = self.roaster.target_temp
        self.targetTempLabel.setText(
            '%d/8' % self.heatSlider.value() if self.manual() else
            str(target_temp))
        with signals_blocked(self.tempSlider, self.tempSpinBox):
            self.tempSlider.setValue(target_temp)
            self.tempSpinBox.setValue(target_temp)

    def update_target_temp_spin_box(self):
        self.targetTempLabel.setText(str(self.tempSpinBox.value()))
        self.tempSlider.setValue(self.tempSpinBox.value())
        self.roaster.target_temp = self.tempSpinBox.value()

    def update_target_temp_slider(self):
        self.targetTempLabel.setText(str(self.tempSlider.value()))
        self.tempSpinBox.setValue(self.tempSlider.value())
        self.roaster.target_temp = self.tempSlider.value()

    def update_fan_info(self):
        fan_speed = self.roaster.fan_speed
        with signals_blocked(self.fanSlider, self.fanSpeedSpinBox):
            self.fanSlider.setValue(fan_speed)
            self.fanSpeedSpinBox.setValue(fan_speed)

    def update_fan_speed_slider(self):
        self.fanSpeedSpinBox.setValue(self.fanSlider.value())
        self.roaster.fan_speed = self.fanSlider.value()

    def update_fan_spin_box(self):
        self.fanSlider.setValue(self.fanSpeedSpinBox.value())
        self.roaster.fan_speed = self.fanSpeedSpinBox.value()

    def set_section_time(self):
        self.sectionTimeLabel.setText(time.strftime("%M:%S",
            time.gmtime(self.sectTimeSlider.value())))
        self.roaster.time_remaining = self.sectTimeSlider.value()

    def update_section_time(self):
        # Display only. Writing the time back would cut it to the range of the
        # slider, and could undo a step change made by the section timer.
        remaining = self.roaster.time_remaining
        with signals_blocked(self.sectTimeSlider, self.sectTimeSpinBox):
            self.sectTimeSlider.setValue(remaining)
            self.sectTimeSpinBox.setTime(
                QtCore.QTime(0, 0, 0).addSecs(remaining))

        self.sectionTimeLabel.setText(str(time.strftime("%M:%S",
            time.gmtime(remaining))))

    def update_sect_time_spin_box(self):
        self.sectionTimeLabel.setText(str(time.strftime("%M:%S",
            time.gmtime(QtCore.QTime(0, 0, 0).secsTo(self.sectTimeSpinBox.time())))))

        # The slider ends at 15 minutes, a longer time can only be typed.
        with signals_blocked(self.sectTimeSlider):
            self.sectTimeSlider.setValue(QtCore.QTime(0, 0, 0).secsTo(self.sectTimeSpinBox.time()))

        self.roaster.time_remaining = QtCore.QTime(0, 0, 0).secsTo(self.sectTimeSpinBox.time())

    def update_sect_time_slider(self):
        self.sectionTimeLabel.setText(str(time.strftime("%M:%S",
            time.gmtime(self.sectTimeSlider.value()))))

        self.sectTimeSpinBox.setTime(QtCore.QTime.fromString(str(time.strftime("%H:%M:%S",
            time.gmtime(self.sectTimeSlider.value())))))

        self.roaster.time_remaining = self.sectTimeSlider.value()

    def update_total_time(self):
        self.totalTimeLabel.setText(str(time.strftime("%M:%S",
            time.gmtime(self.roaster.total_time))))

    def clear_roast(self):
        """ This method will clear the openroast.roaster, recipe, and reset the gui back
        to their original state. """

        # Reset openroast.roaster.
        self.recipes.reset_roaster_settings()

        # Clear the recipe.
        self.recipes.clear_recipe()

        # Clear roast tab gui.
        self.clear_roast_tab_gui()

    def reset_current_roast(self):
        """ Used to reset the current loaded recipe """

        # Verify that the recipe is loaded and reset it.
        if(self.recipes.check_recipe_loaded()):
            self.recipes.restart_current_recipe()
            self.recreate_progress_bar()

        # Clear roast tab gui.
        self.clear_roast_tab_gui()

    def clear_roast_tab_gui(self):
        """ Clears all of the graphical elements on the roast tab """

        # Recreate the progress bar or remove it.
        self.recreate_progress_bar()

        # Clear sliders.
        self.update_section_time()
        self.update_fan_info()
        self.update_target_temp()

        # Set totalTime to zero.
        self.roaster.total_time = 0
        self.update_total_time()

        if self.manual():
            self.recipes.end_manual()
            self.show_manual()
        self._extended = 0
        self.learn_time()
        # A weight entered in the last roast is for all of the next one.
        self.recipes.set_batch(self.ounces())
        # Clear roast graph.
        self._heat = self._climb = None
        self.graphWidget.clear_graph()
        for button in self.eventButtons.values():
            button.setChecked(False)
        self.alarms.reset()
        self._session = None
        store.end_session()
        self.alarmButton.hide()

    def load_recipe_into_roast_tab(self):
        if self.manual():
            self.recipes.end_manual()
            self.show_manual()
        self.learn_time()
        self.recipes.set_batch(self.ounces())
        self.recipes.load_current_section()
        self.graphWidget.set_recipe(
            self.recipes.get_current_recipe().get('roastName'))
        self.graphWidget.set_length(sum(
            self.recipes.get_section_time(i) + 1
            for i in range(self.recipes.get_num_recipe_sections())))
        self.show_plan()
        self.recreate_progress_bar()
        self.update_section_time()
        self.update_target_temp()
        self.update_fan_info()

    def cool_beans(self):
        self.recipes.cool_beans()
        self.update_controllers()

    def remember_heat(self):
        state = self.roaster.get_roaster_state()
        if state == 'roasting' and self.roaster.target_temp > 150:
            self._heat = (self.recipes.currentRecipeStep.value,
                          self.roaster.target_temp, self.roaster.fan_speed,
                          time.monotonic())
        self.moreButton.setEnabled(state == 'roasting' or self.can_heat_again())

    def can_heat_again(self):
        return (self.roaster.get_roaster_state() == 'cooling' and
                self._heat is not None and not self._shown_fault and
                not getattr(self.roaster, 'fault', None) and
                time.monotonic() - self._heat[3] < self.HEAT_AGAIN)

    def more_heat(self, _checked=False):
        if self.can_heat_again():
            self.recipes.heat_again(*self._heat[:3], self.MORE)
            self.update_controllers()
        else:
            at = self.cools_at()
            if at is not None and at + self.MORE <= (
                    self.graphWidget.events['1C START'] +
                    self.LONGEST_AFTER_CRACK):
                self.alarms.longer += self.MORE
            self.recipes.more_time(self.MORE)
            self.update_section_time()

    def start_roast(self, _checked=False):
        if (self.roaster.get_roaster_state() == 'cooling' and
                self.roaster.target_temp <= 150):
            # Roasting at 150 would only blow air and call it a roast.
            if self.can_heat_again():
                self.more_heat()
            else:
                QtWidgets.QMessageBox.information(
                    self, 'Cooling', 'The beans are cooling, and there is no '
                    'target. Set a target temperature to heat them again, or '
                    'wait for the end of the cooling.')
            return
        if (self.too_much() and not self.check_roaster_status() and
                QtWidgets.QMessageBox.warning(
                    self, 'Large batch', '%g oz is more than %g oz, the most for '
                    'an SR700 %s extension tube. Beans that do not move can '
                    'scorch or catch fire. Roast anyway?' % (
                        self.ounces(), self.most_green(),
                        'with an' if roasters.extension_tube() else
                        'without an'),
                    QtWidgets.QMessageBox.StandardButton.Yes |
                    QtWidgets.QMessageBox.StandardButton.Cancel,
                    QtWidgets.QMessageBox.StandardButton.Cancel) !=
                QtWidgets.QMessageBox.StandardButton.Yes):
            return
        # With no time left it would stop again within two seconds.
        if (self.roaster.time_remaining < 1 and (self.manual() or
                not self.recipes.check_recipe_loaded())):
            self.roaster.time_remaining = self.TIME_WITHOUT_RECIPE
            self.update_section_time()
        self.roaster.roast()

    def next_section(self):
        self.recipes.move_to_next_section()
        self.update_controllers()

    def update_controllers(self):
        self.update_section_time()
        self.update_target_temp()
        self.update_fan_info()

    def schedule_update_controllers(self):
        # print("roasttab.schedule_update_controllers called")
        self._flag_update_controllers.value = 1

    def get_recipe_object(self):
        return self.recipes
