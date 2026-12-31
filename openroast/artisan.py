# -*- coding: utf-8 -*-
# Released under GPLv3
"""Saved roasts for Artisan, https://artisan-scope.org: File > Import >
Artisan CSV there. Independent implementation of that format."""
import csv
import logging
import os

from openroast import store

# In the order Artisan expects, with our names. It has no place for others.
MARKS = (('CHARGE', 'CHARGE'), ('TP', None), ('DRYe', 'DRY END'),
         ('FCs', '1C START'), ('FCe', '1C END'), ('SCs', '2C START'),
         ('SCe', None), ('DROP', 'DROP'), ('COOL', None))
# Heat and fan are drawn on the axis of the temperatures: 0 to 90 is seen.
EXTRA = (('Roaster', 'Sensor', 1), ('Recipe', 'Target', 1),
         ('Heat x10', 'Heat', 10), ('Fan x10', 'Fan', 10))


def folder():
    return store.roasts_folder() + ' for Artisan'


def _clock(second):
    return '%02d:%02d' % divmod(second, 60)


def convert(roast, target):
    """Write the saved roast as a file that Artisan can import."""
    with open(roast, encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    if len(rows) < 2:
        raise ValueError('There is no roast in this file.')
    marks = {}
    for row in rows:
        for name in (row.get('Event') or '').split('+'):
            marks.setdefault(name, int(float(row['Seconds'])))
    # Artisan ignores the drop if another mark comes after it.
    end = marks.get('DROP', float('inf'))
    marks = {name: at for name, at in marks.items() if at <= end}

    def value(row, column, times=1):
        number = store.number(row.get(column) or None)
        return '-1' if number is None else '%.1f' % (number * times)

    day, clock = os.path.basename(roast)[:19].split('_')  # 2026-12-28_14-05-09
    year, month, date = day.split('-')
    head = ['Date:%s.%s.%s' % (date, month, year), 'Unit:F']
    for theirs, ours in MARKS:
        none = '' if theirs == 'CHARGE' else '00:00'
        head.append('%s:%s' % (theirs, _clock(marks[ours]) if ours in marks
                               else none))
    head.append('Time:' + clock[:5].replace('-', ':'))
    with open(target + '.new', 'w', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, delimiter='\t')
        writer.writerow(head)
        writer.writerow(['Time1', 'Time2', 'ET', 'BT', 'Event'] +
                        [name for name, _, _ in EXTRA])
        charge = marks.get('CHARGE')
        for row in rows:
            second = int(float(row['Seconds']))
            writer.writerow(
                [_clock(second), '' if charge is None or second < charge
                 else _clock(second - charge),
                 value(row, 'Air'), value(row, 'Temperature'),
                 next((theirs for theirs, ours in MARKS
                       if ours and marks.get(ours) == second), '')] +
                [value(row, column, times) for _, column, times in EXTRA])
    os.replace(target + '.new', target)


def write_all():
    """All saved roasts, in a folder of their own. Returns how many."""
    os.makedirs(folder(), exist_ok=True)
    count = 0
    for roast in store.roasts():
        name = os.path.basename(roast)
        try:
            notes = (store.read_notes(roast)
                     if os.path.exists(store.notes_path(roast)) else {})
            title = ''.join(c if c.isalnum() or c in ' ,+-' else '_'
                            for c in str(notes.get('recipe') or ''))[:80]
            convert(roast, os.path.join(
                folder(), (name[:19] + ' ' + title).strip() + '.csv'))
            count += 1
        except (OSError, ValueError, KeyError, TypeError, csv.Error):
            logging.exception('%s is not saved for Artisan', name)
    return count
