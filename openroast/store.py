# -*- coding: utf-8 -*-
# Released under GPLv3
"""What Openroast keeps in Documents/Openroast: roasts, notes, beans, alarms.

A roast is a CSV file. Its notes are in a JSON file with the same name. How
much of a bean is left is worked out from those notes, so nothing is counted
twice when a roast is saved again.
"""
import csv
import json
import logging
import os
import shutil
import time

from openroast import analysis
from openroast import projection
from openroast import tools
from openroast import tuning


def folder():
    return os.path.expanduser('~/Documents/Openroast')


def roasts_folder():
    # Keep practice with the simulated roaster apart from real roasts.
    simulated = os.environ.get('OPENROAST_MOCK', '0') == '1'
    return os.path.join(folder(), 'Simulated Roasts' if simulated else 'Roasts')


def read_json(path, kind):
    """The contents if they are of that kind (list or dict), else an empty one.
    A damaged file is kept aside, as it will be overwritten."""
    try:
        with open(path, encoding='utf-8') as f:
            value = json.load(f)
        if isinstance(value, kind):
            return value
    except FileNotFoundError:
        return kind()
    except (OSError, ValueError):
        pass
    logging.error('%s cannot be read', path)
    try:
        shutil.copy2(path, path + '.bad')
    except OSError:
        pass
    return kind()


