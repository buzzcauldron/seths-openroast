# -*- coding: utf-8 -*-
# Released under GPLv3
"""How the rest of a roast will go.

The heater warms the air and the air warms the beans, both with a delay. How
strong the heater is and how long the delays are differs between roasters, beans
and amounts, so a Kalman filter works it out from the readings while they come
in. For the projection the same control that drives the heater is run ahead over
the rest of the recipe.
"""
import copy
import math

import numpy as np

ROOM = 75.0
FLOOR = 150              # the SR700 says this for all that is colder
EVERY = 2               # seconds between updates of the heat, both roasters
FULL = 8.0              # heat levels
FAN = 6                 # the fan speed that the power is given for

# The numbers below were tuned on simulated roasters, not on a real one.
# What is estimated: temperature of the heat and of the beans, logarithms of the
# power (deg F above the room at full heat) and of both delays (seconds), what
# each fan step takes away, and a drift in deg F/s for all the rest.
HEAT, BEANS, POWER, SLOW_HEAT, SLOW_BEANS, FAN_LOSS, DRIFT = range(7)
DEFAULTS = dict(
    first=(math.log(450), math.log(15), math.log(60), 0.06),
    unsure=(0.35, 0.3, 0.3, 0.05),
    # Earlier roasts narrow that down. The next one is still a bit different.
    learned=(0.05, 0.3, 0.3, 0.01),
    wander=(0.8, 0.13, 0.002, 0.0016, 0.0008, 0.0005, 0.01),    # in a second
    drift_lasts=(150.0,),   # seconds
)
COOLS = 90.0            # seconds, until a roast has shown how fast


