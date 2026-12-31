# -*- coding: utf-8 -*-
# Released under GPLv3
"""Web pages with the saved roasts of a recipe in 3D. They work offline."""
import csv
import html
import json
import logging
import os
import re

from openroast import store
from openroast import utils

MOST = 12               # roasts on a page
COOLING = 70            # seconds of it that are shown


def folder():
    return store.roasts_folder() + ' in 3D'


def read(path, probes=1):
    """What the page needs of a roast, None if there is not enough. With two
    probes also the air and the roaster's own sensor."""
    with open(path, encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    temps = [store.number(row['Temperature'] or None) for row in rows]
    targets = [store.number(row.get('Target') or None) or 0 for row in rows]
    heated = [i for i, target in enumerate(targets) if target > 150]
    if not heated or heated[-1] < 60 or temps[0] is None:
        return None
    drop = heated[-1] + 1
    for i, temp in enumerate(temps):        # Openroast was closed meanwhile
        if temp is None:
            later = next((k for k in range(i, len(temps))
                          if temps[k] is not None), None)
            temps[i] = temps[i - 1] if later is None else temps[i - 1] + (
                temps[later] - temps[i - 1]) / (later - i + 1)
    events = {}
    for i, row in enumerate(rows):
        for name in (row.get('Event') or '').split('+'):
            if name in ('CHARGE', 'DRY END', '1C START', '1C END'):
                events[name] = i
    at = os.path.basename(path)             # 2026-12-28_14-05-09.csv
    more = {}
    for key, column in (('a', 'Air'), ('o', 'Sensor')) if probes == 2 else ():
        found = [store.number(row.get(column) or None) for row in rows[:drop]]
        if any(t is not None for t in found):
            more[key] = [None if t is None else round(t) for t in found]
    return dict(more, name=at[5:10] + ' ' + at[11:16].replace('-', ':'),
                t=[round(t) for t in temps[:drop + COOLING]],
                g=[int(t) for t in targets[:drop]], drop=drop, ev=events)


def template():
    with open(utils.get_resource_filename('static/pages/roast3d.html'),
              encoding='utf-8') as f:
        return f.read()


def page(title=None, paths=None):
    """The page of that recipe, or of all roasts, or None without any."""
    found = []
    for path in store.roasts() if paths is None else paths:
        try:
            notes = (store.read_notes(path)
                     if os.path.exists(store.notes_path(path)) else {})
            if title is not None and notes.get('recipe') != title:
                continue
            roast = read(path, notes.get('probes'))
        except (OSError, ValueError, KeyError, TypeError, IndexError,
                csv.Error):
            logging.exception('%s is not on the 3D page', path)
            continue
        if roast:
            if title is None and notes.get('recipe'):
                roast['name'] += ' ' + str(notes['recipe'])
            found.insert(0, roast)
        if len(found) == MOST:
            break
    if not found:
        return None
    text = template()
    # In a script, a name must not be able to end it.
    data = json.dumps(found, separators=(',', ':')).replace('<', '\\u003c')
    text = text.replace('__TITLE__', html.escape(title or 'All roasts'))
    return text.replace('__DATA__', data)


def write(title=None):
    """Save that page. Returns its path or None."""
    text = page(title)
    if text is None:
        return None
    name = re.sub(r'[^\w +,()-]', '_', title or 'All roasts').strip()[:80]
    path = os.path.join(folder(), (name or 'Roast') + '.html')
    os.makedirs(folder(), exist_ok=True)
    with open(path + '.new', 'w', encoding='utf-8') as f:
        f.write(text)
    os.replace(path + '.new', path)
    return path
