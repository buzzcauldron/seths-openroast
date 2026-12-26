# -*- coding: utf-8 -*-
"""Roast curve analysis helpers.

The ideas here (spike-rejecting live smoothing and a rate-of-rise curve)
are modelled on what the Artisan roaster scope does, but this is an
independent implementation, not copied Artisan code.
"""
from collections import deque


class LiveSmoother(object):
    """Median-then-mean filter for a stream of temperature samples.

    The median stage rejects single-sample spikes (common with the SR700's
    thermistor); the mean stage removes the remaining jitter.
    """

    def __init__(self, median_size=3, mean_size=3):
        self._median = deque(maxlen=median_size)
        self._mean = deque(maxlen=mean_size)

    def process(self, value):
        self._median.append(value)
        ordered = sorted(self._median)
        m = ordered[len(ordered) // 2]
        self._mean.append(m)
        return sum(self._mean) / len(self._mean)

    def reset(self):
        self._median.clear()
        self._mean.clear()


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


def development_time_ratio(seconds, first_crack_s):
    """Development time ratio: time after first crack / total time."""
    if not seconds or first_crack_s is None or seconds[-1] <= 0:
        return None
    return max(seconds[-1] - first_crack_s, 0) / float(seconds[-1])


if __name__ == '__main__':
    s = LiveSmoother()
    out = [s.process(v) for v in (300, 301, 999, 303, 304)]
    assert max(out) < 400, out  # spike rejected
    t = list(range(0, 61))
    tr = RorTracker(30)
    assert abs([tr.add(x, 300 + x) for x in t][-1] - 60.0) < 1e-9
    assert development_time_ratio([0, 600], 480) == 0.2
    print('analysis self-test ok')
