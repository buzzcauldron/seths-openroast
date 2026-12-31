# -*- coding: utf-8 -*-
"""Alarms, notes, beans, Artisan files and the second thermometer."""
import csv
import io
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from unittest import mock

import numpy as np

try:
    import pty
    import tty
except ImportError:         # Windows
    pty = None

from tests.test_roasttab import FakeRoaster, app, build
from openroast import artisan
from openroast import awake
from openroast import page3d
from openroast import (alarms, analysis, phone, projection, roasters, sr700,
                       store, suggest, thermometer, tuning)
from openroast.alarms import Alarm, Alarms
from openroast.controllers.recipe import validate_recipe
from openroast.qt import QtCore, QtWidgets
from openroast.views import graph3d, roastdialogs
from openroast.views.mainwindow import MainWindow


class Home(unittest.TestCase):
    """With a home folder and settings of its own."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        for patch in (
                mock.patch.dict(os.environ, HOME=self.home,
                                USERPROFILE=self.home, OPENROAST_MOCK='0'),
                mock.patch.object(roasters, '_settings',
                                  lambda: QtCore.QSettings(
                                      os.path.join(self.home, 'settings.ini'),
                                      QtCore.QSettings.Format.IniFormat)),
                mock.patch.object(QtWidgets.QApplication, 'beep')):
            patch.start()
            self.addCleanup(patch.stop)

    def warned(self):
        return mock.patch.object(QtWidgets.QMessageBox, 'warning')


def alog(**changes):
    roast = dict(mode='F', timex=[0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5],
                 temp1=[400.] * 8, temp2=[300., 301, 302, -1, 304, 305, 306, 307],
                 timeindex=[-1, 0, 0, 0, 0, 0, 0, 0])
    roast.update(changes)
    return repr(roast)


class Artisan(unittest.TestCase):
    def test_events_have_the_right_places(self):
        _, _, events = analysis.read_alog(alog(
            timeindex=[0, 1, 2, 3, 4, 5, 6, 7]))
        self.assertEqual(events, {
            'CHARGE': .5, 'DRY END': 1.5, '1C START': 2.5, '1C END': 3.5,
            '2C START': 4.5, 'DROP': 6.5})
        self.assertEqual(analysis.read_alog(alog())[2], {})
        self.assertEqual(analysis.read_alog(alog(timeindex=None))[2], {})

    def test_missing_readings_are_left_out(self):
        seconds, temps, _ = analysis.read_alog(alog())
        self.assertEqual(len(seconds), 7)
        self.assertNotIn(-1, temps)

    def test_units(self):
        celsius = [100., 150, 200, 210, 215, 220, 221, 222]
        for mode in ('C', None):
            temps = analysis.read_alog(alog(mode=mode, temp2=celsius))[1]
            self.assertEqual(temps[0], 212)
        self.assertEqual(analysis.read_alog(alog(mode=None))[1][0], 300)

    def test_air_if_there_are_no_beans(self):
        self.assertEqual(analysis.read_alog(alog(temp2=[-1] * 8))[1][0], 400)

    def test_nothing_is_executed_and_nonsense_is_refused(self):
        for text in ('', '[]', '{}', '__import__("os").getcwd()', '(' * 5000,
                     alog(timex=[]), alog(temp1=[], temp2=[])):
            with self.assertRaises(analysis.UNREADABLE):
                analysis.read_alog(text)

    def test_json(self):
        text = json.dumps(dict(timex=[0, 1, 2], temp2=[300, 301, 302]))
        self.assertEqual(analysis.read_alog(text)[0], [0, 1, 2])


class Even(unittest.TestCase):
    def test_line_ends_and_gaps_stay(self):
        nan = float('nan')
        line = [float(i) for i in range(50)]
        for a, b in zip(analysis.even(line), line):
            self.assertAlmostEqual(a, b)
        self.assertEqual(analysis.even([]), [])
        steps = analysis.even([300.0 + i // 5 * 5 for i in range(60)])
        self.assertLess(max(b - a for a, b in zip(steps[8:-9], steps[9:-8])), 2)
        gap = analysis.even([1.0, 1.0, nan, nan, 5.0, 5.0, 5.0])
        self.assertEqual([v for v in gap if v == v], [1, 1, 5, 5, 5])
        self.assertNotEqual(gap[2], gap[2])


class AlarmRules(unittest.TestCase):
    def run_curve(self, book, temps, events=None, first=1):
        """Return [(second, text)] of the alarms."""
        return [(second, a.text)
                for second, temp in enumerate(temps, first)
                for a in book.check(second, temp, {
                    n: s for n, s in (events or {}).items() if s <= second})]

    def book(self, *rules):
        book = Alarms()
        book.rules = [Alarm(*r) for r in rules]
        return book

    def test_each_kind_once(self):
        book = self.book(('TEMP', 305, 'ALERT', 'temp'),
                         ('START', 4, 'ALERT', 'start'),
                         ('1C START', 3, 'ALERT', 'crack'),
                         ('2C START', 0, 'ALERT', 'never'))
        self.assertEqual(
            self.run_curve(book, range(300, 320), {'1C START': 10}),
            [(4, 'start'), (6, 'temp'), (13, 'crack')])

    def test_preheating_does_not_use_up_a_temperature(self):
        book = self.book(('TEMP', 350, 'ALERT', 'x'))
        temps = list(range(340, 360)) + [360] * 5 + [300] * 5 + list(
            range(300, 360))
        due = self.run_curve(book, temps, {'CHARGE': 22})
        self.assertEqual([s for s, _ in due], [11, 81])

    def test_temperature_counts_again_when_heat_goes_on(self):
        book = self.book(('TEMP', 350, 'COOL', 'x'))
        self.assertEqual(len(self.run_curve(book, [340, 351, 352])), 1)
        book.heat_starts()
        self.assertEqual(len(self.run_curve(book, [355, 356], first=4)), 1)

    def test_missing_readings(self):
        book = self.book(('TEMP', 305, 'ALERT', 'x'))
        nan = float('nan')
        self.assertEqual(self.run_curve(book, [nan, 300, nan, nan, 310]),
                         [(5, 'x')])

    def test_a_mark_set_again(self):
        book = self.book(('1C START', 1, 'ALERT', 'x'))
        self.assertTrue(book.check(5, 300, {'1C START': 4}))
        self.assertFalse(book.check(6, 300, {}))
        self.assertTrue(book.check(9, 300, {'1C START': 8}))

    def test_values(self):
        for when, text, value in (('TEMP', '400', 400), ('START', '1:30', 90),
                                  ('START', '45', 45), ('CHARGE', ':05', 5)):
            self.assertEqual(alarms.parse_value(when, text), value)
        for when, text in (('TEMP', '20'), ('TEMP', '4:00'), ('START', '1:75'),
                           ('START', ''), ('START', '-5'), ('START', '99:00')):
            with self.assertRaises(ValueError):
                alarms.parse_value(when, text)


class WithTab(Home):
    def setUp(self):
        super().setUp()
        self.r = FakeRoaster()
        _, self.tab = build(self.r)
        self.tab.update_data()
        self.g = self.tab.graphWidget

    def run_for(self, seconds):
        self.r.state = 'roasting'
        self.tab.update_data()
        for _ in range(seconds):
            self.r.current_temp += 1
            self.g.graph_tick()

    def finish(self):
        self.r.state = 'idle'
        self.tab.update_data()

    def load(self, **more):
        self.tab.recipes.load_recipe_json(dict(roastName='Peru, City', steps=[
            dict(targetTemp=250, sectionTime=30, fanSpeed=9),
            dict(targetTemp=400, sectionTime=30, fanSpeed=6),
            dict(cooling=True, sectionTime=60, fanSpeed=9)], **more))
        self.tab.load_recipe_into_roast_tab()

    def fans(self):
        return [s['fanSpeed']
                for s in self.tab.recipes.get_current_recipe()['steps']]

    def test_green_coffee_sets_the_fan(self):
        self.load()
        self.assertEqual(self.fans(), [9, 6, 9])
        self.assertNotIn('green', self.g.notes)
        self.tab.green.setValue(5)
        self.assertEqual(self.fans(), [9, 7, 9])
        self.assertEqual(self.g.notes['green'], '142')
        self.tab.green.setValue(3)          # from the recipe, not from 5 oz
        self.assertEqual(self.fans(), [9, 6, 9])    # and never weaker
        self.assertEqual(self.r.fan_speed, 9)
        self.tab.green.setValue(6)
        self.load()                         # stays for the next recipe
        self.assertEqual(self.fans(), [9, 8, 9])
        self.tab.green.setValue(self.tab.green.minimum())
        self.assertEqual(self.fans(), [9, 6, 9])
        self.assertNotIn('green', self.g.notes)
        self.tab.green.setValue(5)
        self.load(batchOz=5)                # was made for that
        self.assertEqual(self.fans(), [9, 6, 9])

    def test_expected_marks(self):
        os.makedirs(store.roasts_folder(), exist_ok=True)

        def past(day, recipe, green, marks, target='300'):
            path = os.path.join(store.roasts_folder(), day + '_10-00-00.csv')
            with open(path, 'w') as f:
                f.write('Seconds,Temperature,Smoothed,RoR,Target,Event\n')
                for i in range(500):
                    f.write('%d,%d,%d,,%s,%s\n' % (i, i, i, target,
                                                   marks.get(i, '')))
            store.write_notes(path, dict(recipe=recipe, green=green,
                                         probes=2))
        past('2026-01-01', 'Java, lighter', '113.4',
             {20: 'CHARGE', 220: 'DRY END', 420: '1C START'})
        past('2026-01-02', 'Kenya, smooth', '113.4',
             {20: 'CHARGE', 100: 'DRY END'})
        self.load()
        self.tab.recipes.load_recipe_json(dict(
            self.tab.recipes.get_current_recipe(), roastName='Java, lighter'))
        self.assertEqual(self.tab.expected_marks(), {})
        self.run_for(1)
        self.assertEqual(self.tab.expected_marks(),
                         {'DRY END': 225, '1C START': 425})
        self.tab.green.setValue(6)          # 20 % later
        self.assertEqual(self.tab.expected_marks(),
                         {'DRY END': 265, '1C START': 505})
        shown = phone.snapshot(self.tab)['expects']
        self.assertEqual((shown[0], shown[-1]), ((25, 20), (595, 495)))
        self.g.events['DRY END'] = 240
        self.g.events['CHARGE'] = 10
        self.assertEqual(phone.snapshot(self.tab)['expected'],
                         {'1C START': 490})
        self.g.graphXValueList.clear()
        self.assertEqual(self.tab.expected_marks(), {})
        past('2026-01-03', 'Java, lighter', None, {9: 'CHARGE', 309: 'DRY END'})
        self.run_for(1)                     # its own come first
        found = store.marks_before('Java, lighter')
        self.assertEqual(found[0][:2], (None, {'DRY END': 300}))
        self.assertEqual(len(found[0][2]), 491)
        path = store.roasts()[0]            # a probe above the beans
        store.write_notes(path, dict(store.read_notes(path),
                                     probe='not in the beans'))
        self.assertEqual(store.marks_before('Java, lighter')[0][2], [])
        # A bean that is new: from any other, by how hot the recipe is.
        self.assertEqual(len(store.marks_before('Peru, City')), 1)
        self.assertEqual(store.marks_before('Peru, City')[0][3][0],
                         (-20, 300))    # not from the probe above the beans

    def test_the_same_heat_in_another_recipe(self):
        before = analysis.climb([(s, 300 + s // 30 * 10) for s in range(300)])
        self.assertEqual((len(before), before[0]), (10, (14.5, 300)))
        slower = [(s * 2, t) for s, t in before]
        for second, there in ((100, 200), (14.5, 29), (10, 24.5),
                              (300, 584.5)):
            self.assertAlmostEqual(
                analysis.when_as_hot(second, before, slower), there)
        # It never gets that hot.
        self.assertIsNone(analysis.when_as_hot(200, before, slower[:4]))

    def past_roast(self, day, green, crack, recipe='Java, lighter'):
        os.makedirs(store.roasts_folder(), exist_ok=True)
        path = os.path.join(store.roasts_folder(), day + '_10-00-00.csv')
        with open(path, 'w') as f:
            f.write('Seconds,Temperature,Smoothed,RoR,Target,Event\n')
            for i in range(crack + 60):
                f.write('%d,%d,%d,,300,%s\n' % (
                    i, i, i, {0: 'CHARGE', crack: '1C START'}.get(i, '')))
        store.write_notes(path, dict(recipe=recipe, green=green, probes=2))

    def test_the_time_for_an_ounce_is_learned(self):
        self.assertIsNone(store.time_per_ounce('Java, lighter'))
        self.past_roast('2026-01-01', '113.4', 400)
        self.past_roast('2026-01-02', '119', 440)       # nearly the same
        self.past_roast('2026-01-02', '170.1', 480, 'Java, smooth')
        self.assertIsNone(store.time_per_ounce('Java, lighter'))
        self.past_roast('2026-01-02', '170.1', 448)     # 6 % for each ounce
        self.assertAlmostEqual(store.time_per_ounce('Java, lighter'), .08)
        self.load()
        self.tab.recipes.load_recipe_json(dict(
            self.tab.recipes.get_current_recipe(), roastName='Java, lighter'))
        self.tab.green.setValue(6)
        self.tab.load_recipe_into_roast_tab()
        self.assertEqual(self.times()[0], round(30 * 1.16))
        self.past_roast('2026-01-03', '90', 470)        # fewer do not count
        self.assertAlmostEqual(store.time_per_ounce('Java, lighter'), .08)
        self.past_roast('2026-01-04', '198', 999)       # nonsense has limits
        self.assertLessEqual(store.time_per_ounce('Java, lighter'), .15)

    def test_behind(self):
        self.past_roast('2026-01-01', '113.4', 400)
        self.load()
        self.tab.recipes.load_recipe_json(dict(
            roastName='Java, lighter', steps=[
                dict(targetTemp=400, sectionTime=299, fanSpeed=9),
                dict(targetTemp=450, sectionTime=99, fanSpeed=6),
                dict(cooling=True, sectionTime=60, fanSpeed=9)]))
        self.tab.load_recipe_into_roast_tab()
        self.run_for(2)
        self.assertIsNone(self.tab.behind())
        self.g.events['CHARGE'] = 0
        self.g.graphXValueList[:] = range(1, 251)
        self.g.graphYValueList[:] = [245.0] * 250       # as it should be
        self.g.plan = [(300, 400), (400, 450), (460, None)]
        self.assertEqual(self.tab.behind(), (406, 400, 30))
        self.g.graphYValueList[:] = [265.0] * 250       # ahead
        self.assertIsNone(self.tab.behind())
        self.g.graphYValueList[:] = [205.0] * 250       # 45 seconds behind
        self.assertEqual(self.tab.behind(), (446, 400, 90))
        self.assertEqual(self.tab.extend(), 90)
        self.assertEqual(self.times(), [299, 189, 60])
        self.tab._extended = self.tab.MOST_EXTENDED     # not without end
        self.assertIsNone(self.tab.behind())
        self.tab._extended = 0
        self.g.plan = [(300, 400), (400, 450), (460, None)]
        self.g.events['1C START'] = 249
        self.assertIsNone(self.tab.behind())
        self.r.state = 'idle'
        self.tab.clear_roast_tab_gui()                  # only in that roast
        self.assertEqual(self.times(), [299, 99, 60])

    def test_a_small_batch_does_not_cover_the_probe(self):
        self.past_roast('2026-01-01', '113.4', 400)
        path = store.roasts()[0]
        with open(path) as f:
            text = f.read()
        with open(path, 'w') as f:
            f.write(text.replace('200,200,200,,300,', '200,200,200,,300,DRY END'))
        self.load()
        self.tab.recipes.load_recipe_json(dict(
            self.tab.recipes.get_current_recipe(), roastName='Java, lighter'))
        self.tab.load_recipe_into_roast_tab()
        self.tab.green.setValue(3)
        self.run_for(2)
        self.g.events['CHARGE'] = 0
        self.tab.expected_marks()
        self.assertEqual(self.tab.expected_curve()[0][1], 0)
        self.g.graphXValueList[:] = range(1, 251)
        self.g.graphYValueList[:] = [t - 20.0 for t in range(1, 251)]
        self.g.events['DRY END'] = 200
        self.assertEqual(self.tab.expected_curve()[0][1], -20)
        self.tab.green.setValue(4)              # no excuse with as many beans
        self.assertEqual(self.tab.expected_curve()[0][1], 0)
        # The guide is the latest of about that weight.
        self.past_roast('2026-01-02', '113.4', 410)
        self.past_roast('2026-01-03', '198', 420)
        self.tab._expected = None, []
        self.tab.expected_marks()
        self.assertEqual(self.tab._guide()[1]['1C START'], 410)
        self.tab.green.setValue(6.5)
        self.assertEqual(self.tab._guide()[1]['1C START'], 420)

    def test_more_time_after_first_crack(self):
        self.tab.alarms.rules = [Alarm('1C START', 40, alarms.COOL, '')]
        self.load()
        self.run_for(5)
        self.tab.eventButtons['1C START'].click()
        self.assertEqual(self.tab.cools_at(), 45)
        self.tab.moreButton.click()
        self.assertEqual(self.tab.cools_at(), 75)
        for _ in range(20):
            self.tab.moreButton.click()
        self.assertLessEqual(self.tab.cools_at(), 5 + 240)
        self.tab.alarms.reset()
        self.assertEqual(self.tab.alarms.cools_after_crack(), 40)

    def times(self):
        return [s['sectionTime']
                for s in self.tab.recipes.get_current_recipe()['steps']]

    def test_green_coffee_sets_the_time(self):
        self.load()
        was = self.times()
        self.tab.green.setValue(6)
        self.assertEqual(self.times(), [round(was[0] * 1.2),
                                        round(was[1] * 1.2), was[2]])
        self.tab.green.setValue(2)
        self.assertEqual(self.times()[0], was[0])
        self.tab.green.setValue(self.tab.green.minimum())
        self.assertEqual(self.times(), was)
        self.run_for(5)                     # only what is still to come
        left = self.r.time_remaining
        self.tab.green.setValue(6)
        self.tab.green.setValue(6.5)
        self.assertEqual(self.times(), [was[0], round(was[1] * 1.25), was[2]])
        self.assertEqual(self.r.time_remaining, left)
        self.r.state = 'idle'
        self.tab.clear_roast_tab_gui()      # the next roast: all of it
        self.assertEqual(self.times()[0], round(was[0] * 1.25))
        # What is planned after first crack does not depend on the weight.
        self.run_for(1)
        self.tab.recipes.replace_rest([
            dict(targetTemp=450, sectionTime=50, fanSpeed=6),
            dict(cooling=True, sectionTime=60, fanSpeed=9)])
        self.tab.recipes.set_batch(6.5)
        self.assertEqual(self.times()[1:], [50, 60])

    def test_green_coffee_during_a_roast(self):
        self.load()
        self.run_for(5)
        self.r.fan_speed = 7                # by hand
        self.tab.green.setValue(5)
        self.assertEqual((self.r.fan_speed, self.r.state), (7, 'roasting'))
        self.tab.next_section()
        self.assertEqual(self.r.fan_speed, 7)
        self.tab.recipes.replace_rest([
            dict(targetTemp=450, sectionTime=9, fanSpeed=6),
            dict(cooling=True, sectionTime=60, fanSpeed=9)])
        self.assertEqual(self.fans(), [9, 7, 7, 9])

    def test_too_much_green_coffee(self):
        self.load()
        self.tab.green.setValue(7)
        box = QtWidgets.QMessageBox
        for answer, state in ((box.StandardButton.Cancel, 'idle'),
                              (box.StandardButton.Yes, 'roasting')):
            with mock.patch.object(box, 'warning', return_value=answer):
                self.tab.start_roast()
            self.assertEqual(self.r.state, state)

    def by_hand(self):
        """In the second step of a roast, at 300 degrees."""
        self.tab.recipes.load_recipe_json(dict(roastName='Peru, City', steps=[
            dict(targetTemp=t, sectionTime=s, fanSpeed=f) for t, s, f in (
                (250, 30, 9), (300, 30, 8), (350, 30, 7), (400, 30, 6))] + [
            dict(cooling=True, sectionTime=60, fanSpeed=9)]))
        self.tab.load_recipe_into_roast_tab()
        self.r.current_temp, self.r.heater_level = 240, 5
        self.run_for(60)
        self.tab.next_section()
        self.r.time_remaining = 20
        self.tab.manualButton.click()

    def test_manual_heat(self):
        self.by_hand()
        self.assertEqual((self.r.manual_level, self.r.fan_speed), (5, 8))
        self.assertEqual(self.r.time_remaining, 180)    # 82 would be short
        self.tab.heatSlider.setValue(7)
        self.assertEqual((self.r.manual_level, self.tab.heatSpinBox.value()),
                         (7, 7))
        self.assertTrue(self.tab.tempSlider.isHidden())
        self.assertFalse(self.tab.heatSlider.isHidden())
        self.tab.next_section()                         # does nothing
        self.assertEqual((self.r.state, self.r.manual_level), ('roasting', 7))
        self.r.current_temp = 340
        for _ in range(12):
            self.g.graph_tick()
        self.tab.update_data()
        self.assertEqual(self.r.target_temp, 340)
        self.assertTrue(self.g._projected)
        self.assertIs(self.g.notes['manual'], True)
        self.tab.manualButton.click()                   # to the third step
        self.assertIsNone(self.r.manual_level)
        self.assertEqual((self.r.target_temp, self.r.fan_speed, self.r.state),
                         (350, 7, 'roasting'))

    def test_manual_heat_ends(self):
        for end, state in ((self.tab.coolButton.click, 'cooling'),
                           (self.r.idle, 'idle'), (None, 'cooling')):
            self.tab.clear_roast()
            self.r.state = 'idle'
            self.by_hand()
            if end:
                end()
            else:
                self.r.time_remaining = 0
                self.tab.recipes.move_to_next_section()
            for _ in range(3):
                self.tab.update_data()
            self.assertEqual(self.r.state, state)
            self.assertIsNone(self.r.manual_level)
            self.assertFalse(self.tab.manualButton.isChecked())
            self.assertFalse(self.tab.tempSlider.isHidden())
            self.assertTrue(self.tab.heatSlider.isHidden())

    def test_manual_heat_without_a_recipe(self):
        self.tab.manualButton.click()
        self.assertEqual(self.r.state, 'idle')
        self.tab.heatSpinBox.setValue(3)
        self.tab.startButton.click()
        self.assertEqual((self.r.state, self.r.manual_level,
                          self.r.time_remaining), ('roasting', 3, 720))
        self.r.time_remaining = 0
        self.tab.recipes.move_to_next_section()
        self.assertEqual(self.r.state, 'cooling')
        self.tab.update_data()
        self.tab.manualButton.click()                   # not while cooling
        self.assertIsNone(self.r.manual_level)

    def test_heat_goes_on_until_the_alarm_after_first_crack(self):
        self.tab.alarms.rules = [Alarm('1C START', 40, alarms.COOL, '')]
        self.load()                         # 30 s, 30 s, then cools
        self.r.state = 'roasting'
        cooled = None
        for second in range(1, 200):
            self.r.current_temp += 1
            self.g.graph_tick()
            self.tab.update_data()
            if second == 50:
                self.tab.eventButtons['1C START'].click()
                self.assertIn('Cools at 1:30', self.tab.alarmButton.text())
            if self.r.state == 'cooling':
                cooled = second
                break
            if self.r.time_remaining > 0:
                self.r.time_remaining -= 1
            else:
                self.tab.recipes.move_to_next_section()
        self.assertIn(cooled, (90, 91))
        self.tab.recipes.heat_at_least(500)
        self.assertLess(self.r.time_remaining, 200)     # not while it cools

    def test_a_recipe_has_its_own_time_after_first_crack(self):
        self.tab.alarms.rules = [Alarm('1C START', 135, alarms.COOL, ''),
                                 Alarm('1C START', 5, 'ALERT', 'look')]
        self.load()
        recipe = self.tab.recipes.get_current_recipe()
        self.tab.recipes.load_recipe_json(dict(recipe, coolAfterCrack=20))
        self.r.state = 'roasting'
        cooled = None
        for second in range(1, 200):
            self.r.current_temp += 1
            self.g.graph_tick()
            self.tab.update_data()
            if second == 50:
                self.tab.eventButtons['1C START'].click()
                self.assertIn('Cools at 1:10', self.tab.alarmButton.text())
                self.assertEqual(phone.snapshot(self.tab)['cools'], 70)
            if self.r.state == 'cooling':
                cooled = second
                break
            self.r.time_remaining = max(0, self.r.time_remaining - 1)
            if not self.r.time_remaining:
                self.tab.recipes.move_to_next_section()
        self.assertIn(cooled, (70, 71))
        self.assertEqual(len(self.tab.alarms.rules), 2)     # still the user's
        self.tab.green.setValue(6)
        self.tab.use_after_crack()
        self.assertEqual(self.tab.alarms.cools_after_crack(), 24)
        for bad in (None, -5, 9999, '20', True):
            self.tab.recipes.load_recipe_json(dict(recipe, coolAfterCrack=bad))
            self.tab.use_after_crack()
            self.assertEqual(self.tab.alarms.cools_after_crack(), 135)

    def test_without_a_mark_the_recipe_ends_as_planned(self):
        self.tab.alarms.rules = [Alarm('1C START', 40, alarms.COOL, '')]
        self.load()
        self.run_for(5)
        self.tab.next_section()
        self.r.time_remaining = 3
        self.tab.update_data()
        self.assertEqual(self.r.time_remaining, 3)

    def test_space_bar_cools(self):
        import importlib
        QTest = importlib.import_module(
            QtCore.__name__.split('.')[0] + '.QtTest').QTest
        space = QtCore.Qt.Key.Key_Space
        self.load()
        self.tab.show()
        self.tab.activateWindow()
        app.processEvents()
        QTest.keyClick(self.tab, space)
        self.assertEqual(self.r.state, 'idle')          # starts nothing
        for used in (self.tab.startButton, self.tab.moreButton,
                     self.tab.green, self.tab.fanSpeedSpinBox,
                     self.tab.sectTimeSpinBox, self.tab.fanSlider):
            self.r.state = 'roasting'
            self.tab.update_data()
            used.setFocus()
            QTest.keyClick(app.focusWidget() or self.tab, space)
            self.assertEqual(self.r.state, 'cooling', used)
            self.tab.update_data()
            self.r.time_remaining = 100
            QTest.keyClick(app.focusWidget() or self.tab, space)
            self.assertEqual((self.r.state, self.r.time_remaining),
                             ('cooling', 100), used)

    def test_heat_and_fan_lines(self):
        self.r.heater_level, self.r.fan_speed = 6, 9
        self.run_for(60)
        self.g.show_view('DETAIL')
        self.assertEqual(len(self.g.heatLine.get_xdata()), 0)
        click = types.SimpleNamespace(
            position=lambda: types.SimpleNamespace(y=lambda: 15))
        self.tab.status.mousePressEvent(click)
        self.assertEqual(len(self.g.heatLine.get_xdata()), 60)
        self.assertAlmostEqual(self.g.heatLine.get_ydata()[-1],
                               6 / 9 * self.g.LEVELS_HIGH)
        self.assertAlmostEqual(self.g.fanLine.get_ydata()[-1],
                               self.g.LEVELS_HIGH)
        self.g.show_view('STANDARD')
        self.assertEqual(len(self.g.heatLine.get_xdata()), 0)
        self.g.show_view('DETAIL')
        self.tab.status.mousePressEvent(click)
        self.assertEqual(len(self.g.fanLine.get_xdata()), 0)

    def test_zones(self):
        self.assertEqual(analysis.zones({}, 100), [('DRY', 0, 100)])
        self.assertEqual(analysis.zones({'1C START': 90}, 100), [])
        marks = {'CHARGE': 20, 'DRY END': 60, '1C START': 90, 'DROP': 95}
        self.assertEqual(analysis.zones(marks, 100),
                         [('DRY', 20, 60), ('BROWN', 60, 90)])
        self.run_for(100)
        self.g.show_view('DETAIL')
        self.g.events.update(marks)
        self.g.graph_draw()
        before = len(self.g._marks)
        self.g.toggle_zones()
        self.assertEqual(len(self.g._marks), before + 2)
        self.g.toggle_zones()
        self.assertEqual(len(self.g._marks), before)

    def test_manual_heat_after_a_crash(self):
        self.by_hand()
        self.tab.keep_session()
        session = store.read_session()
        self.assertEqual(session['step'], 3)            # then only cooling

    def test_extension_tube(self):
        self.load()
        self.tab.green.setValue(7)
        self.assertTrue(self.tab.too_much())
        roasters.save_extension_tube(True)
        self.assertFalse(self.tab.too_much())
        self.assertEqual(self.fans(), [9, 9, 9])
        with self.warned() as warned:
            self.tab.start_roast()
        self.assertFalse(warned.called)
        self.tab.update_data()
        self.assertIs(self.g.notes['tube'], True)
        self.tab.green.setValue(7.5)
        self.assertTrue(self.tab.too_much())

    def test_green_coffee_comes_back_with_the_roast(self):
        self.load()
        self.tab.green.setValue(5)
        self.run_for(20)
        self.tab.keep_session()
        session = store.read_session()
        self.r = FakeRoaster()
        _, tab = build(self.r)
        tab.restore(session)
        self.assertEqual(tab.ounces(), 5)

    def test_two_probes(self):
        graph = self.tab.graphWidget
        probe = self.tab.thermometer = types.SimpleNamespace(
            active=True, temp=300, two=False, second=350, stop=lambda: None)
        self.run_for(30)
        self.assertAlmostEqual(graph.airValueList[-1], self.r.current_temp,
                               delta=5)
        self.assertEqual(len(graph.roasterLine.get_xdata()), 0)
        self.assertNotIn('owns', phone.snapshot(self.tab))
        self.assertNotIn('own', phone.snapshot(self.tab))
        self.tab.clear_roast()
        probe.two = True
        self.run_for(30)
        self.assertEqual(self.tab.temperatures(), (300, 350))
        self.assertEqual(len(graph.roasterLine.get_xdata()), 30)
        self.assertEqual(len(graph.roasterMark.get_xdata()), 1)
        self.assertIn('AIR +50', graph.readoutLabel.text())
        texts = [mark.get_text() for mark in graph._marks
                 if hasattr(mark, 'get_text')]
        self.assertEqual({t.split()[0] for t in texts},
                         {'BEANS', 'AIR', 'ROASTER'})
        self.assertIsNone(graph.graphAxes.get_legend())     # no recipe
        json.dumps(phone.snapshot(self.tab)['owns'])
        self.assertEqual(phone.snapshot(self.tab)['own'],
                         self.r.current_temp)
        graph.show_view('3D')
        self.assertEqual(graph.view3d._air[-1][1], 350)
        self.assertGreater(len(graph.view3d._roaster), 1)
        graph.view3d.resize(500, 400)
        graph.view3d.grab()
        graph.show_view('STANDARD')
        self.assertFalse(graph.roasterLine.get_visible())
        graph.show_view('DETAIL')
        # it stays so when the board is unplugged, and after a restart
        probe.active, dump = False, json.loads(json.dumps(graph.dump()))
        graph.restore(dump, 3)
        self.assertTrue(graph.two_probes)
        self.assertEqual(len(graph.roasterLine.get_xdata()), 33)

    def test_status(self):
        self.r.target_temp, self.r.heater_level = 450, 6
        self.run_for(60)                    # one degree a second, now at 210
        self.tab.thermometer = types.SimpleNamespace(
            two=False, active=True, temp=99.0)
        self.tab.update_data()
        values = dict(self.tab.status.rows())
        self.assertEqual((values['HEAT'], values['FROM TARGET']),
                         ('6/8', '-240\u00b0'))
        self.assertIn(values['AT TARGET IN'], ('4:00', '3:59'))
        self.r.target_temp = 180            # it moves away from the target
        self.tab.update_data()
        self.assertEqual(self.tab.status.rows()[2][1], '--')
        with mock.patch('logging.exception') as failed:
            for size in (100, 40, 5):
                self.tab.status.resize(300, size)
                self.tab.status.grab()
        failed.assert_not_called()
        self.finish()
        self.assertEqual({v for _, v in self.tab.status.rows()}, {'--'})

    def test_target_line_is_the_recipe_and_stays(self):
        self.recipe, self.tab = build(self.r)
        self.g = self.tab.graphWidget
        steps = [(300, 60), (350, 60), (400, 60)]
        self.recipe.load_recipe_json({'steps': [
            dict(targetTemp=t, sectionTime=s, fanSpeed=5) for t, s in steps
        ] + [dict(cooling=True, sectionTime=60, fanSpeed=9)]})
        self.tab.load_recipe_into_roast_tab()
        whole = [(61, 300), (122, 350), (183, 400), (244, None)]
        self.assertEqual(self.g.plan, whole)        # before it begins
        self.assertTrue(self.g._projected)
        self.r.state = 'roasting'

        def run(seconds):
            for _ in range(seconds):
                self.r.time_remaining -= 1
                if self.r.time_remaining < 0:
                    self.recipe.move_to_next_section()
                self.tab.graph_get_data()
                self.tab.update_data()
                seen.add(tuple(self.g.plan))
        seen = set()
        run(100)
        self.assertEqual(seen, {tuple(whole)})
        self.r.target_temp = 380                    # by hand: only from now on
        run(3)
        self.assertEqual([t for _, t in self.g.plan], [300, 350, 380, 400, None])
        self.assertEqual(self.g.plan[0][1], 300)
        self.recipe.cool_beans()
        run(3)
        self.assertEqual([t for _, t in self.g.plan], [300, 350, 380, None])
        self.r.state = 'idle'
        run(3)
        self.assertEqual(self.g._projected, [])
        self.tab.clear_roast()
        self.tab.update_data()
        self.assertEqual(self.g.plan, [])

    def simulated(self, model, recipe, power=420.0):
        """Feed a roast of a simple roaster to a model. Returns its temps."""
        control = sr700.PID(.06, .0075, .01, Output_max=8, Output_min=0)
        heat = beans = 160.0
        level, temps = 0, []
        for seconds, target in recipe:
            for _ in range(seconds):
                if len(temps) % 2 == 1 and target:
                    level = int(round(control.update(int(beans), target)))
                heat += ((75 + power * level / 8 if target else 75) - heat) / 20
                beans += (heat - beans) / (70 if target else 45)
                temps.append(beans)
                if model:
                    model.add(int(beans), target, 6, level if target else 0)
        return temps

    def test_projection(self):
        control = sr700.PID(.06, .0075, .01, Output_max=8, Output_min=0)
        recipe = [(120, 330), (120, 390), (120, 420), (120, 440), (90, None)]
        whole = self.simulated(None, recipe)

        def error(model):
            self.simulated(model, recipe[:2])
            points = dict(model.project(recipe[2:]))
            return max(abs(points[s] - whole[239 + s]) for s in range(1, 241))
        first = projection.Model(control)
        self.assertLess(error(first), 15)
        before = projection.Model(control)
        self.simulated(before, recipe)
        again = projection.Model(control, [before.learned()])
        self.assertLess(error(again), 10)
        # known before it begins
        cold = projection.Model(control, [before.learned()])
        points = dict(cold.project(recipe, temp=160))
        self.assertLess(abs(points[400] - whole[399]), 12)
        self.assertLess(min(points.values()), 200)      # and it cools
        # the heat is too weak for the target
        weak = projection.Model(control)
        self.simulated(weak, recipe[:3], power=300.0)
        self.assertLess(max(dict(weak.project([(200, 460)])).values()), 410)

    def test_projection_with_bad_readings(self):
        model = projection.Model(sr700.PID(.06, .0075, .01))
        self.assertEqual(model.project([(60, 300)]), [])
        for temp in (None, float('nan'), 200, 200, 9999, None, 201, 0, 202):
            model.add(temp, 300, None, None)
        points = model.project([(60, 300), (0, 310), (60, None)], (None,))
        self.assertTrue(all(100 < t < 500 for _, t in points))
        self.assertIsNone(model.learned())

    def test_score(self):
        score = projection.Score()
        self.assertIsNone(score.result())
        for second, off in ((1, 4), (2, -8), (3, 30), (4, 6)):
            score.expect(second, 400 + off)
            score.check(second, 400.0)
        score.check(5, 400.0)
        self.assertEqual(score.result(), dict(close=75.0, error=12.0, count=4))
        score.expect(6, 500)
        score.forget()
        score.check(6, 400.0)
        self.assertEqual(score.result()['count'], 4)

    def saved_roasts(self, count, power=300.0):
        """Of a roaster much weaker than the projection expects."""
        os.makedirs(store.roasts_folder(), exist_ok=True)
        for n in range(count):
            recipe = [(60, 300 + n), (120, 380), (120, 420), (60, None)]
            rows = []
            model = types.SimpleNamespace(add=lambda *r: rows.append(r))
            self.simulated(model, recipe, power=power)
            path = os.path.join(store.roasts_folder(),
                                '2026-01-%02d_10-00-00.csv' % (n + 1))
            with open(path, 'w') as f:
                f.write('Seconds,Temperature,Target,Sensor,Heat,Fan\n')
                for i, (temp, target, fan, heat) in enumerate(rows):
                    f.write('%d,%d,%s,%d,%s,%d\n' % (
                        i, temp, target or '', temp, heat, fan))
            store.write_notes(path, dict(bean='Kenya', roaster='SR700'))

    def test_projection_improves_with_saved_roasts(self):
        self.saved_roasts(6)
        control = lambda: sr700.PID(.06, .0075, .01, Output_max=8, Output_min=0)
        roasts = store.roasts_to_tune('SR700')
        self.assertEqual(len(roasts), 6)
        self.assertEqual(store.roasts_to_tune('SR900'), [])
        self.assertEqual(roasts[0][1][0][1], 300)       # the oldest first
        seen = []
        result = tuning.improve(roasts, control, progress=seen.append)
        self.assertEqual(result['held'], 2)
        self.assertEqual(seen, sorted(seen))
        if result['settings']:
            self.assertLess(result['after'], result['before'])
            self.assertTrue(tuning.valid(result['settings']))
        self.assertIsNone(tuning.improve(roasts, control, stop=lambda: True))
        with self.assertRaises(ValueError):
            tuning.improve(roasts[:4], control)

    def test_settings_of_the_projection(self):
        better = tuning.changed(projection.DEFAULTS, 'wander', 1, 1.6)
        store.save_projection_settings('SR700', better)
        self.assertEqual(store.projection_settings('SR700')['wander'][1],
                         better['wander'][1])
        self.assertIsNone(store.projection_settings('SR900'))
        store.save_projection_settings('SR700', None)
        self.assertIsNone(store.projection_settings('SR700'))
        for bad in ({}, dict(better, wander=[1]), dict(better, first=None),
                    dict(better, drift_lasts=[float('nan')]),
                    dict(better, drift_lasts=[0]), dict(better, unsure='abcd')):
            self.assertFalse(tuning.valid(bad))

    def test_learning_is_optional(self):
        self.saved_roasts(3)
        store.save_projection_settings('SR700', tuning.changed(
            projection.DEFAULTS, 'wander', 1, 1.6))
        self.recipe, self.tab = build(self.r)
        graph = self.tab.graphWidget
        self.assertEqual(len(graph._model_now().models), 2)
        roasters.save_learning(False)
        graph.forget_model()
        model, = graph._model_now().models
        self.assertIs(model.settings, projection.DEFAULTS)
        self.assertEqual(model.learned_before, [])
        roasters.save_learning(True)
        graph.forget_model()
        self.assertEqual(len(graph._model_now().models), 2)

    def test_misleading_memory_is_given_up(self):
        control = sr700.PID(.06, .0075, .01, Output_max=8, Output_min=0)
        wrong = dict(values=[7.2, 3.5, 5.5, 0.1], cools=None)
        pair = projection.Pair(control, [wrong])
        self.simulated(pair, [(120, 330), (120, 390)])
        self.assertIs(pair.best, pair.models[1])

    def test_a_broken_projection_does_not_stop_the_roast(self):
        self.recipe, self.tab = build(self.r)
        self.g = self.tab.graphWidget
        with mock.patch.object(projection.Pair, 'add', side_effect=KeyError), \
                mock.patch.object(projection.Pair, 'project',
                                  side_effect=ZeroDivisionError), \
                mock.patch.object(phone, 'snapshot', side_effect=KeyError):
            self.tab.phone = types.SimpleNamespace(running=True)
            self.run_for(20)
            self.g.graph_draw()
            self.tab.update_data()
        self.assertEqual(len(self.g.graphXValueList), 20)

    def test_suggestions(self):
        for name, kind in (('Ethiopia Guji Natural', 'Ethiopia, natural'),
                           ('Yirgacheffe washed', 'Ethiopia, washed'),
                           ('Kenya Nyeri AA', 'Kenya and other dense, washed'),
                           ('Costa Rica natural', 'Other natural or honey'),
                           ('Costa Rica Honey', 'Other natural or honey'),
                           ('Sumatra Wet Process', 'Colombia and other washed'),
                           ('Brazil', 'Brazil and other soft, natural'),
                           ('Sumatra', 'Sumatra and other wet-hulled'),
                           ('Colombia Decaf SWP', 'Decaf'), ('javascript', None),
                           ('mystery', None), ('', None)):
            self.assertEqual(suggest.kind_of(name), kind)
        for kind in suggest.KINDS:
            ends = []
            for level in suggest.LEVELS:
                for crack in (None, 0, 420, 999):
                    recipe = suggest.recipe('x', kind, level, crack)
                    validate_recipe(recipe)
                    temps = [s['targetTemp'] for s in recipe['steps'][:-1]]
                    self.assertEqual(temps, sorted(temps), (kind, level))
                    self.assertLessEqual(temps[-1], suggest.HOTTEST)
                    self.assertTrue(recipe['steps'][-1]['cooling'])
                    if crack is None:
                        ends.append(temps[-1])
            self.assertEqual(ends, [434, 437, 441, 447])

    def test_suggested_times_are_those_measured(self):
        def crack(kind):        # when the target is there
            time = 0
            for step in suggest.recipe('x', kind, 'City+')['steps']:
                if step['targetTemp'] >= suggest.CRACK - 2:
                    return time - suggest.IN
                time += step['sectionTime'] + 1
        for kind, (_, _, dry, at, more, source) in suggest.KINDS.items():
            self.assertAlmostEqual(crack(kind), at, delta=40)
            self.assertTrue(.45 < dry / at < .65 and source, kind)
            self.assertEqual(
                suggest.recipe('x', kind, 'City+')['coolAfterCrack'], 90 + more)

    def test_bean_in_the_title(self):
        for title, bean in (('Peru Chirinos, crack 467', 'Peru Chirinos'),
                            ('Kenya, AA, City+', 'Kenya, AA'),
                            ('Panama', 'Panama'), ('', ''), (None, '')):
            self.assertEqual(store.bean_in(title), bean)

    def titled(self, title):
        recipe = suggest.recipe('x', suggest.OTHER, 'City')
        recipe['roastName'] = title
        self.tab.clear_roast()
        self.tab.recipes.load_recipe_json(recipe)
        self.tab.load_recipe_into_roast_tab()

    def test_recipe_gives_the_bean(self):
        self.titled('Peru, City')
        self.assertEqual(self.g.notes, dict(bean='Peru', recipe='Peru, City'))
        self.titled('Panama, City')         # another one before the roast
        self.assertEqual(self.g.notes['bean'], 'Panama')
        self.g.notes['bean'] = 'Typed'
        self.titled('Peru, City')
        self.assertEqual(self.g.notes,
                         dict(bean='Typed', recipe='Peru, City'))

    def test_last_four_of_the_same_bean(self):
        self.saved_roasts(9)
        paths = store.roasts()
        for i, path in enumerate(paths):
            store.write_notes(path, dict(
                recipe='Peru, City' if i % 2 else
                'Panama, City' if i % 4 else 'Panama, dark'))
        self.titled('Panama, City')
        self.g.show_view('3D')
        self.assertEqual(len(self.g._earlier), 4)
        names = [os.path.basename(p)[5:10] + ' ' +
                 os.path.basename(p)[11:16].replace('-', ':')
                 for i, p in enumerate(paths) if not i % 2][:4]
        self.assertEqual([e[0] for e in self.g._earlier], names)
        self.titled('Never roasted, City')
        self.assertEqual(self.g._earlier, [])
        self.g.notes.clear()
        self.assertEqual(self.g._read_earlier(), [])

    def test_pages(self):
        self.assertIsNone(page3d.write())
        self.saved_roasts(3)
        paths = store.roasts()
        bean = 'Peru </script><b>/../x'
        store.write_notes(paths[0], dict(recipe=bean + ', City'))
        store.write_notes(paths[1], dict(recipe=bean + ', dark'))
        store.write_notes(paths[2], dict(recipe='Java, City'))
        made = page3d.write(bean)
        self.assertEqual(os.path.dirname(made), page3d.folder())
        with open(made, encoding='utf-8') as f:
            page = f.read()
        self.assertEqual(page.count('</script>'), 1)
        self.assertNotIn('__DATA__', page)
        data = json.loads(page.split('const ALL=')[1].split(',$=i=>')[0])
        self.assertEqual(len(data), 2)
        self.assertEqual({d['bean'] for d in data}, {bean})
        self.assertEqual([d['name'][12:] for d in data], ['dark', 'City'])
        self.assertLess(data[0]['name'], data[1]['name'])
        with open(page3d.write(), encoding='utf-8') as f:
            self.assertEqual(f.read().count('</script>'), 1)
        self.assertEqual(len(os.listdir(page3d.folder())), 2)
        # the air only with two probes, else it is the roaster's sensor
        self.assertNotIn('a', page3d.read(paths[0], 1))
        with open(paths[0], encoding='utf-8') as f:
            rows = list(csv.DictReader(f))
        for row in rows:
            row.update(Air='250.5', Sensor='')
        with open(paths[0], 'w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        roast = page3d.read(paths[0], 2)
        self.assertEqual(len(roast['a']), roast['drop'])
        self.assertNotIn('o', roast)            # nothing was saved of it
        # the live view has them too, of the earlier roasts
        store.write_notes(paths[0], dict(recipe=bean + ', City', probes=2))
        self.g.notes['bean'] = bean
        self.g.show_view('3D')
        self.run_for(20)
        self.assertEqual(len(self.g.view3d._others), 2)
        color, air, own = self.g.view3d._sensors[0]
        self.assertEqual((color, air[-1][1], own),
                         (graph3d.BEANS, 250.5, []))
        self.assertEqual(self.g.view3d._sensors[1],
                         (graph3d.ROASTER, [], []))
        self.g.view3d.resize(500, 400)
        self.g.view3d.grab()

    def test_names_stay_with_their_lines(self):
        order = analysis.in_order((), dict(BEANS=300, AIR=280, ROASTER=340))
        self.assertEqual(order, ['AIR', 'BEANS', 'ROASTER'])
        for beans, air, first in ((300, 302, 'AIR'), (300, 305, 'BEANS'),
                                  (300, 297, 'BEANS'), (300, 290, 'AIR')):
            order = analysis.in_order(order, dict(BEANS=beans, AIR=air,
                                                  ROASTER=340))
            self.assertEqual(order[0], first)
        self.assertEqual(analysis.in_order(order, dict(BEANS=1)), ['BEANS'])

    def test_roasts_for_artisan(self):
        self.saved_roasts(1)
        path = os.path.join(store.roasts_folder(), '2026-01-02_09-30-00.csv')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('Seconds,Temperature,Target,Event,Air,Sensor,Heat,Fan\n'
                    '0,200.0,350,CHARGE,,210,8,9\n'
                    '1,201.5,350,1C START,240.25,212,7,9\n'
                    '2,,350,DROP,241,213,0,9\n'
                    '3,203,,1C END,241,214,0,9\n')
        store.write_notes(path, dict(recipe='Java/smooth'))
        self.assertEqual(artisan.write_all(), 2)
        with open(os.path.join(artisan.folder(), '2026-01-02_09-30-00 '
                               'Java_smooth.csv'), encoding='utf-8') as f:
            rows = list(csv.reader(f, delimiter='\t'))
        self.assertEqual(rows[0], [
            'Date:02.01.2026', 'Unit:F', 'CHARGE:00:00', 'TP:00:00',
            'DRYe:00:00', 'FCs:00:01', 'FCe:00:00', 'SCs:00:00', 'SCe:00:00',
            'DROP:00:02', 'COOL:00:00', 'Time:09:30'])
        self.assertEqual(rows[3], ['00:01', '00:01', '240.2', '201.5', 'FCs',
                                   '212.0', '350.0', '70.0', '90.0'])
        self.assertEqual(rows[4][2:4], ['241.0', '-1'])     # no reading
        self.assertEqual({len(row) for row in rows[1:]}, {9})

    def test_pages_for_the_phone(self):
        server = phone.Phone()
        server.start('secret', port=0, host='127.0.0.1')
        self.addCleanup(server.stop)
        address = 'http://127.0.0.1:%d/secret/3d' % server.port

        def get():
            with urllib.request.urlopen(address, timeout=5) as answer:
                return answer.read().decode()
        self.assertEqual(get(), 'No roasts yet.')
        self.saved_roasts(1)
        self.assertIn('const ALL=[{', get())

    @unittest.skipUnless(sys.platform == 'darwin', 'only on macOS')
    def test_awake(self):
        a = awake.Awake()
        a.keep(False)
        a.keep(True)
        process = a._process
        a.keep(True)
        self.assertIs(a._process, process)
        self.assertIsNone(process.poll())
        a.keep(False)
        self.assertIsNotNone(process.poll())

    def test_late_first_crack(self):
        # 481 was measured on a real SR700.
        for kind in suggest.KINDS:
            for level in suggest.LEVELS:
                made = suggest.recipe('x', kind, level, crack=481)
                validate_recipe(made)
                temps = [s['targetTemp'] for s in made['steps'][:-1]]
                self.assertEqual(temps, sorted(temps))
                self.assertLessEqual(temps[1], 305)
                self.assertLessEqual(
                    max(b - a for a, b in zip(temps[1:], temps[2:])), 35)
                self.assertGreaterEqual(made['coolAfterCrack'], 75)
                self.assertTrue(481 < temps[-1] <= suggest.HOTTEST)
        self.assertGreater(suggest.GUESS_ENDS, 481)
        dialog = roastdialogs.SuggestDialog(None, 'SR700')
        dialog.known.setValue(481)
        self.assertEqual(dialog.known.value(), 481)

    def test_first_guess(self):
        for kind in suggest.KINDS:
            for level in suggest.LEVELS:
                guess = suggest.first_guess('x', kind, level)
                validate_recipe(guess)
                temps = [s['targetTemp'] for s in guess['steps'][:-1]]
                self.assertEqual(temps, sorted(temps))
                self.assertLessEqual(
                    max(b - a for a, b in zip(temps[1:], temps[2:])), 25)
                self.assertNotIn('coolAfterCrack', guess)
                self.assertEqual(temps[-1], suggest.GUESS_ENDS)
                self.assertTrue(guess['steps'][-1]['cooling'])
                for crack in (390, 427, 460, 485, 520):
                    rest = suggest.after_crack(level, crack)
                    validate_recipe(dict(steps=rest))
                    self.assertTrue(rest[-1]['cooling'])
                    self.assertLessEqual(rest[-2]['targetTemp'],
                                         max(crack, suggest.HOTTEST))
                    self.assertGreaterEqual(rest[0]['targetTemp'], crack)

    def guess_until(self, crack):
        """Roast a first guess, the sensor exactly at the target."""
        self.tab.recipes.load_recipe_json(
            suggest.first_guess('Peru', suggest.OTHER, 'City+'))
        self.tab.load_recipe_into_roast_tab()
        self.r.roast()
        for _ in range(900):
            self.second()
            if self.r.current_temp >= crack:
                return
        self.fail('never got there')

    def second(self):
        self.r.current_temp = self.r.target_temp
        self.tab.update_data()
        if self.r.state == 'roasting':
            self.g.graph_tick()
        if self.r.time_remaining > 0:
            self.r.time_remaining -= 1
        else:
            self.tab.recipes.move_to_next_section()

    def test_first_guess_builds_from_first_crack(self):
        self.guess_until(456)
        for _ in range(8):
            self.second()
        self.tab.eventButtons['1C START'].click()
        self.assertIn('First crack at 462', self.tab.alarmButton.text())
        self.assertEqual(len(self.tab.sectionBars),
                         self.tab.recipes.get_num_recipe_sections())
        heat = 0
        while self.r.state == 'roasting':
            self.second()
            heat += 1
            self.assertLess(heat, 200)
        self.assertTrue(85 <= heat <= 95, heat)
        self.assertEqual(self.r.state, 'cooling')
        while self.r.state == 'cooling':
            self.second()
        self.tab.update_data()
        folder = os.path.join(store.folder(), 'Recipes', 'My Recipes')
        saved, = os.listdir(folder)
        with open(os.path.join(folder, saved)) as f:
            made = json.load(f)
        validate_recipe(made)
        self.assertNotIn('firstGuess', made)
        temps = [s['targetTemp'] for s in made['steps'][:-1]]
        self.assertEqual(temps[-1], 462 + 10)
        self.assertEqual(temps, sorted(temps))

    def test_first_guess_mark_removed(self):
        self.guess_until(440)
        steps = self.tab.recipes.get_current_recipe()['steps']
        now = self.tab.recipes.get_current_step_number()
        button = self.tab.eventButtons['1C START']
        button.click()
        button.click()
        after = self.tab.recipes.get_current_recipe()['steps']
        self.assertEqual(after[-(len(steps) - now - 1):], steps[now + 1:])
        self.assertEqual(self.r.state, 'roasting')

    def test_first_guess_too_early_and_other_recipes(self):
        self.guess_until(330)
        before = self.tab.recipes.get_current_recipe()
        self.tab.eventButtons['1C START'].click()
        self.assertEqual(self.tab.recipes.get_current_recipe(), before)
        self.r.idle()
        self.tab.clear_roast()
        plain = suggest.recipe('x', suggest.OTHER, 'City')
        self.tab.recipes.load_recipe_json(plain)
        self.tab.load_recipe_into_roast_tab()
        self.r.roast()
        self.r.current_temp = 430
        self.second()
        self.tab.eventButtons['1C START'].click()
        self.assertEqual(self.tab.recipes.get_current_recipe(), plain)

    def test_first_guess_without_a_mark_cools(self):
        self.guess_until(suggest.GUESS_ENDS)
        for _ in range(31):
            self.second()
        self.assertEqual(self.r.state, 'cooling')

    def test_known_first_crack(self):
        dialog = roastdialogs.SuggestDialog(None, 'SR700')
        [b for b in dialog.levels.buttons() if b.text() == 'City+'][0].click()
        dialog.known.setValue(457)
        self.assertEqual(dialog.recipe['steps'][-2]['targetTemp'], 467)
        dialog.guessing.setChecked(True)
        self.assertEqual(dialog.recipe['firstGuess'], 'City+')
        self.assertIn('at most', dialog.says.text())

    def test_origins(self):
        for origin, (kind, _) in suggest.ORIGINS.items():
            self.assertEqual(suggest.origin_of('x %s y' % origin), origin)
            self.assertEqual(suggest.kind_of(origin), kind)

    def test_levels_in(self):
        for text, first, last in (
                ('City to Full City', 'City', 'Full City'),
                ('City+ to Full City+', 'City+', 'Full City+'),
                ('City Plus', 'City+', 'City+'),
                ('Full City to Vienna', 'Full City', 'Full City+')):
            levels = suggest.levels_in(text)
            self.assertEqual((levels[0], levels[-1]), (first, last), text)
        self.assertEqual(suggest.levels_in('as you like'), [])

    PAGE = """Ethiopia
        Kenya
        Mexico City office
        Rwanda Dry Process Example Lot
        $8.50
        Country\tRwanda
        Processing Method\tDry Process (Natural)
        Roast Recommendations\tCity to Full City
        You may also like
        Kenya Example AA"""

    def test_read_page(self):
        page = suggest.read_page(self.PAGE)
        self.assertEqual(page['levels'], ['City', 'City+', 'Full City'])
        self.assertEqual(page['kind'], 'Other natural or honey')
        self.assertEqual(page['name'], 'Rwanda Dry Process Example Lot')
        page = suggest.read_page('Kenya Example AA\nJuicy. City to Full City+. '
                                 'Good for espresso.')
        self.assertEqual((page['levels'][0], page['levels'][-1]),
                         ('City', 'Full City+'))
        for text in ('', '\0' * 99, 'x' * 10 ** 6, '\n' * 10 ** 6, 'city ' * 10 ** 5):
            self.assertFalse(any(suggest.read_page(text).values()))

    def test_a_link_has_the_name(self):
        for link, name, kind in (
                ('https://shop.example/products/peru-example-lot-8499?_pos=8&q=x',
                 'Peru Example Lot', 'Colombia and other washed'),
                ('https://shop.example/kenya-example-aa.html\n',
                 'Kenya Example AA', 'Kenya and other dense, washed'),
                ('www.shop.example/a/ethiopia-dry-process-guji/',
                 'Ethiopia Dry Process Guji', 'Ethiopia, natural')):
            self.assertEqual(suggest.read_page(link),
                             dict(name=name, kind=kind, levels=[]))
        for link in ('https://shop.example', 'https://peru.example/',
                     'https://shop.example/cart?x=peru', 'https://', 'http://%00'):
            self.assertFalse(any(suggest.read_page(link).values()), link)

    def test_paste_a_page(self):
        dialog = roastdialogs.SuggestDialog(None, 'SR700')
        QtWidgets.QApplication.clipboard().setText(self.PAGE)
        dialog.read_page()
        self.assertEqual(dialog.levels.checkedButton().text(), 'City+')
        self.assertIn('Rwanda', dialog.recipe['roastName'])
        QtWidgets.QApplication.clipboard().setText(
            'https://shop.example/products/peru-example-lot-1')
        dialog.read_page()
        self.assertEqual(dialog.name(), 'Peru Example Lot')
        self.assertIn('usual one', dialog.found.text())
        QtWidgets.QApplication.clipboard().setText('nothing here')
        dialog.read_page()
        self.assertIn('No bean', dialog.found.text())

    def test_suggest_dialog(self):
        dialog = roastdialogs.SuggestDialog(None, 'SR700')
        dialog.bean.setEditText('Sumatra Lintong')
        self.assertEqual(dialog.levels.checkedButton().text(), 'Full City')
        [b for b in dialog.levels.buttons() if b.text() == 'City+'][0].click()
        self.assertEqual(dialog.recipe['roastName'], 'Sumatra Lintong, City+')
        dialog.store()
        dialog.store()
        self.assertEqual(len(os.listdir(os.path.join(
            store.folder(), 'Recipes', 'My Recipes'))), 2)
        self.assertFalse(roastdialogs.SuggestDialog(
            None, 'SR900').load.isEnabled())
        # moves to where first crack is in this roaster
        self.saved_roasts(3)
        for path in store.roasts():
            with open(path) as f:
                rows = f.read().splitlines()
            rows = [rows[0] + ',Event'] + [
                row + (',1C START' if i == 250 else ',')
                for i, row in enumerate(rows[1:])]
            with open(path, 'w') as f:
                f.write('\n'.join(rows))
        crack = store.first_crack('SR700')
        self.assertTrue(300 < crack < 420)
        moved = roastdialogs.SuggestDialog(None, 'SR700').recipe
        self.assertLess(moved['steps'][-2]['targetTemp'], 452)
        roasters.save_learning(False)
        self.assertIsNone(roastdialogs.SuggestDialog(None, 'SR700').crack)

    def test_suggest_loads_into_the_roast_tab(self):
        from openroast.views import mainwindow
        recipe = suggest.recipe('Kenya AA', suggest.OTHER, 'City')
        for state, loads in ((False, 1), (True, 0)):
            window = mock.MagicMock()
            window.roast.check_roaster_status.return_value = state
            window.recipes = mock.Mock(spec=['recipes_obj'])
            window.roast.graphWidget.notes = {}
            with mock.patch.object(mainwindow.roastdialogs, 'SuggestDialog') as d, \
                    mock.patch.object(mainwindow.QtWidgets, 'QMessageBox'):
                d.return_value.recipe = recipe
                d.return_value.name.return_value = 'Kenya AA'
                mainwindow.MainWindow.suggest(window)
            load = window.recipes.recipes_obj.load_recipe_json
            self.assertEqual(load.call_count, loads)
            self.assertEqual(window.roast.clear_roast.call_count, loads)

    def test_starting_points_can_be_roasted(self):
        folder = os.path.join(os.path.dirname(store.__file__), 'static',
                              'Recipes', 'Starting Points')
        self.assertEqual(len(os.listdir(folder)), 7)
        for name in os.listdir(folder):
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                recipe = json.load(f)
            validate_recipe(recipe)
            self.assertTrue(recipe['steps'][-1]['cooling'], name)
            self.assertLessEqual(max(s.get('targetTemp', 0)
                                     for s in recipe['steps']), 490, name)

    def test_tune_dialog(self):
        self.recipe, self.tab = build(self.r)
        dialog = roastdialogs.TuneDialog(None, self.tab)
        self.assertFalse(dialog.go.isEnabled())         # nothing to learn from
        dialog.done(0)
        self.saved_roasts(5)
        dialog = roastdialogs.TuneDialog(None, self.tab)
        dialog.start()
        self.wait(lambda: dialog.thread.isFinished() and dialog.bar.isHidden(), 60)
        self.assertIn('held back', dialog.says.text())
        dialog.start()
        self.r.state = 'roasting'                       # stops for a roast
        self.wait(lambda: dialog.thread.isFinished() and dialog.bar.isHidden(), 20)
        self.assertIn('Stopped', dialog.says.text())
        dialog.done(0)

    def wait(self, condition, seconds):
        end = time.time() + seconds
        while not condition():
            self.assertLess(time.time(), end, 'took too long')
            app.processEvents()
            time.sleep(.005)

    def ask(self, path, post=False, **headers):
        request = urllib.request.Request(
            'http://127.0.0.1:%d%s' % (self.phone.port, path), headers=headers,
            method='POST' if post else 'GET')
        try:
            with urllib.request.urlopen(request, timeout=5) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_phone(self):
        self.recipe, self.tab = build(self.r)
        self.g = self.tab.graphWidget
        self.phone = self.tab.phone = phone.Phone()
        self.phone.coolPressed.connect(self.tab.cool_from_phone)
        self.phone.start('secret', port=0, host='127.0.0.1')
        self.addCleanup(self.phone.stop)
        self.run_for(30)
        self.g.append_x(None)
        self.g.graph_draw()
        self.tab.update_data()
        self.assertIn(b"SETH'S OPENROAST", self.ask('/secret/')[1])
        status, state = self.ask('/secret/state')
        state = json.loads(state, parse_constant=self.fail)     # no NaN
        self.assertEqual((status, state['state'], state['seconds']),
                         (200, 'roasting', 31))
        self.assertLess(state['age'], 3)
        for path in ('/', '/state', '/wrong/', '/wrong/state', '/secret',
                     '/secret/../../etc/passwd', '/secret/x', '//state',
                     '/secre%74/state', '/\u00fc/'.encode().decode('latin-1')):
            try:
                self.assertEqual(self.ask(path)[0], 404, path)
            except (UnicodeError, ValueError):
                pass
        self.assertEqual(self.ask('/wrong/cool', True, **{'X-Openroast': '1'})[0], 404)
        self.assertEqual(self.ask('/secret/cool', True)[0], 404)    # other page
        self.assertEqual(self.ask('/secret/cool')[0], 404)          # a link
        app.processEvents()
        self.assertEqual(self.r.state, 'roasting')
        self.assertEqual(
            self.ask('/secret/cool', True, **{'X-Openroast': '1'})[0], 200)
        app.processEvents()
        self.assertEqual(self.r.state, 'cooling')
        self.r.state = 'idle'
        self.ask('/secret/cool', True, **{'X-Openroast': '1'})
        app.processEvents()
        self.assertEqual(self.r.state, 'idle')          # only from a roast
        self.phone.stop()
        with self.assertRaises(OSError):
            self.ask('/secret/state')

    def test_phone_dialog(self):
        server = phone.Phone()
        self.addCleanup(server.stop)
        dialog = roastdialogs.PhoneDialog(None, server)
        with mock.patch.object(phone, 'PORT', 0), \
                mock.patch.object(phone, 'address', lambda: '192.168.1.5'), \
                mock.patch.object(server, 'start', lambda secret, real=server.start:
                                  real(secret, 0, '127.0.0.1')):
            dialog.toggle()
            first = dialog.address.text()
            self.assertIn('http://192.168.1.5:', first)
            self.assertFalse(dialog.code.pixmap().isNull())
            dialog.renew()
            self.assertNotEqual(dialog.address.text().split('/')[3],
                                first.split('/')[3])
            self.assertTrue(roasters.phone_settings()[0])
            dialog.toggle()
        self.assertFalse(server.running)
        self.assertFalse(roasters.phone_settings()[0])

    def test_beans_are_scored_and_learned(self):
        recipe = {'steps': [dict(targetTemp=t, sectionTime=120, fanSpeed=6)
                            for t in (330, 390, 420)] +
                  [dict(cooling=True, sectionTime=60, fanSpeed=9)]}
        temps = self.simulated(None, [(120, 330), (120, 390), (120, 420),
                                      (60, None)])
        self.recipe, self.tab = build(self.r)
        self.g = self.tab.graphWidget
        self.recipe.load_recipe_json(recipe)
        self.tab.load_recipe_into_roast_tab()
        self.g.notes['bean'] = 'Kenya'
        self.r.state = 'roasting'
        for temp in temps:
            self.r.current_temp = int(temp)
            self.r.time_remaining -= 1
            if self.r.time_remaining < 0:
                self.recipe.move_to_next_section()
            self.tab.graph_get_data()
            self.g.graph_draw()
            self.tab.update_data()
        live = self.tab.graphWidget.score.result()
        self.assertGreater(live['count'], 100)
        self.assertEqual(dict(self.tab.status.rows())['PROJECTION'][-1], '\u00b0')
        self.finish()
        close, error, roasts = store.bean_scores()['Kenya']
        self.assertAlmostEqual(error, live['error'])
        self.assertEqual(roasts, 1)
        control = self.tab.new_control
        found = store.learned('Kenya', control, 'SR700')
        self.assertEqual(len(found), 1)
        np.testing.assert_allclose(found[0]['values'],
                                   self.g._model.learned()['values'], atol=.05)
        self.assertEqual(len(store.learned('Peru', control, 'SR700')), 1)
        self.assertEqual(store.learned('Kenya', control, 'SR900'), [])

    def test_rate_scale(self):
        for rate in (-400, -200, -20, 0, 30, 60, 100, 400):
            self.assertAlmostEqual(
                analysis.unsqueeze(analysis.squeeze(rate)), rate)

    def reopen(self, seconds):
        """Another program start, that many seconds later. The driver has put
        the roaster into cooling."""
        with mock.patch('time.time', lambda now=time.time(): now + seconds):
            session = store.read_session()
        self.r = FakeRoaster()
        self.r.state = 'cooling' if session and session['left'] else 'idle'
        self.recipe, self.tab = build(self.r)
        if session:
            self.tab.restore(session)
        self.g = self.tab.graphWidget
        self.tab.update_data()
        return session

    def start_recipe(self):
        steps = [dict(targetTemp=t, sectionTime=60, fanSpeed=f)
                 for t, f in ((300, 9), (400, 7), (450, 5))]
        steps.append(dict(cooling=True, sectionTime=180, fanSpeed=9))
        self.recipe, self.tab = build(self.r)
        self.g = self.tab.graphWidget
        self.recipe.load_recipe_json({'steps': steps})
        self.tab.load_recipe_into_roast_tab()
        self.recipe.move_to_next_section()
        self.r.time_remaining = 42
        self.g.notes = {'bean': 'Kenya'}
        self.run_for(70)
        self.tab.eventButtons['CHARGE'].click()

    def test_closed_in_a_roast_and_opened_again(self):
        self.start_recipe()
        self.tab.keep_session()
        session = self.reopen(20)
        self.assertAlmostEqual(session['left'], 160, delta=2)
        self.assertEqual(self.r.state, 'cooling')       # no heat by itself
        self.assertEqual(self.g.events, {'CHARGE': 70, 'DROP': 70})
        self.assertAlmostEqual(len(self.g.graphXValueList), 90, delta=1)
        self.assertEqual(self.g.notes, {'bean': 'Kenya'})
        self.assertTrue(self.tab.eventButtons['CHARGE'].isChecked())
        self.assertFalse(self.tab.continueButton.isHidden())

        self.tab.continueButton.click()
        self.tab.update_data()
        self.assertEqual((self.r.state, self.r.target_temp, self.r.fan_speed,
                          self.r.time_remaining), ('roasting', 400, 7, 42))
        self.assertNotIn('DROP', self.g.events)
        self.assertTrue(self.tab.continueButton.isHidden())
        self.recipe.move_to_next_section()
        self.assertEqual(self.r.target_temp, 450)       # and so on

    def test_not_continued(self):
        self.start_recipe()
        self.tab.keep_session()
        self.reopen(20)
        self.recipe.move_to_next_section()              # cooled
        self.assertEqual(self.r.state, 'idle')
        self.tab.update_data()
        self.assertTrue(self.tab.continueButton.isHidden())
        self.assertIsNone(store.read_session())

    def test_opened_again_later(self):
        self.start_recipe()
        self.tab.keep_session()
        self.reopen(150)                    # too cold to go on, still cooling
        self.assertEqual(self.r.state, 'cooling')
        self.assertTrue(self.tab.continueButton.isHidden())
        self.assertEqual(self.reopen(400)['left'], 0)
        self.assertGreater(len(self.g.graphXValueList), 400)
        self.assertIsNone(self.reopen(2000))

    def test_crashed_or_strange_session(self):
        self.start_recipe()                 # kept every five seconds
        self.assertTrue(self.reopen(1)['left'])
        for text in ('', '[]', '{"at": 1}', '{"at": "x", "graph": 5}'):
            with open(store.session_path(), 'w') as f:
                f.write(text)
            self.assertIsNone(self.reopen(0))
        store.write_session(dict(state='roasting', remaining=1, recipe={'a': 1},
                                 graph=dict(raw=[200], target=[1])))
        self.assertTrue(self.reopen(0))
        self.assertEqual(self.g.graphXValueList, [])

    def test_nothing_is_kept_after_a_finished_roast(self):
        self.run_for(70)
        self.assertIsNotNone(store.read_session())
        self.finish()
        self.assertIsNone(store.read_session())
        self.tab.keep_session()
        self.assertIsNone(store.read_session())

    def test_alarm_shows_and_cools(self):
        self.tab.alarms.rules = [Alarm('START', 3, 'ALERT', 'look'),
                                 Alarm('START', 6, 'COOL', '')]
        self.run_for(3)
        self.assertEqual((self.tab.alarmButton.text(), self.r.state),
                         ('look', 'roasting'))
        self.tab.alarmButton.click()
        self.assertTrue(self.tab.alarmButton.isHidden())
        self.run_for(3)
        self.assertEqual(self.r.state, 'cooling')
        self.assertIn('COOLING', self.tab.alarmButton.text())
        self.tab.clear_roast_tab_gui()
        self.assertTrue(self.tab.alarmButton.isHidden())

    def test_alarms_are_edited_and_kept(self):
        dialog = roastdialogs.AlarmsDialog(None, self.tab.alarms)
        dialog.add()
        dialog.add(Alarm('1C START', 90, 'COOL', 'drop'))
        dialog.table.cellWidget(0, 1).setText('x')
        with self.warned() as warning:
            dialog.store()
        warning.assert_called_once()
        self.assertEqual(self.tab.alarms.rules, [])
        dialog.table.cellWidget(0, 1).setText('410')
        dialog.store()
        again = Alarms()
        again.load()
        self.assertEqual(again.rules, [Alarm('TEMP', 410, 'ALERT', ''),
                                       Alarm('1C START', 90, 'COOL', 'drop')])
        dialog.remove(dialog.table.cellWidget(0, 4))
        self.assertEqual(dialog.table.rowCount(), 1)

    def test_damaged_files_are_kept_aside(self):
        os.makedirs(store.folder())
        with open(store.alarms_path(), 'w') as f:
            f.write('{oops')
        self.tab.alarms.load()
        self.assertEqual(self.tab.alarms.rules, [])
        self.assertTrue(os.path.exists(store.alarms_path() + '.bad'))

    def test_notes_beans_and_log(self):
        store.save_beans([dict(name='Kenya', bought='1000')])
        self.g.notes = dict(bean='Kenya', green='120')      # before the roast
        self.tab.clear_roast_tab_gui()
        self.run_for(70)
        self.finish()
        path = self.g.autosavePath
        self.assertEqual(store.read_notes(path)['bean'], 'Kenya')
        self.g.autosave()                                   # not counted twice
        self.assertEqual(store.beans_used(), {'Kenya': 120})

        log = roastdialogs.RoastLogDialog(None, self.g)
        self.assertEqual(log.table.rowCount(), 1)
        with mock.patch.object(roastdialogs, 'NotesDialog') as dialog:
            dialog.return_value.exec.return_value = 1
            dialog.return_value.notes = dict(bean='Kenya', green='120',
                                             roasted='102', rating='4')
            log.edit()
        self.assertEqual(log.table.item(0, 4).text(), '15.0%')
        self.g.autosave()       # the graph has the new notes too
        self.assertEqual(store.read_notes(path)['rating'], '4')
        log.use()
        self.assertIsNotNone(self.g.reference)
        self.tab.clear_roast_tab_gui()
        self.assertEqual(self.g.notes, {})

        beans = roastdialogs.BeansDialog(None)
        self.assertEqual([beans.table.item(0, c).text() for c in range(4)],
                         ['Kenya', '1000', '120', '880'])
        beans.add('Kenya', '5')
        with self.warned() as warning:
            beans.store()
        warning.assert_called_once()
        beans.table.item(1, 0).setText('Peru')
        beans.store()
        self.assertEqual([b['name'] for b in store.beans()], ['Kenya', 'Peru'])

    def test_notes_dialog(self):
        dialog = roastdialogs.NotesDialog(None, dict(green='100', extra=1))
        dialog.roasted.setText('85')
        self.assertEqual(dialog.loss.text(), '15.0%')
        dialog.green.setText('many')
        with self.warned() as warning:
            dialog.store()
        warning.assert_called_once()
        dialog.green.setText('100,5')
        dialog.store()
        self.assertEqual(dialog.notes,
                         dict(green='100,5', roasted='85', extra=1))

    def test_second_thermometer(self):
        probe = types.SimpleNamespace(two=False, active=True, temp=300.0)
        self.tab.thermometer = probe
        self.run_for(5)
        self.assertEqual(self.g.graphYValueList[-1], 300)
        self.assertGreater(self.g.airValueList[-1], 150)
        self.assertEqual(self.tab.currentTempTitle.text(), 'BEANS / AIR')
        self.tab.thermometer_place = 'air'
        self.assertEqual(self.tab.temperatures(), (self.r.current_temp, 300))

        self.tab.thermometer_place = 'beans'
        probe.temp = None                       # unplugged
        self.run_for(30)
        self.tab.update_data()
        self.assertNotEqual(self.g.graphYValueList[-1],
                            self.g.graphYValueList[-1])     # a gap
        self.assertTrue(self.tab.currentTempLabel.text().startswith('--/'))
        self.g.graphFigure.canvas.draw()
        probe.temp = 320.0
        self.run_for(30)
        self.assertEqual(self.g.graphYValueList[-1], 320)
        out = io.StringIO()
        self.g.write_csv(out)
        out.seek(0)
        self.assertEqual(len(list(csv.DictReader(out))), 65)
        out.seek(0)
        self.assertLess(len(analysis.read_log(out)[0]), 65)
        self.assertEqual(self.r.target_temp, 150)   # never touched


class Probe(Home):
    def test_lines(self):
        for line, celsius, temp in (
                ('412.5', False, 412.5), ('200', True, 392), ('BT=100.0', True, 212),
                ('T1: 212.0C', True, 413.6), ('75.0,410.2,430.1,0,0', False, 410.2),
                ('# 400', False, None), ('nan', False, None), ('', False, None),
                ('0.00', True, None), ('0.0', False, None), ('2000', False, None),
                ('-20', False, None)):
            self.assertEqual(thermometer.parse(line, celsius), temp, line)

    def test_the_roaster_is_no_thermometer(self):
        def port(device, vid, pid):
            return types.SimpleNamespace(device=device, vid=vid, pid=pid,
                                         description='x')
        with mock.patch.object(thermometer.list_ports, 'comports', return_value=[
                port('/dev/a', 0x1A86, 0x5523), port('/dev/b', 0x1A86, 0x7523),
                port('/dev/bluetooth', None, None)]):
            self.assertEqual([p for p, _ in thermometer.ports()], ['/dev/b'])
            with mock.patch.object(thermometer.serial, 'Serial') as opened:
                probe = thermometer.Thermometer()
                probe.start('/dev/a')
                time.sleep(.2)
                probe.stop()
            opened.assert_not_called()

    @unittest.skipIf(pty is None, 'needs a pseudo terminal')
    def test_a_real_serial_line(self):
        master, slave = pty.openpty()
        tty.setraw(master)
        tty.setraw(slave)
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        probe = thermometer.Thermometer()
        self.addCleanup(probe.stop)
        self.assertIsNone(probe.temp)
        probe.start(os.ttyname(slave), celsius=True)
        self.assertEqual(os.read(master, 100), b'READ\n')   # it is open
        for text in (b'9.5\r\n', b'20', b'0.0\r\n'):
            os.write(master, text)
            time.sleep(.1)
        self.wait(lambda: probe.temp == 392)
        with mock.patch.object(thermometer, 'STALE', 0):
            self.assertIsNone(probe.temp)
        probe.stop()
        self.assertFalse(probe.active)

    def wait(self, condition):
        end = time.monotonic() + 5
        while not condition():
            self.assertLess(time.monotonic(), end, 'timed out')
            time.sleep(.02)

    def test_menu_starts_and_stops_it(self):
        r = FakeRoaster()
        recipe, _ = build(r)
        with mock.patch.object(roasters, 'selected_model', lambda: 'sr700'), \
                mock.patch.dict(os.environ, OPENROAST_MOCK='1'):
            window = MainWindow(recipe, r)
            self.addCleanup(window.roast.timer.stop)
            self.addCleanup(window.roast.graphWidget.graphTimer.stop)
            window.fill_thermometer_menu()
            names = {a.text(): a for a in window.thermometerMenu.actions()}
            self.assertTrue(names['Off'].isChecked())
            names['Simulated'].trigger()
            self.wait(lambda: window.roast.thermometer.temp)
            window.set_thermometer(place='air')
            self.assertEqual(window.roast.thermometer_place, 'air')
            window.set_thermometer(port=None)
            self.assertFalse(window.roast.thermometer.active)
            self.assertFalse(window.heatAct.isEnabled())
            window.close()


class HeatControl(Home):
    def test_gains_are_checked_and_kept(self):
        self.assertEqual(roasters.sr700_gains(), roasters.SR700_GAINS)
        r = types.SimpleNamespace(gains=roasters.SR700_GAINS)
        dialog = roastdialogs.HeatDialog(None, r)
        dialog.store()
        self.assertEqual(r.gains, roasters.SR700_GAINS)     # not rounded away
        dialog.boxes[0].setValue(0.05)
        dialog.store()
        self.assertEqual(r.gains, (0.05, 0.0075, 0.01))
        self.assertEqual(roasters.sr700_gains(), r.gains)
        dialog.defaults()
        dialog.store()
        self.assertEqual(roasters.sr700_gains(), roasters.SR700_GAINS)
        for bad in (99, -1, 'x', 'nan'):
            roasters.save_sr700_gains((bad, 0, 0))
            self.assertEqual(roasters.sr700_gains(), roasters.SR700_GAINS)


if __name__ == '__main__':
    unittest.main()