class Model(object):
    def __init__(self, control=None, learned=None, settings=None):
        """control: has update(temp, target), returns the heat level.
        learned: what learned() of earlier roasts returned. settings: like
        DEFAULTS, see tuning.py."""
        self.settings = settings or DEFAULTS
        self._wander = np.diag(np.square(self.settings['wander']))
        self._drift_stays = 1 - 1 / self.settings['drift_lasts'][0]
        self.control = copy.deepcopy(control)
        self.learned_before = list(learned or [])
        self.x = None
        self.seconds = 0
        self.level = 0.0
        self.cools = COOLS
        known = [l['cools'] for l in self.learned_before if l.get('cools')]
        if known:
            self.cools = sum(known) / len(known)
        self._cooling = []

    def _begin(self, temp):
        values, spread = self.settings['first'], self.settings['unsure']
        if self.learned_before:
            values = np.mean([l['values'] for l in self.learned_before], axis=0)
            spread = self.settings['learned']
        self.x = np.array([temp, temp, *values, 0.0])
        self.p = np.diag(np.square([25.0, 2.0, *spread, 0.02]))

    def add(self, temp, target, fan, level=None):
        """The readings of one second. target: None while cooling. level: of
        the heat, None if the roaster does not tell it."""
        if temp is None or not 32 <= temp <= 700:       # NaN too
            temp = None
        if self.x is None:
            if temp is None:
                return
            self._begin(temp)
            if temp == FLOOR:
                self.p[BEANS, BEANS] = self.p[HEAT, HEAT] = 40.0 ** 2
        if temp == FLOOR and target is not None:
            temp = None
        self.seconds += 1
        if target is None:
            self.level = 0.0
            if temp is not None:
                self._cooled(temp)
            return
        if self.control is not None and self.seconds % EVERY == 0:
            replayed = self.control.update(
                self.x[BEANS] if temp is None else temp, target)
            self.level = float(replayed)
        if level is not None:
            self.level = float(level)
        self._advance(fan or FAN)
        if temp is not None:
            self._correct(temp)

    def _advance(self, fan):
        x = self.x
        a, b = math.exp(-x[SLOW_HEAT]), math.exp(-x[SLOW_BEANS])
        rise = (math.exp(x[POWER] - x[FAN_LOSS] * (fan - FAN)) *
                self.level / FULL)
        toward = ROOM + rise - x[HEAT]
        gap = x[HEAT] - x[BEANS]
        f = np.eye(7)
        f[HEAT, HEAT] -= a
        f[HEAT, POWER] = a * rise
        f[HEAT, SLOW_HEAT] = -a * toward
        f[HEAT, FAN_LOSS] = -a * rise * (fan - FAN)
        f[BEANS, HEAT] = b
        f[BEANS, BEANS] -= b
        f[BEANS, SLOW_BEANS] = -b * gap
        f[BEANS, DRIFT] = 1.0
        f[DRIFT, DRIFT] = self._drift_stays
        x[HEAT] += a * toward
        x[BEANS] += b * gap + x[DRIFT]
        x[DRIFT] *= f[DRIFT, DRIFT]
        self.p = f @ self.p @ f.T + self._wander

    def _correct(self, temp):
        error = temp - self.x[BEANS]
        if abs(error) > 30 and self.p[BEANS, BEANS] < 100:
            self.p[BEANS, BEANS] += 4.0         # a spike, or it did jump
            return
        gain = self.p[:, BEANS] / (self.p[BEANS, BEANS] + 1.0)
        self.x = self.x + gain * error
        self.p = self.p - np.outer(gain, self.p[BEANS])
        self.p = (self.p + self.p.T) / 2
        # stay with what a roaster can be
        for i, low, high in ((POWER, 100, 1500), (SLOW_HEAT, 2, 120),
                             (SLOW_BEANS, 10, 400)):
            self.x[i] = min(math.log(high), max(math.log(low), self.x[i]))
        self.x[FAN_LOSS] = min(0.15, max(-0.02, self.x[FAN_LOSS]))

    def _cooled(self, temp):
        self.x[BEANS] = temp
        self._cooling.append(temp)
        first = self._cooling[0]
        # from where it really falls, on a logarithmic scale
        inside = [(i, math.log(t - ROOM)) for i, t in enumerate(self._cooling)
                  if ROOM + 20 < t < first - 15]
        if len(inside) >= 10:
            (i, a), (j, b) = inside[0], inside[-1]
            if a > b:
                self.cools = min(400.0, max(15.0, (j - i) / (a - b)))

    def coast(self, x, inputs):
        """The beans after these [(level, fan)], from an earlier state."""
        a, b = math.exp(-x[SLOW_HEAT]), math.exp(-x[SLOW_BEANS])
        heat, beans, drift = x[HEAT], x[BEANS], x[DRIFT]
        for level, fan in inputs:
            rise = math.exp(x[POWER] - x[FAN_LOSS] * (fan - FAN)) * level / FULL
            heat += a * (ROOM + rise - heat)
            beans += b * (heat - beans) + drift
            drift *= self._drift_stays
        return beans

    def learned(self):
        """What the next roasts can begin with. None after too short a roast."""
        if self.x is None or self.seconds < 180:
            return None
        return dict(values=[float(v) for v in self.x[POWER:DRIFT]],
                    cools=self.cools if len(self._cooling) > 20 else None)

    def project(self, plan, fans=(), temp=None, least=150.0):
        """[(seconds from now, temp)], every second. plan: [(seconds, target or
        None to cool)], fans: speeds for the same steps. temp: to begin with,
        before the first reading."""
        if self.x is None:
            if temp is None:
                return []
            self._begin(temp)
            x, self.x = list(self.x), None
        else:
            x = [float(v) for v in self.x]
        control, level = copy.deepcopy(self.control), self.level
        a, b = math.exp(-x[SLOW_HEAT]), math.exp(-x[SLOW_BEANS])
        heat, beans, drift = x[HEAT], x[BEANS], x[DRIFT]
        second, points = 0, [(0, beans)]
        falling = min(1.0, len(self._cooling) / 10.0)
        for i, (seconds, target) in enumerate(plan):
            fan = fans[i] if i < len(fans) and fans[i] else FAN
            power = math.exp(x[POWER] - x[FAN_LOSS] * (fan - FAN))
            for _ in range(int(seconds)):
                second += 1
                if target is None:
                    falling = min(1.0, falling + 0.1)
                    beans += falling * (ROOM - beans) / self.cools
                    if beans < least:
                        return points
                else:
                    if control is not None and (
                            self.seconds + second) % EVERY == 0:
                        level = float(control.update(beans, target))
                    heat += a * (ROOM + power * level / FULL - heat)
                    beans += b * (heat - beans) + drift
                    drift *= self._drift_stays
                points.append((second, beans))
        return points


