# -*- coding: utf-8 -*-
"""Roast curve analysis helpers.

The ideas here (spike-rejecting live smoothing and a rate-of-rise curve)
are modelled on what the Artisan roaster scope does, but this is an
independent implementation, not copied Artisan code.
"""
import csv
from collections import deque


class LiveSmoother(object):
    """Median-then-mean filter for a stream of temperature samples.

    Impossible readings are replaced by the previous value. The median stage
    rejects spikes of up to two samples; the mean stage removes the remaining
    jitter. Returns NaN, drawn as a gap, until there is a usable reading.
    """

    def __init__(self, median_size=5, mean_size=3):
        self._median = deque(maxlen=median_size)
        self._mean = deque(maxlen=mean_size)
        self._last = None

    VALID = (0, 700)        # deg F, both exclusive

    def process(self, value):
        if (isinstance(value, (int, float)) and
                self.VALID[0] < value <= self.VALID[1]):
            self._last = value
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


# What the user marks during a roast, in the order it happens. DROP is set when
# the heat ends.
EVENTS = ('CHARGE', 'DRY END', '1C START', '1C END', '2C START', 'DROP')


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
        seconds.append(sec)
        temps.append(float(temp))
        for name in (row.get('Event') or '').split('+'):
            if name in EVENTS:
                events[name] = sec
    if len(seconds) < 2:
        raise ValueError('There is no roast in this file.')
    return seconds, temps, events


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
