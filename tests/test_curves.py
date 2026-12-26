# -*- coding: utf-8 -*-
"""Awkward roast curves, thermal behaviours and recipes."""
import glob
import json
import logging
import math
import os
import unittest
from collections import deque

import openroast
from openroast.analysis import LiveSmoother, RorTracker
from openroast.controllers.recipe import Recipe, RecipeError, validate_recipe
from openroast.sr900 import SR900, HeatControl

logging.disable(logging.CRITICAL)


def curve(t):
    return 200 + 250 * (1 - math.exp(-t / 300.0))


class Graph(unittest.TestCase):
    def analyse(self, readings):
        smoother, tracker = LiveSmoother(), RorTracker()
        temps = [smoother.process(r) for r in readings]
        return temps, [tracker.add(t, v) for t, v in enumerate(temps)]

    def test_glitches_do_not_reach_the_graph(self):
        for bad, length in ((999, 5), (0, 5), (65535, 5), (None, 5),
                            (float('nan'), 5), (600, 2), (50, 2)):
            with self.subTest(bad=bad):
                data = [curve(t) for t in range(700)]
                data[300:300 + length] = [bad] * length
                temps, ror = self.analyse(data)
                self.assertLess(max(temps), 450)
                self.assertGreaterEqual(min(temps), 200)
                self.assertLess(max(r for r in ror if r == r), 55)
                self.assertGreater(min(r for r in ror if r == r), 0)

    def test_rate_of_rise_is_right_on_a_ramp(self):
        _, ror = self.analyse([200 + t * .5 for t in range(300)])
        self.assertAlmostEqual(ror[-1], 30, places=3)


class Control(unittest.TestCase):
    def roast(self, target=400, gain=60, air_lag=12, bean_lag=25, delay=0,
              probe=lambda t, bean: bean, seconds=900):
        r = SR900()
        r.target_temp = target
        air = bean = 75.0
        seen = deque([bean] * (delay + 1), maxlen=delay + 1)
        heat, peak, stopped = 1, 0, None
        for t in range(seconds):
            seen.append(bean)
            reading = int(probe(t, seen[0]))
            if stopped is None and r._probe_check.failed(
                    t, reading, int(air), r._plausible(reading, int(air))):
                stopped, heat = t, 0
            if stopped is None and t % HeatControl.INTERVAL == 0:
                heat = r._heat_for(reading, int(air))
            for _ in range(10):
                air += (75 + heat * gain - air) * .1 / air_lag
                bean += (air - bean) * .1 / bean_lag
            peak = max(peak, bean)
        return peak, bean, stopped

    def test_overshoot(self):
        for name, plant, limit in (
                ('nominal', {}, 10), ('fast', dict(bean_lag=8), 15),
                ('slow', dict(bean_lag=90), 50),
                ('very slow', dict(bean_lag=180), 50),
                ('delayed', dict(delay=10), 20),
                ('strong', dict(gain=90), 25), ('weak', dict(gain=45), 10)):
            with self.subTest(name):
                peak, end, stopped = self.roast(**plant)
                self.assertIsNone(stopped, 'false probe alarm')
                self.assertLess(peak, 400 + limit)
                self.assertGreater(end, 380)

    def test_failed_probe_ends_the_roast(self):
        for name, probe in (
                ('unplugged', lambda t, b: 72),
                ('stuck', lambda t, b: min(b, 200)),
                ('fell out', lambda t, b: b if t < 120 else 90),
                ('no reading', lambda t, b: 0)):
            with self.subTest(name):
                stopped = self.roast(probe=probe)[2]
                self.assertIsNotNone(stopped)
                self.assertLess(stopped, 170)


class BadRecipes(unittest.TestCase):
    good = dict(targetTemp=300, fanSpeed=5, sectionTime=30)

    def test_bundled_recipes_are_valid(self):
        root = os.path.join(os.path.dirname(openroast.__file__), 'static')
        files = glob.glob(root + '/Recipes/**/*.json', recursive=True)
        self.assertTrue(files)
        for name in files:
            with open(name, encoding='utf-8') as f:
                validate_recipe(json.load(f))

    def test_bad_values_are_refused(self):
        validate_recipe({'steps': [self.good]})
        for change in (dict(fanSpeed=0), dict(fanSpeed=12), dict(fanSpeed='5'),
                       dict(targetTemp=100), dict(targetTemp=600),
                       dict(targetTemp='400'), dict(targetTemp=412.5),
                       dict(sectionTime=-5), dict(sectionTime='30'),
                       dict(sectionTime=None), dict(sectionTime=True)):
            with self.subTest(change):
                with self.assertRaises(RecipeError):
                    validate_recipe({'steps': [self.good,
                                               dict(self.good, **change)]})
        for recipe in ({}, {'steps': []}, {'steps': 3}, {'steps': [1]}, [], 1):
            with self.subTest(recipe):
                with self.assertRaises(RecipeError):
                    validate_recipe(recipe)

    def test_roaster_cools_if_a_step_fails(self):
        class Roaster(object):
            state = 'roasting'
            time_remaining = 0

            def cool(self):
                self.state = 'cooling'

            def roast(self):
                raise RuntimeError('USB unplugged')

        roaster = Roaster()
        recipe = Recipe(roaster, None)
        recipe.load_recipe_json({'steps': [self.good, self.good]})
        recipe.move_to_next_section()       # must not raise
        self.assertEqual(roaster.state, 'cooling')
        self.assertGreater(roaster.time_remaining, 0)
        self.assertFalse(recipe.check_recipe_loaded())


if __name__ == '__main__':
    unittest.main()
