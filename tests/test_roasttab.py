# -*- coding: utf-8 -*-
"""Buttons, sliders and recipes together, as the user operates them."""
import glob
import json
import logging
import multiprocessing
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
# Never the user's own roasts: a test would remove the session of a roast that
# is under way in the real app.
_home = tempfile.TemporaryDirectory()
os.environ['HOME'] = os.environ['USERPROFILE'] = _home.name

import openroast
from openroast import roasters, sr900
from openroast.controllers.recipe import COOL_SECONDS, Recipe
from openroast.qt import QtCore, QtWidgets
from openroast.sr900_sim import Machine, SimLink
from openroast.views.mainwindow import MainWindow
from openroast.views.recipeeditorwindow import RecipeEditor
from openroast.views.roasttab import RoastTab

SCALE = 1 / 40.0
logging.disable(logging.CRITICAL)
app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def step(temp, seconds, fan=5):
    return dict(targetTemp=temp, sectionTime=seconds, fanSpeed=fan)


COOLING = dict(cooling=True, sectionTime=60, fanSpeed=9)


class FakeRoaster(object):
    """Holds values and records the state, without a clock."""
    CS_CONNECTING = 0
    connect_state = 1
    connected = True

    def __init__(self):
        self.state = 'idle'
        self.current_temp = self.target_temp = 150
        self.fan_speed = 1
        self.time_remaining = self.total_time = 0
        self.manual_level = None
        self.heater_level = 0

    def get_roaster_state(self):
        return self.state

    def roast(self):
        self.state = 'roasting'

    def cool(self):
        self.state = 'cooling'

    def idle(self):
        self.state = 'idle'

    def disconnect(self):
        pass


def build(roaster):
    main = types.SimpleNamespace()
    recipe = Recipe(roaster, main)
    tab = RoastTab(roaster, recipe)
    tab.timer.stop()
    tab.graphWidget.graphTimer.stop()
    main.roasttab_flag_update_controllers = tab.schedule_update_controllers
    return recipe, tab