def write_json(path, value):
    """Replace the file as a whole, so that it is never half written."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.new', 'w', encoding='utf-8') as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
    os.replace(path + '.new', path)


def number(value):
    """A number typed by the user, or None."""
    try:
        value = float(str(value).replace(',', '.'))
    except ValueError:
        return None
    return value if 0 <= value < 1e6 else None


# -- notes --------------------------------------------------------------------

def notes_path(roast):
    return os.path.splitext(roast)[0] + '.json'


def read_notes(roast):
    return read_json(notes_path(roast), dict)


def write_notes(roast, notes):
    write_json(notes_path(roast), notes)


def loss(notes):
    """Weight lost in the roast in percent, or None."""
    green, roasted = number(notes.get('green')), number(notes.get('roasted'))
    if not green or not roasted or roasted > green:
        return None
    return 100.0 * (green - roasted) / green


def roasts(limit=200, where=None):
    """Paths of the saved roasts, latest first."""
    where = where or roasts_folder()
    try:
        names = os.listdir(where)
    except OSError:
        return []
    return [os.path.join(where, name)
            for name in sorted(names, reverse=True)
            if name.endswith('.csv')][:limit]


def summary(roast):
    """What the roast log shows of a roast."""
    result = dict(path=roast, date=os.path.basename(roast)[:16].replace(
        '_', ' '), notes=read_notes(roast), seconds=None, development=None)
    try:
        seconds, _, events = analysis.read_roast(roast)
    except analysis.UNREADABLE:
        return result
    end = events.get('DROP', seconds[-1])
    result['seconds'] = end - events.get('CHARGE', seconds[0])
    result['development'] = analysis.phases(events, end)[2][2]
    return result


# -- the roast under way ------------------------------------------------------

RESTORE = 900           # seconds in which a roast comes back
COOLING = 180           # that is how long the roaster cools after we are gone


def marks_before(recipe, longest=3):
    """When the beans were dry and cracked in the latest roasts of a recipe,
    or else of its bean: [(green ounces or None, {event: seconds after the
    beans went in}, [(seconds after that, bean temperature)], targets)],
    latest first. There is no curve without a probe that was in the beans.
    targets: [(seconds, deg F)] if it was another recipe, else None. For a bean
    that is new, the latest roast of any with such a curve: how the heat rises
    matters more than the bean."""
    same, others, any_bean = [], [], []
    for path in roasts():
        if not os.path.exists(notes_path(path)):
            continue
        notes = read_notes(path)
        name = notes.get('recipe')
        if not isinstance(name, str):
            continue
        found = (same if name == recipe else
                 others if bean_in(name) == bean_in(recipe) else any_bean)
        if len(found) == (1 if found is any_bean else longest) or (
                found is any_bean and notes.get('probes') != 2):
            continue
        try:
            seconds, temps, events = analysis.read_roast(path)
        except analysis.UNREADABLE:
            continue
        start = events.get('CHARGE')
        marks = {} if start is None else {
            n: events[n] - start for n in ('DRY END', '1C START')
            if events.get(n, start) > start}
        if marks:
            green = number(notes.get('green'))
            curve = [] if (notes.get('probes') != 2 or
                           notes.get('probe') == 'not in the beans') else [
                (s - start, t) for s, t in zip(seconds, temps)
                if start <= s <= events.get('DROP', seconds[-1]) and t == t]
            if curve or found is not any_bean:
                found.append((
                    green / 28.35 if green else None, marks, curve,
                    None if name == recipe else [
                        (s - start, t) for s, t in targets(path)
                        if s < events.get('DROP', seconds[-1])]))
    found = same or others or any_bean
    if not any(curve for _, _, curve, _ in found):      # only that from others
        found = found + [(green, {}, curve, aims) for green, _, curve, aims in
                         others + any_bean if curve][:1]
    return found


def time_per_ounce(recipe):
    """How much longer first crack takes with an ounce more, as a part of the
    time with 4 oz, from the roasts of this recipe; None if they cannot tell.
    With few roasts it stays near the usual value."""
    known = [(green, marks['1C START']) for green, marks, _, aims in
             marks_before(recipe, 12)
             if green and green >= 3.9 and aims is None and
             '1C START' in marks]       # fewer beans are not faster
    if len(known) < 2:
        return None
    middle = sum(g for g, _ in known) / len(known)
    mean = sum(s for _, s in known) / len(known)
    spread = sum((g - middle) ** 2 for g, _ in known)
    if max(g for g, _ in known) - min(g for g, _ in known) < 0.7:
        return None
    slope = sum((g - middle) * (s - mean) for g, s in known) / spread
    usual = mean + slope * (4 - middle)
    if usual <= 0:
        return None
    found = min(0.15, max(0.03, slope / usual))
    return round((found * (len(known) - 1) + 0.1) / len(known), 4)


def targets(roast):
    """[(second, deg F)] that a saved roast aimed at."""
    with open(roast, encoding='utf-8-sig') as f:
        return [(int(row['Seconds']), float(row['Target']))
                for row in csv.DictReader(f)
                if number(row.get('Target')) and row['Seconds'].isdigit()]


def chosen_path():
    return os.path.join(folder(), 'chosen.json')


def session_path():
    simulated = os.environ.get('OPENROAST_MOCK', '0') == '1'
    return os.path.join(folder(), 'simulated-session.json' if simulated
                        else 'session.json')


def write_session(session):
    try:
        write_json(session_path(), dict(session, at=time.time()))
    except (OSError, TypeError, ValueError):
        logging.exception('the roast under way could not be kept')


def end_session():
    try:
        os.remove(session_path())
    except OSError:
        pass


def read_session():
    """The roast that was under way when Openroast ended a short time ago, with
    its 'age' and the seconds of cooling that are 'left'. Or None."""
    session = read_json(session_path(), dict)
    try:
        age = time.time() - session['at']
        if not 0 <= age < RESTORE or not session['graph']['raw']:
            return None
        cooling = (COOLING if session['state'] == 'roasting' else
                   session['remaining'])
        return dict(session, age=age, left=int(max(0, cooling - age)))
    except (KeyError, TypeError):
        return None


# -- what earlier roasts showed ----------------------------------------------

LEARN_FROM = 3
_learned = {}               # {path: (time of the file, result)}


def _learn(path, control, settings=None):
    """What projection.Model finds out from a saved roast, or None."""
    changed = os.path.getmtime(path)
    if _learned.get(path, (None,))[0] == changed:
        return _learned[path][1]
    model = projection.Model(control, settings=settings)
    with open(path, encoding='utf-8') as f:
        for row in csv.DictReader(f):
            if row.get('Sensor') is None or row.get('Fan') is None:
                break                           # saved by an older version
            sensor, target, fan, heat = (
                float(row[name]) if row[name] else None
                for name in ('Sensor', 'Target', 'Fan', 'Heat'))
            model.add(sensor, target, fan, heat)
    result = model.learned()
    _learned[path] = changed, result
    return result


def learned(bean, new_control=None, roaster=None):
    """From the latest roasts of that bean, or if there are none of any, in
    the same kind of roaster."""
    same, others = [], []
    for path in roasts(limit=30):
        notes = read_notes(path) if os.path.exists(notes_path(path)) else {}
        if notes.get('roaster') != roaster:
            continue
        same_bean = bool(bean) and notes.get('bean') == bean
        if len(same if same_bean else others) == LEARN_FROM:
            continue
        try:
            result = _learn(path, new_control() if new_control else None,
                            projection_settings(roaster))
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError,
                csv.Error):
            continue
        if result:
            (same if same_bean else others).append(result)
    return same or others


def bean_in(title):
    """The bean in the title of a recipe: 'Peru Chirinos, City+'."""
    return str(title or '').rsplit(',', 1)[0].strip()


def bean_of(notes):
    """The bean of a roast with these notes, '' if it is not known."""
    return str(notes.get('bean') or '').strip() or bean_in(notes.get('recipe'))


def same_bean(one, other):
    return one.casefold() == other.casefold()


def first_crack(roaster):
    """What the roaster's own sensor read at first crack: the middle of the
    latest roasts in which it was marked. None with fewer than two."""
    found = []
    for path in roasts(limit=30):
        notes = read_notes(path) if os.path.exists(notes_path(path)) else {}
        if notes.get('roaster') != roaster:
            continue
        try:
            with open(path, encoding='utf-8') as f:
                rows = list(csv.DictReader(f))
            for i, row in enumerate(rows):
                if '1C START' in (row.get('Event') or '').split('+'):
                    # The sensor swings by 10 degrees: 20 seconds around it.
                    near = [float(r['Sensor']) for r in
                            rows[max(0, i - 10):i + 11] if r['Sensor']]
                    found.append(sum(near) / len(near))
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError,
                csv.Error):
            continue
        if len(found) == 7:
            break
    return sorted(found)[len(found) // 2] if len(found) >= 2 else None


def save_recipe(recipe):
    """In My Recipes, never over another one. Returns the path."""
    base = os.path.join(folder(), 'Recipes', 'My Recipes', tools.format_filename(
        recipe['roastName'][:80]).strip('._') or 'suggestion')
    path, number = base + '.json', 2
    while os.path.exists(path):
        path, number = '%s_%d.json' % (base, number), number + 1
    write_json(path, recipe)
    return path


def _projection_path():
    return os.path.join(folder(), 'projection.json')


def projection_settings(roaster):
    """What tuning.py found for that kind of roaster, or None."""
    settings = read_json(_projection_path(), dict).get(roaster)
    return settings if settings and tuning.valid(settings) else None


def save_projection_settings(roaster, settings):
    """None goes back to the defaults."""
    everything = read_json(_projection_path(), dict)
    everything.pop(roaster, None)
    if settings:
        everything[roaster] = settings
    write_json(_projection_path(), everything)
    _learned.clear()


def roasts_to_tune(roaster):
    """[(bean, readings)] for tuning.improve(), oldest first."""
    found = []
    for path in roasts():
        notes = read_notes(path) if os.path.exists(notes_path(path)) else {}
        if notes.get('roaster') != roaster:
            continue
        try:
            readings = tuning.read(path)
        except (OSError, ValueError, KeyError, TypeError, csv.Error):
            continue
        if readings:
            found.append((notes.get('bean'), readings))
        if len(found) == tuning.MOST:
            break
    return found[::-1]


def bean_scores():
    """{bean: (percent close, mean error, roasts)} of the projections."""
    found = {}
    for path in roasts(limit=None):
        if os.path.exists(notes_path(path)):
            notes = read_notes(path)
            score = notes.get('projected')
            if notes.get('bean') and isinstance(score, dict):
                found.setdefault(notes['bean'], []).append(score)
    result = {}
    for bean, scores in found.items():
        try:
            count = sum(s['count'] for s in scores)
            result[bean] = (sum(s['close'] * s['count'] for s in scores) / count,
                            sum(s['error'] * s['count'] for s in scores) / count,
                            len(scores))
        except (KeyError, TypeError, ZeroDivisionError):
            continue
    return result


# -- beans --------------------------------------------------------------------

def _beans_path():
    return os.path.join(folder(), 'beans.json')


def beans():
    """[{'name': ..., 'bought': grams}]"""
    return [b for b in read_json(_beans_path(), list)
            if isinstance(b, dict) and b.get('name')]


def save_beans(value):
    write_json(_beans_path(), value)


def beans_used():
    """Grams roasted by name of the bean."""
    used = {}
    for roast in roasts(limit=None):
        if os.path.exists(notes_path(roast)):
            notes = read_notes(roast)
            name = notes.get('bean')
            used[name] = used.get(name, 0) + (number(notes.get('green')) or 0)
    return used


# -- alarms -------------------------------------------------------------------

def alarms_path():
    return os.path.join(folder(), 'alarms.json')