class Held(object):
    """Heat that is set by hand, in place of a control."""
    def __init__(self, level):
        self.level = level

    def update(self, temp, target):
        return self.level


class Pair(object):
    """Two models of a roast: one that begins with what earlier roasts showed,
    and one that does not. If the earlier ones mislead, because they were of
    something else or went wrong, the other one is used."""
    AHEAD = 40              # seconds over which they are compared
    EVERY = 5
    MUCH = 1.3              # times worse, before the memory is given up

    def use(self, control):
        """Go on with another control of the heat."""
        for model in self.models:
            model.control = copy.deepcopy(control)

    def __init__(self, control=None, learned=None, settings=None):
        self.models = [Model(control, None, settings)]
        if learned:
            self.models.insert(0, Model(control, learned, settings))
        self._past = []             # [(level, fan)]
        self._states = [{} for _ in self.models]
        self._errors = [0.0] * len(self.models)

    @property
    def best(self):
        if len(self.models) > 1 and (
                self._errors[0] > self.MUCH * self._errors[1] + 1.0):
            return self.models[1]
        return self.models[0]

    @property
    def x(self):
        return self.models[0].x

    def add(self, temp, target, fan, level=None):
        for model in self.models:
            model.add(temp, target, fan, level)
        if len(self.models) < 2 or target is None or self.x is None:
            return
        self._past.append((self.models[0].level, fan or FAN))
        now = len(self._past)
        if now % self.EVERY:
            return
        for i, model in enumerate(self.models):
            before = self._states[i].pop(now - self.AHEAD, None)
            self._states[i][now] = model.x.copy()
            if before is not None:
                error = abs(model.coast(before, self._past[-self.AHEAD:]) -
                            self.models[1].x[BEANS])
                self._errors[i] += (error - self._errors[i]) / 4

    def project(self, *args, **options):
        return self.best.project(*args, **options)

    def learned(self):
        return self.best.learned()


class Probe(object):
    """A second sensor, by what it is from the one that has the control."""

    def __init__(self):
        self._gaps = []

    def add(self, temp, controlled):
        if controlled is not None and temp == temp:
            self._gaps.append(temp - controlled)

    def shift(self, points):
        """What to add to each projected point. It begins with the present
        gap and goes to the usual one of the last two minutes."""
        if not self._gaps:
            return [0.0] * len(points)
        recent = self._gaps[-120:]
        usual = sorted(recent)[len(recent) // 2]
        # the middle one of a few: a single wrong reading does not count
        now = sorted(recent[-5:])[len(recent[-5:]) // 2]
        return [usual + (now - usual) * math.exp(-s / 20.0) for s, _ in points]


class Score(object):
    """How good the projections of a roast were."""
    AHEAD = 120             # seconds
    CLOSE = 10              # deg F

    def __init__(self):
        self._expected = {}
        self._errors = []

    def expect(self, second, temp):
        self._expected[second] = temp

    def forget(self):
        """The plan was changed, so what was projected does not count."""
        self._expected.clear()

    def check(self, second, temp):
        expected = self._expected.pop(second, None)
        if expected is not None and temp == temp:
            self._errors.append(abs(temp - expected))

    def result(self):
        """None, or how many percent were close, the mean error, how many."""
        count = len(self._errors)
        if not count:
            return None
        return dict(close=100.0 * sum(e <= self.CLOSE for e in self._errors) /
                    count, error=sum(self._errors) / count, count=count)