class Tab(unittest.TestCase):
    def setUp(self):
        self.r = FakeRoaster()
        self.recipe, self.tab = build(self.r)
        self.tab.update_data()          # enables the tab

    def load(self, *steps):
        self.recipe.load_recipe_json({'steps': list(steps)})
        self.tab.load_recipe_into_roast_tab()

    def test_cool_ends_the_recipe(self):
        self.load(step(350, 60), step(450, 60), COOLING)
        self.tab.startButton.click()
        self.tab.coolButton.click()
        self.assertEqual((self.r.state, self.r.target_temp, self.r.fan_speed,
                          self.r.time_remaining),
                         ('cooling', 150, 9, COOL_SECONDS))
        self.assertEqual(self.tab.targetTempLabel.text(), '150')
        self.recipe.move_to_next_section()      # the time is up
        self.assertEqual(self.r.state, 'idle')

    def test_roast_without_a_time_gets_one(self):
        self.tab.startButton.click()
        self.assertEqual((self.r.state, self.r.time_remaining),
                         ('roasting', 300))
        self.assertEqual(self.tab.sectionTimeLabel.text(), '05:00')
        self.r.idle()
        self.r.time_remaining = 42          # what was set stays
        self.tab.startButton.click()
        self.assertEqual(self.r.time_remaining, 42)

    def test_cools_when_the_time_is_up_without_a_recipe(self):
        self.tab.startButton.click()
        self.r.time_remaining = 0
        self.recipe.move_to_next_section()
        self.assertEqual((self.r.state, self.r.target_temp,
                          self.r.time_remaining), ('cooling', 150, 180))
        self.r.time_remaining = 0
        self.recipe.move_to_next_section()
        self.assertEqual(self.r.state, 'idle')

    def test_cool_works_without_a_recipe(self):
        self.tab.startButton.click()
        self.tab.coolButton.click()
        self.assertEqual((self.r.state, self.r.time_remaining),
                         ('cooling', COOL_SECONDS))
        self.recipe.move_to_next_section()
        self.assertEqual(self.r.state, 'idle')

    def test_roast_again_after_cool_starts_from_the_first_step(self):
        self.load(step(350, 60), step(450, 60), COOLING)
        self.tab.startButton.click()
        self.tab.coolButton.click()
        self.tab.stopButton.click()
        self.tab.reset_current_roast()
        self.assertEqual((self.recipe.get_current_step_number(),
                          self.r.target_temp, self.r.time_remaining,
                          self.r.state), (0, 350, 60, 'idle'))

    def test_cool_wins_against_a_step_change_at_the_same_time(self):
        entered, release = threading.Event(), threading.Event()
        self.load(step(350, 60), step(450, 60), COOLING)
        self.r.state = 'roasting'
        plain_roast = self.r.roast

        def slow_roast():
            entered.set()
            release.wait(5)
            plain_roast()

        self.r.roast = slow_roast
        timer = threading.Thread(target=self.recipe.move_to_next_section)
        timer.start()
        self.assertTrue(entered.wait(5))
        button = threading.Thread(target=self.recipe.cool_beans)
        button.start()
        time.sleep(.05)
        release.set()
        timer.join(5)
        button.join(5)
        self.assertEqual((self.r.state, self.r.target_temp), ('cooling', 150))

    def test_zero_second_step(self):
        self.tab.setEnabled(False)
        self.load(step(350, 0), step(400, 60))
        self.tab.update_data()
        self.assertTrue(self.tab.isEnabled())
        self.assertEqual(self.tab.sectionBars[0].value(), 100)

    def test_progress_stays_in_range(self):
        self.load(step(350, 60))
        for left, shown in ((60, 0), (30, 50), (0, 100), (200, 0)):
            self.r.time_remaining = left
            self.tab.update_data()
            self.assertEqual(self.tab.sectionBars[0].value(), shown)

    def test_long_section_is_not_cut(self):
        self.load(step(350, 1200))
        self.tab.update_data()
        self.assertEqual(self.r.time_remaining, 1200)
        self.assertEqual(self.tab.sectionTimeLabel.text(), '20:00')

    def test_refresh_never_writes_to_the_roaster(self):
        class Guarded(FakeRoaster):
            armed = False

            def __setattr__(self, name, value):
                if self.armed and name in ('time_remaining', 'target_temp',
                                           'fan_speed'):
                    raise AssertionError('%s was written' % name)
                object.__setattr__(self, name, value)

        r = Guarded()
        _, tab = build(r)
        r.time_remaining, r.target_temp, r.fan_speed = 77, 333, 7
        r.armed = True
        tab.update_data()
        tab.update_controllers()
        self.assertEqual((tab.sectTimeSlider.value(), tab.tempSlider.value(),
                          tab.fanSlider.value()), (77, 333, 7))

    def test_user_input_reaches_the_roaster(self):
        t, r = self.tab, self.r
        for widget, value, name in (
                (t.tempSlider, 400, 'target_temp'),
                (t.tempSpinBox, 410, 'target_temp'),
                (t.fanSlider, 6, 'fan_speed'),
                (t.fanSpeedSpinBox, 7, 'fan_speed'),
                (t.sectTimeSlider, 120, 'time_remaining')):
            widget.setValue(value)
            self.assertEqual(getattr(r, name), value)
        self.assertEqual((t.tempSlider.value(), t.fanSlider.value()), (410, 7))
        for seconds in (90, 1200):
            t.sectTimeSpinBox.setTime(QtCore.QTime(0, 0, 0).addSecs(seconds))
            self.assertEqual(r.time_remaining, seconds)

    def test_section_labels(self):
        for seconds, text in ((0, '0:00'), (61, '1:01'), (65, '1:05'),
                              (600, '10:00')):
            self.assertEqual('%s:%s' % self.tab.calc_display_time(seconds),
                             text)

    def test_next_button_walks_through_the_recipe(self):
        self.load(step(350, 60), step(450, 50), COOLING)
        self.tab.startButton.click()
        seen = []
        for _ in range(3):
            self.tab.next_section()
            seen.append((self.r.state, self.r.target_temp))
        self.assertEqual(seen, [('roasting', 450), ('cooling', 150),
                                ('idle', 150)])

    def test_target_in_3d_has_its_own_rate(self):
        from openroast.views.graph3d import Roast3D
        nan = float('nan')
        # 10 degrees up every 30 seconds, then the cooling
        x = [s for n in range(12) for s in (30 * n, 30 * n + 30)] + [360, 540]
        y = [t for n in range(12) for t in (300 + 10 * n,) * 2] + [nan, nan]
        path = Roast3D.target_path(x, y)
        self.assertEqual((path[0][0], path[-1][0]), (0, 360))
        self.assertEqual((path[0][1], path[-1][1]), (300, 410))
        middle = [r for s, _, r in path if 120 < s < 240]
        self.assertTrue(all(17 < r < 23 for r in middle), middle)
        self.assertTrue(all(p == p for point in path for p in point))
        for x, y in (((), ()), ([0, 3], [250, 250]), ([0, 9], [nan, nan])):
            self.assertEqual(Roast3D.target_path(x, y), [])

    def test_more_time(self):
        self.load(step(350, 60), step(450, 60), COOLING)
        self.tab.update_data()
        self.assertFalse(self.tab.moreButton.isEnabled())
        self.tab.startButton.click()
        self.tab.update_data()
        self.tab.moreButton.click()
        self.assertEqual(self.r.time_remaining, 90)
        for _ in range(60):
            self.tab.moreButton.click()
        self.assertEqual(self.r.time_remaining, 900)

    def test_heat_again_right_after_the_drop(self):
        for button in ('startButton', 'moreButton'):
            self.r.idle()
            self.tab.clear_roast()
            self.load(step(350, 60), step(450, 60, 5), COOLING)
            self.tab.startButton.click()
            self.recipe.move_to_next_section()
            self.tab.update_data()
            self.recipe.move_to_next_section()
            self.assertEqual(self.r.state, 'cooling')
            self.tab.update_data()
            getattr(self.tab, button).click()
            self.assertEqual(
                (self.r.state, self.r.target_temp, self.r.fan_speed,
                 self.r.time_remaining, self.recipe.get_current_step_number()),
                ('roasting', 450, 5, 30, 1))
            self.recipe.move_to_next_section()      # and it cools afterwards
            self.assertEqual(self.r.state, 'cooling')

    def test_no_heat_again_later_or_after_a_fault(self):
        self.load(step(350, 60), COOLING)
        self.tab.startButton.click()
        self.tab.update_data()
        self.tab.coolButton.click()
        self.tab._heat = self.tab._heat[:3] + (time.monotonic() - 61,)
        self.tab.update_data()
        self.assertFalse(self.tab.moreButton.isEnabled())
        with mock.patch('openroast.views.roasttab.QtWidgets.QMessageBox') as box:
            self.tab.startButton.click()
        box.information.assert_called_once()
        self.assertEqual(self.r.state, 'cooling')
        self.tab._heat = self.tab._heat[:3] + (time.monotonic(),)
        self.r.fault = 'too hot'
        self.assertFalse(self.tab.can_heat_again())

    def test_shows_where_the_recipe_ends(self):
        self.load(step(350, 59), step(450, 59), COOLING)
        self.tab.update_data()
        titles = lambda: (self.tab.targetTempTitle.text(),      # noqa: E731
                          self.tab.totalTimeTitle.text())
        self.assertEqual(titles(), ('TARGET TEMP, ENDS AT 450',
                                    'TOTAL TIME, DROP AT 2:00'))
        self.tab.startButton.click()
        self.r.total_time, self.r.time_remaining = 40, 19
        self.tab.moreButton.setEnabled(True)
        self.tab.moreButton.click()
        self.tab.update_data()
        self.assertEqual(titles()[1], 'TOTAL TIME, DROP AT 2:30')
        # The controls follow the recipe at once, without waiting for a flag.
        self.r.target_temp, self.r.fan_speed = 444, 3
        self.tab.update_data()
        self.assertEqual((self.tab.tempSlider.value(),
                          self.tab.tempSpinBox.value(),
                          self.tab.targetTempLabel.text(),
                          self.tab.fanSlider.value()), (444, 444, '444', 3))
        self.tab.coolButton.click()
        self.tab.update_data()
        self.assertEqual(titles(), ('TARGET TEMP', 'TOTAL TIME'))

    def test_clear(self):
        self.load(step(350, 60), COOLING)
        self.tab.startButton.click()
        self.tab.clear_roast()
        self.assertFalse(self.recipe.check_recipe_loaded())
        self.assertEqual((self.r.target_temp, self.r.time_remaining), (150, 0))
        # Cleared in the middle of a roast: the beans are hot.
        self.recipe.move_to_next_section()
        self.assertEqual(self.r.state, 'cooling')
        self.r.time_remaining = 0
        self.recipe.move_to_next_section()
        self.assertEqual(self.r.state, 'idle')


