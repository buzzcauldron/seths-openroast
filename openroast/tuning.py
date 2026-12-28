# -*- coding: utf-8 -*-
# Released under GPLv3
"""Improves the projection with the roasts that were saved.

It repeats earlier roasts with other settings of projection.Model and keeps what
would have projected them better. The latest roasts are held back: new settings
are only used if they are better for those too, which had no part in choosing.
"""
import csv
import math

from openroast import analysis
from openroast import projection

LEAST = 5               # roasts, fewer say too little
MOST = 30               # the latest ones
AHEAD = (30, 60, 120)   # seconds
STEPS = (1.6, 1 / 1.6)
RANGE = 5.0             # times more or less than the defaults
WORTH = 0.97            # of the error before, or it is not worth it


def read(path):
    """[(sensor, target, fan, heat)] of a saved roast, or None if it was too
    short or is from an older version."""
    with open(path, encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    if not rows or rows[0].get('Sensor') is None or rows[0].get('Fan') is None:
        return None
    roast = [tuple(float(row[name]) if row[name] else None
                   for name in ('Sensor', 'Target', 'Fan', 'Heat'))
             for row in rows]
    return roast if sum(r[1] is not None for r in roast) >= 180 else None


def replay(roast, control, settings, learned):
    """(errors of the projections, what was learned)"""
    model = projection.Pair(control, learned, settings)
    nan = float('nan')
    ends = analysis.runs([nan if r[1] is None else r[1] for r in roast])
    heat = max(i for i, r in enumerate(roast, 1) if r[1] is not None)
    errors = []
    for second, reading in enumerate(roast, 1):
        model.add(*reading)
        if second % 20 or second < 40 or second >= heat:
            continue
        plan, start = [], second
        for end, target in ends:
            if end > start:
                plan.append((end - start, target))
                start = end
        fans, at = [], second
        for seconds, _ in plan:
            fans.append(roast[at][2])
            at += seconds
        points = dict(model.project(plan, fans))
        for ahead in AHEAD:
            if second + ahead <= heat and ahead in points:
                actual = roast[second + ahead - 1][0]
                if actual is not None:
                    errors.append(abs(points[ahead] - actual))
    return errors, model.learned()


class Stopped(Exception):
    pass


def error(roasts, new_control, settings, stop=None):
    """Mean error of each roast, oldest first; each begins with what the three
    before it showed. roasts: [(bean, readings)]"""
    result, before = [], []
    for bean, roast in roasts:
        if stop and stop():
            raise Stopped
        same = [l for b, l in before if bean and b == bean]
        learned = (same or [l for _, l in before])[-3:]
        errors, found = replay(roast, new_control(), settings, learned)
        result.append(sum(errors) / len(errors) if errors else 0.0)
        if found:
            before.append((bean, found))
    return result


def valid(settings):
    """Are these complete, and not far from the defaults?"""
    try:
        for name, default in projection.DEFAULTS.items():
            if len(settings[name]) != len(default):
                return False
            for i, (value, usual) in enumerate(zip(settings[name], default)):
                if name == 'first' and i < 3:       # logarithms
                    inside = abs(value - usual) <= math.log(RANGE) + 1e-6
                else:
                    inside = usual / RANGE <= value * 1.000001 and (
                        value <= usual * RANGE * 1.000001)
                if not inside:
                    return False
    except (KeyError, TypeError):
        return False
    return True


def changed(settings, name, i, factor):
    values = list(settings[name])
    if name == 'first' and i < 3:
        values[i] += math.log(factor) / 2
    else:
        values[i] *= factor
    return dict(settings, **{name: tuple(values)})


def improve(*args, **options):
    """See _improve(). None if it was stopped."""
    try:
        return _improve(*args, **options)
    except Stopped:
        return None


def _improve(roasts, new_control, settings=None, progress=None, stop=None):
    """roasts: [(bean, readings)], oldest first. Returns a dict with the new
    settings, or None for settings if the present ones stay, and the errors
    before and after for the roasts that were held back."""
    if len(roasts) < LEAST:
        raise ValueError('%d roasts are needed.' % LEAST)
    settings = settings or projection.DEFAULTS
    held = max(2, len(roasts) // 4)
    trained = roasts[:-held]

    def cost(candidate):
        errors = error(trained, new_control, candidate, stop)
        return sum(errors) / len(errors)

    def held_back(candidate):
        errors = error(roasts, new_control, candidate, stop)[-held:]
        return sum(errors) / len(errors)

    best, least = settings, cost(settings)
    tries = [(name, i, factor) for _ in range(2)
             for name, values in projection.DEFAULTS.items()
             for i in range(len(values)) for factor in STEPS]
    for n, (name, i, factor) in enumerate(tries):
        if progress:
            progress(100 * n // len(tries))
        candidate = changed(best, name, i, factor)
        if not valid(candidate):
            continue
        found = cost(candidate)
        if found < least - 0.01:
            best, least = candidate, found
    before, after = held_back(settings), held_back(best)
    better = best is not settings and after < before * WORTH
    return dict(settings=best if better else None, before=before, after=after,
                roasts=len(roasts), held=held)
