# -*- coding: utf-8 -*-
"""Roast curve analysis helpers.

The ideas here (spike-rejecting live smoothing and a rate-of-rise curve)
are modelled on what the Artisan roaster scope does, but this is an
independent implementation, not copied Artisan code.
"""
import ast
import csv
import json
import math
import os
from collections import deque


class LiveSmoother(object):
    """Median-then-mean filter for a stream of temperature samples.

    Impossible readings are replaced by the previous value. The median stage
    rejects spikes of up to two samples; the mean stage removes the remaining
    jitter. Returns NaN, drawn as a gap, until there is a usable reading.
    """

    HOLD = 10       # unusable samples until the curve has a gap

    def __init__(self, median_size=5, mean_size=3):
        self._missing = 0
        self._median = deque(maxlen=median_size)
        self._mean = deque(maxlen=mean_size)
        self._last = None

    VALID = (0, 700)        # deg F, both exclusive

    def process(self, value):
        if (isinstance(value, (int, float)) and
                self.VALID[0] < value <= self.VALID[1]):
            self._last = value
            self._missing = 0
        else:
            self._missing += 1
            if self._missing > self.HOLD:
                self.reset()
        if self._last is None:
            return float('nan')
        self._median.append(self._last)
        ordered = sorted(self._median)
        m = ordered[len(ordered) // 2]
        self._mean.append(m)
        return sum(self._mean) / len(self._mean)

    def reset(self):
        self._median.clear()
        self._mean.clear()
        self._last = None


class RorTracker(object):
    """Incremental rate-of-rise: O(1) amortised per sample."""

    def __init__(self, window=30, min_span=10, mean_size=10):
        self.window = window
        self.min_span = min_span
        self.mean_size = mean_size
        self.reset()

    def reset(self):
        self._samples = deque()
        self._recent = deque(maxlen=self.mean_size)

    def add(self, seconds, temp):
        """Add a sample; return RoR (deg/min) over the trailing window.

        Returns NaN (drawn as a gap) until min_span seconds of history exist,
        because a slope over only a few samples is mostly noise.
        """
        if temp != temp:
            return float('nan')
        self._samples.append((seconds, temp))
        while seconds - self._samples[0][0] > self.window:
            self._samples.popleft()
        t0, y0 = self._samples[0]
        dt = seconds - t0
        if dt < self.min_span:
            return float('nan')
        # The roaster reports whole degrees, so average out the stair-steps.
        self._recent.append((temp - y0) * 60.0 / dt)
        return sum(self._recent) / len(self._recent)


# The axes of all graphs. They stay as they are during a roast.
TEMPS = (150, 550)      # deg F
RATES = (-400, 400)     # deg F/min, see squeeze()
LENGTH = 720            # seconds, without a longer recipe


def squeeze(rate):
    """Place of a rate on its axis: nearly even around 0, where a roast is
    steered, and closer and closer beyond, for the start and the cooling."""
    room = 40.0 if rate > 0 else 10.0
    return room * math.asinh(rate / room)


def unsqueeze(place):
    room = 40.0 if place > 0 else 10.0
    return room * math.sinh(place / room)


def axis_end(end, values, step):
    """end, or if a value is beyond it, the next multiple of step."""
    beyond = max(values, default=end)
    return end if beyond <= end else -(-beyond // step) * step


def axis_start(start, values, step):
    beyond = min(values, default=start)
    return start if beyond >= start else beyond // step * step


def even(values, reach=8):
    """Values averaged with their neighbors, for drawing only. The reach gets
    shorter towards the ends and next to gaps, so nothing lags behind."""
    result, total, count = [], [0.0], len(values)
    gaps = [0] * count                  # samples since the last gap
    for i, value in enumerate(values):
        there = value == value
        total.append(total[-1] + (value if there else 0.0))
        gaps[i] = (gaps[i - 1] if i else 0) + 1 if there else 0
    after = 0
    for i in range(count - 1, -1, -1):
        after = after + 1 if gaps[i] else 0
        if not after:
            result.append(values[i])
            continue
        n = min(reach, after - 1, gaps[i] - 1)
        result.append((total[i + n + 1] - total[i - n]) / (2 * n + 1))
    return result[::-1]


def in_order(before, values, close=4):
    """The names of the values from the lowest to the highest. Those that are
    close stay as they were, or they would change places again and again."""
    order = [name for name in before if name in values]
    order += sorted((name for name in values if name not in order),
                    key=values.get)
    if len(order) != len(before):
        return sorted(values, key=values.get)
    for _ in order:
        for i in range(len(order) - 1):
            a, b = order[i:i + 2]
            if values[a] > values[b] + close:
                order[i:i + 2] = b, a
    return order


def runs(targets):
    """[(end, target)] of a list with a target, or NaN, for every second."""
    result = []
    for second, target in enumerate(targets, 1):
        target = target if target == target else None
        if result and result[-1][1] == target:
            result[-1] = second, target
        else:
            result.append((second, target))
    return result


def same_plan(a, b, now, slack=5):
    """Do two plans, [(end, target)], agree about what is ahead? The clocks of
    the roaster and of the graph are not exactly in step."""
    def ahead(plan, least):
        return [step for step in plan if step[0] > now + least]
    return any(
        len(x) == len(y) and all(
            s[1] == t[1] and abs(s[0] - t[0]) <= slack for s, t in zip(x, y))
        for x, y in ((ahead(a, i), ahead(b, j))
                     for i, j in ((slack, slack), (0, 2 * slack),
                                  (2 * slack, 0))))


# What the user marks during a roast, in the order it happens. DROP is set when
# the heat ends.
EVENTS = ('CHARGE', 'DRY END', '1C START', '1C END', '2C START', 'DROP')


def climb(targets):
    """[(second, deg F)] through the middle of each step that is hotter."""
    middles, first = [], 0
    for i in range(1, len(targets) + 1):
        if i == len(targets) or targets[i][1] != targets[first][1]:
            temp = targets[first][1]
            if not middles or temp > middles[-1][1]:
                middles.append(((targets[first][0] + targets[i - 1][0]) / 2.0,
                                temp))
            first = i
    return middles


def when_as_hot(seconds, before, now):
    """The second at which the climb 'now' is as hot as 'before' was then, None
    if it never is."""
    def between(x, points):
        if x <= points[0][0]:
            return points[0][1] + x - points[0][0]
        for (a, b), (c, d) in zip(points, points[1:]):
            if x <= c:
                return b + (d - b) * (x - a) / (c - a)
        return None
    if seconds >= before[-1][0]:
        temp, over = before[-1][1], seconds - before[-1][0]
    elif seconds <= before[0][0]:
        temp, over = before[0][1], seconds - before[0][0]
    else:
        temp, over = between(seconds, before), 0
    if temp <= now[0][1]:
        return now[0][0] + over
    if temp > now[-1][1] + 5:
        return None
    at = between(temp, [(t, s) for s, t in now])
    return (now[-1][0] if at is None else at) + over


def zones(events, now):
    """[(name, begin, end)] of drying and browning as far as they are known:
    the one under way lasts until now."""
    end = events.get('DROP', now)
    limits = [events.get('CHARGE', 0), events.get('DRY END'),
              events.get('1C START')]
    if limits[1] is None and limits[2] is not None:
        return []                       # nobody knows where drying ended
    result = []
    for name, a, b in zip(('DRY', 'BROWN'), limits, limits[1:]):
        if a is None:
            break
        b = end if b is None else b
        if a < b:
            result.append((name, a, b))
    return result


def phases(events, now):
    """Return [(name, seconds, percent)] for drying, browning, development.

    events maps names to seconds. Phases whose limits are not marked, or are in
    the wrong order, have None instead of numbers. Percentages are of the time
    since the beans went in.
    """
    start, end = events.get('CHARGE', 0), events.get('DROP', now)
    dry, crack = events.get('DRY END'), events.get('1C START')
    total = end - start
    result = []
    for name, a, b in (('DRY', start, dry), ('BROWN', dry, crack),
                       ('DEV', crack, end)):
        if a is None or b is None or not start <= a <= b <= end or total <= 0:
            result.append((name, None, None))
        else:
            result.append((name, b - a, 100.0 * (b - a) / total))
    return result


def read_log(lines):
    """Read a roast saved as CSV: (seconds, temperatures, events).

    Files from before 2.1.0, without the later columns, work too.
    """
    seconds, temps, events = [], [], {}
    for row in csv.DictReader(lines):
        sec = float(row['Seconds'])
        temp = row.get('Smoothed') or row['Temperature']
        if temp in ('', 'None'):
            continue                # no reading
        seconds.append(sec)
        temps.append(float(temp))
        for name in (row.get('Event') or '').split('+'):
            if name in EVENTS:
                events[name] = sec
    if len(seconds) < 2:
        raise ValueError('There is no roast in this file.')
    return seconds, temps, events


# What reading a file that is no roast may raise.
UNREADABLE = (OSError, ValueError, KeyError, TypeError, SyntaxError,
              RecursionError, MemoryError, AttributeError, IndexError,
              csv.Error)


def read_alog(text):
    """Read a roast saved by Artisan, like read_log().

    Such a file is a Python dictionary, or JSON from some other programs. It is
    parsed as data, nothing in it is executed.
    """
    try:
        roast = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        roast = json.loads(text)
    times = [float(t) for t in roast['timex']]

    def curve(name):
        # Artisan writes -1 for a missing reading.
        return {i: float(t) for i, t in enumerate(roast.get(name) or [])
                if i < len(times) and t is not None and 0 < t < 1000}

    # temp2 is the beans, temp1 the air.
    temps = curve('temp2')
    if len(temps) < 2:
        temps = curve('temp1')
    if len(temps) < 2:
        raise ValueError('There is no roast in this file.')
    mode = roast.get('mode')
    # Without a unit: no roast ends below 260 F, and none above 260 C.
    if mode == 'C' or mode != 'F' and max(temps.values()) <= 260:
        temps = {i: t * 9 / 5 + 32 for i, t in temps.items()}

    events = {}
    marks = roast.get('timeindex') or []
    # Artisan has the end of the second crack between the last two.
    for name, number in zip(EVENTS, (0, 1, 2, 3, 4, 6)):
        i = marks[number] if number < len(marks) else -1
        # Not marked is -1 for the charge and 0 for the others.
        if (0 <= i if number == 0 else 0 < i) and i < len(times):
            events[name] = times[i]
    return [times[i] for i in temps], list(temps.values()), events


def read_roast(path):
    """Read a roast of Openroast or Artisan: (seconds, temperatures, events)."""
    if os.path.getsize(path) > 20e6:
        raise ValueError('This file is too large for a roast.')
    with open(path, encoding='utf-8-sig') as f:
        if path.lower().endswith('.alog'):
            return read_alog(f.read())
        return read_log(f)


def read_sensors(path, seconds):
    """(air, roaster's own sensor) of a roast with two probes, for each of these
    seconds. Not a number where there is none."""
    with open(path, encoding='utf-8-sig') as f:
        rows = {float(row['Seconds']): row for row in csv.DictReader(f)}
    return tuple([float(rows.get(s, {}).get(column) or 'nan') for s in seconds]
                 for column in ('Air', 'Sensor'))


if __name__ == '__main__':
    s = LiveSmoother()
    out = [s.process(v) for v in (300, 301, 302, 380, 380, 304, 305, None, 0, 306)]
    assert max(out) < 310, out  # spikes and dropouts rejected
    assert LiveSmoother().process(65535) != 65535
    t = list(range(0, 61))
    tr = RorTracker(30)
    assert abs([tr.add(x, 300 + x) for x in t][-1] - 60.0) < 1e-9
    assert phases({'1C START': 480}, 600)[2] == ('DEV', 120, 20.0)
    print('analysis self-test ok')