class Graph(unittest.TestCase):
    """Events, phases, reference and saved roasts."""
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = mock.patch.dict(os.environ, HOME=home.name, USERPROFILE=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.home = home.name
        self.r = FakeRoaster()
        _, self.tab = build(self.r)
        self.tab.update_data()
        self.g = self.tab.graphWidget

    def run_for(self, seconds, state='roasting'):
        self.r.state = state
        self.tab.update_data()
        for _ in range(seconds):
            self.r.current_temp += 1 if state == 'roasting' else -1
            self.g.graph_tick()

    def saved(self):
        folder = self.g.roasts_folder()
        names = os.listdir(folder) if os.path.isdir(folder) else []
        return sorted(name for name in names if name.endswith('.csv'))

    def roast(self):
        for name, seconds in (('CHARGE', 20), ('DRY END', 50),
                              ('1C START', 30)):
            self.run_for(seconds)
            self.tab.eventButtons[name].click()
        self.run_for(20)
        self.run_for(30, 'cooling')
        self.r.state = 'idle'
        self.tab.update_data()

    def test_a_whole_roast(self):
        self.roast()
        self.assertEqual(self.g.events, {'CHARGE': 20, 'DRY END': 70,
                                         '1C START': 100, 'DROP': 120})
        self.assertEqual(self.g.phaseLabel.text(),
                         'DRY 0:50 50%  BROWN 0:30 30%  DEV 0:20 20%')
        self.assertEqual(len(self.saved()), 1)

    def test_saved_roast_becomes_the_reference(self):
        self.roast()
        path = os.path.join(self.g.roasts_folder(), self.saved()[0])
        curve = list(self.g.graphYValueList)
        self.tab.clear_roast_tab_gui()
        self.assertEqual(len(self.saved()), 1)      # not saved twice
        self.assertFalse(any(b.isChecked()
                             for b in self.tab.eventButtons.values()))
        self.g.load_reference(path)
        seconds, temps, events = self.g.reference
        self.assertEqual(events, {'CHARGE': 20, 'DRY END': 70,
                                  '1C START': 100, 'DROP': 120})
        self.assertTrue(all(abs(a - b) < .01 for a, b in zip(temps, curve)))
        self.run_for(35)
        self.tab.eventButtons['CHARGE'].click()     # 15 seconds later
        self.assertEqual(self.g._aligned_reference()[0][0], seconds[0] + 15)
        self.assertIn('vs REF', self.g.readoutLabel.text())
        self.g.graphFigure.canvas.draw()

    def test_marks_can_be_removed(self):
        button = self.tab.eventButtons['1C START']
        button.click()                              # nothing to mark yet
        self.assertFalse(button.isChecked())
        self.run_for(10)
        button.click()
        self.assertTrue(button.isChecked())
        button.click()
        self.assertFalse(button.isChecked())
        self.assertEqual(self.g.events, {})

    def test_heat_again_after_cooling_removes_drop(self):
        self.run_for(10)
        self.run_for(5, 'cooling')
        self.assertIn('DROP', self.g.events)
        self.run_for(5)
        self.assertNotIn('DROP', self.g.events)

    def test_short_roasts_are_not_saved(self):
        self.run_for(30)
        self.r.state = 'idle'
        self.tab.update_data()
        self.tab.clear_roast_tab_gui()
        self.assertEqual(self.saved(), [])

    def test_unwritable_folder_does_not_disturb_the_roast(self):
        with open(os.path.join(self.home, 'Documents'), 'w'):
            pass
        self.roast()
        self.assertIn('DROP', self.g.events)

    def test_old_and_wrong_files(self):
        path = os.path.join(self.home, 'x.csv')
        for text, good in (
                ('Seconds,Temperature\n0,150\n1,151\n', True),
                ('Seconds,Temperature,Smoothed,RoR\n0,150,,\n1,9,151.0,\n',
                 True),
                ('', False), ('a,b\n1,2\n', False),
                ('Seconds,Temperature\n0,x\n', False)):
            with open(path, 'w') as f:
                f.write(text)
            self.g.clear_reference()
            with mock.patch.object(QtWidgets.QFileDialog, 'getOpenFileName',
                                   return_value=(path, '')), \
                    mock.patch.object(QtWidgets.QMessageBox,
                                      'warning') as warning:
                self.g.open_reference()
            self.assertEqual((self.g.reference is not None, warning.called),
                             (good, not good), text)

    def test_3d_view(self):
        self.g.viewButtons['3D'].click()        # nothing to show
        self.tab.grab()
        self.g.set_recipe('Peru, City')
        self.roast()
        self.tab.clear_roast_tab_gui()
        folder = self.g.roasts_folder()
        for name in ('x.csv', 'notes.txt'):
            with open(os.path.join(folder, name), 'w') as f:
                f.write('no roast')
        self.g.set_recipe('Peru, dark')         # the same bean
        self.g.show_view('3D')
        self.run_for(20)
        self.g.append_x(None)
        self.g.graph_draw()
        view = self.g.view3d
        self.assertIsNotNone(view._now)
        (name, path, marks, _), = view._others
        self.assertRegex(name, r'^\d\d-\d\d \d\d:\d\d$')
        self.assertEqual(max(second for second, _, _ in path), 119)  # the drop
        self.assertEqual(sorted(marks), ['1C START', 'CHARGE', 'DROP', 'DRY END'])
        self.g.load_reference(os.path.join(folder, [
            n for n in self.saved() if n[0] == '2'][0]))
        self.run_for(100)
        self.assertEqual([o[0] for o in view._others], ['REF', name])
        self.r.time_remaining = 90
        for _ in range(3):
            self.tab.update_data()
        self.assertTrue(view._projected)
        self.assertIn(self.r.target_temp, view._target_for[1])
        view.resize(400, 300)
        with mock.patch('logging.exception') as failed:
            for view.yaw in range(0, 360, 15):
                for view.pitch in (5, 80):
                    view.grab()
            failed.assert_not_called()
        self.g.viewButtons['DETAIL'].click()

    def test_standard_view_is_the_curve_alone(self):
        self.roast()
        self.g.viewButtons['STANDARD'].click()
        self.g.graphFigure.canvas.draw()
        lines = [l for a in self.g.graphFigure.axes if a.get_visible()
                 for l in a.lines if l.get_visible() and len(l.get_xdata())]
        self.assertEqual(lines, [self.g.tempLine])
        height = self.g.graphAxes.get_position().height
        self.g.viewButtons['DETAIL'].click()
        self.assertLess(self.g.graphAxes.get_position().height, height)
        self.assertTrue(self.g.rorAxes.get_visible())
        self.assertTrue(self.g._marks)

    def test_axes_stay_put(self):
        """For a whole roast, in each view, and nothing turns by itself."""
        view, seen = self.g.view3d, set()
        self.g.set_length(600)
        for name in ('STANDARD', 'DETAIL', '3D', 'DETAIL') * 8:
            self.g.viewButtons[name].click()
            self.run_for(12)
            seen.add((self.g.graphAxes.get_xlim(), self.g.graphAxes.get_ylim(),
                      self.g.rorAxes.get_ylim()))
            if name == '3D':
                seen.add((view.minutes, view.low, view.high, view.fastest,
                          view.yaw, view.pitch))
        self.assertEqual(len(seen), 2)
        self.assertEqual(self.g.graphAxes.get_xlim(), (0, 720))

    def test_axes_make_room_for_what_is_outside(self):
        self.g.set_length(840)
        self.assertEqual(self.g.graphAxes.get_xlim(), (0, 840))
        self.r.current_temp = 540
        self.run_for(20)
        self.assertGreater(self.g.graphAxes.get_ylim()[1], 560)

    def test_steps_of_a_recipe_do_not_swing_the_path(self):
        """The rate jumps between 10 and 90 deg/min every 45 seconds."""
        view, temp, temps = self.g.view3d, 200.0, []
        for second in range(540):
            temp += (90 if second // 45 % 2 else 10) / 60.0
            temps.append(temp)
        path, _, _ = view.path(list(range(540)), temps, {})
        rates = [r for s, _, r in path if 90 < s < 450]
        self.assertLess(max(rates) - min(rates), 25)
        self.assertAlmostEqual(sum(rates) / len(rates), 50, delta=8)

    def test_missing_readings_and_hover(self):
        self.g.append_x(None)
        self.g.mark('CHARGE')
        self.g._mouse_moved(types.SimpleNamespace(inaxes=self.g.graphAxes,
                                                  xdata=40))
        self.assertIn('--', self.g.readoutLabel.text())
        self.g.graphFigure.canvas.draw()


class WithSR900(unittest.TestCase):
    """The same through the real driver and the simulated machine."""
    def setUp(self):
        self.m = Machine(SCALE)
        self.r = sr900.SR900(lambda: SimLink(self.m), SCALE)
        self.addCleanup(self.r.disconnect)
        self.recipe, self.tab = build(self.r)
        self.r.set_state_transition_func(self.recipe.move_to_next_section)
        self.r.auto_connect()
        self.wait(lambda: self.r.connected, 40)

    def wait(self, condition, seconds):
        end = time.monotonic() + seconds * SCALE
        while not condition():
            self.assertLess(time.monotonic(), end, self.m.log)
            self.tab.update_data()
            time.sleep(.005)

    def test_no_heat_after_cool(self):
        self.recipe.load_recipe_json(
            {'steps': [step(350, 60), step(450, 120), COOLING]})
        self.tab.load_recipe_into_roast_tab()
        self.tab.update_data()
        self.tab.startButton.click()
        self.wait(lambda: self.m.heat > 1, 20)
        self.tab.coolButton.click()
        self.wait(lambda: self.m.cooling, 10)
        end = time.monotonic() + 230 * SCALE
        while time.monotonic() < end:
            self.tab.update_data()
            self.assertEqual(self.m.heat, 0)
            time.sleep(.005)
        self.assertEqual(self.m.log.count('start'), 1)
        self.wait(lambda: self.r.get_roaster_state() == 'idle', 400)

    def test_bundled_recipe_runs_all_steps(self):
        root = os.path.join(os.path.dirname(openroast.__file__), 'static')
        name = glob.glob(root + '/Recipes/**/fast-rise_v2.json',
                         recursive=True)[0]
        with open(name, encoding='utf-8') as f:
            steps = json.load(f)['steps']
        self.recipe.load_recipe_json({'steps': steps})
        self.tab.load_recipe_into_roast_tab()
        self.tab.update_data()
        self.tab.startButton.click()
        seen = []

        def note():
            now = self.recipe.get_current_step_number()
            if now not in seen:
                seen.append(now)
            return len(seen) == len(steps)

        self.wait(note, sum(s['sectionTime'] for s in steps) + 60)
        self.assertEqual(seen, list(range(len(steps))))
        self.wait(lambda: self.m.cooling, 10)
        self.assertEqual(self.m.log.count('start'), 1)


@unittest.skipIf(sys.platform == 'win32', 'the simulated SR700 needs fork')
class WithSR700(unittest.TestCase):
    """The simulated SR700, whose clock runs in real time."""
    def test_no_heat_after_cool(self):
        method = multiprocessing.get_start_method(allow_none=True)
        multiprocessing.set_start_method('fork', force=True)
        self.addCleanup(multiprocessing.set_start_method, method, force=True)
        from openroast.freshroastsr700_mock import freshroastsr700
        r = freshroastsr700(thermostat=True)
        self.addCleanup(r.disconnect)
        recipe, tab = build(r)
        r.set_state_transition_func(recipe.move_to_next_section)
        r.auto_connect()
        end = time.monotonic() + 30
        while not r.connected:
            self.assertLess(time.monotonic(), end, 'did not connect')
            time.sleep(.1)
        tab.update_data()
        recipe.load_recipe_json({'steps': [step(350, 3), step(450, 60)]})
        tab.load_recipe_into_roast_tab()
        tab.startButton.click()
        with mock.patch('openroast.controllers.recipe.COOL_SECONDS', 5):
            tab.coolButton.click()
        states = []
        for _ in range(90):
            states.append(r.get_roaster_state())
            time.sleep(.1)
        self.assertNotIn('roasting', states)
        self.assertEqual(states[-1], 'idle')


class Menu(unittest.TestCase):
    def test_cool_pulses_is_applied_and_remembered(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        ini = os.path.join(folder.name, 'settings.ini')
        fake = mock.patch.object(roasters, '_settings', lambda: QtCore.QSettings(
            ini, QtCore.QSettings.Format.IniFormat))
        fake.start()
        self.addCleanup(fake.stop)
        roaster = FakeRoaster()
        roaster.cool_pulses = False
        window = MainWindow(Recipe(roaster, None), roaster)
        self.assertFalse(window.coolPulsesAct.isChecked())
        for on in (True, False, True):
            window.coolPulsesAct.trigger()
            self.assertEqual((roaster.cool_pulses, roasters.sr700_cool_pulses()),
                             (on, on))
        self.assertTrue(MainWindow(Recipe(roaster, None),
                                   roaster).coolPulsesAct.isChecked())
        del roaster.cool_pulses             # an SR900
        self.assertFalse(MainWindow(Recipe(roaster, None),
                                    roaster).coolPulsesAct.isEnabled())


class Editor(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = mock.patch.dict(os.environ, HOME=home.name, USERPROFILE=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.path = os.path.join(home.name, 'Documents', 'Openroast', 'Recipes',
                                 'My Recipes', 'Kenya.json')

    def new(self, creator):
        editor = RecipeEditor()
        editor.recipeName.setText('Kenya')
        editor.recipeCreator.setText(creator)
        return editor

    def creator(self):
        with open(self.path) as f:
            return json.load(f)['creator']

    def test_recipe_needs_a_name(self):
        for name in ('', '  ', '...', '咖啡'):
            editor = RecipeEditor()
            editor.recipeName.setText(name)
            with mock.patch.object(QtWidgets.QMessageBox, 'warning') as warn:
                editor.save_recipe()
            warn.assert_called_once()
        self.assertFalse(os.path.exists(os.path.dirname(self.path)))

    def test_last_step_cannot_be_deleted(self):
        editor = RecipeEditor()
        with mock.patch.object(QtWidgets.QMessageBox, 'exec') as shown:
            editor.delete_recipe_step(0)
        shown.assert_called_once()
        self.assertEqual(editor.recipeSteps.rowCount(), 1)

    def test_new_recipe_asks_before_replacing(self):
        buttons = QtWidgets.QMessageBox.StandardButton
        with mock.patch.object(QtWidgets.QMessageBox, 'question') as ask:
            first = self.new('first')
            first.save_recipe()
            first.save_recipe()             # its own file
            ask.assert_not_called()
            ask.return_value = buttons.No
            self.new('second').save_recipe()
            self.assertEqual(self.creator(), 'first')
            ask.return_value = buttons.Yes
            self.new('second').save_recipe()
            self.assertEqual(self.creator(), 'second')
            self.assertEqual(ask.call_count, 2)
            RecipeEditor(recipeLocation=self.path).save_recipe()
            self.assertEqual(ask.call_count, 2)


if __name__ == '__main__':
    unittest.main()
