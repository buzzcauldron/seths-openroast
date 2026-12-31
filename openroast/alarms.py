# -*- coding: utf-8 -*-
# Released under GPLv3
"""Alarms: at a temperature, or some time after the start or an event."""
from collections import namedtuple

from openroast import analysis, store

TEMP, START = 'TEMP', 'START'
WHEN = (TEMP, START) + tuple(e for e in analysis.EVENTS if e != 'DROP')
ALERT, COOL = 'ALERT', 'COOL'
ACTIONS = (ALERT, COOL)

# value is in deg F for TEMP, else in seconds
Alarm = namedtuple('Alarm', 'when value action text')


def parse_value(when, text):
    """Degrees, or m:ss or seconds. Raises ValueError."""
    if when == TEMP:
        value = int(text)
        if not 150 <= value <= 550:
            raise ValueError('150 to 550 degrees')
        return value
    minutes, colon, seconds = text.strip().rpartition(':')
    seconds = int(seconds)
    if colon and not 0 <= seconds < 60:
        raise ValueError('m:ss')
    value = int(minutes or 0) * 60 + seconds
    if not 0 <= value <= 3600:
        raise ValueError('0:00 to 60:00')
    return value


def format_value(when, value):
    return str(value) if when == TEMP else '%d:%02d' % divmod(value, 60)


def describe(alarm):
    if alarm.text:
        return alarm.text
    if alarm.when == TEMP:
        return '%d\u00b0F reached' % alarm.value
    return '%s after %s' % (format_value(alarm.when, alarm.value), alarm.when)


class Alarms(object):
    after_crack = None          # seconds, of the recipe: instead of the alarm
    longer = 0                  # seconds more, asked for in this roast

    def __init__(self):
        self.rules = []
        self.reset()

    def in_use(self):
        """The alarms, with the time after first crack that the recipe has."""
        rules = self.rules
        if self.after_crack is not None:
            rules = [a for a in rules
                     if (a.when, a.action) != ('1C START', COOL)] + [
                         Alarm('1C START', self.after_crack, COOL, '')]
        return [a._replace(value=a.value + self.longer)
                if (a.when, a.action) == ('1C START', COOL) else a
                for a in rules] if self.longer else rules

    def reset(self):
        """For a new roast."""
        self._fired = set()
        self.longer = 0
        self._last_temp = float('-inf')
        self._charged = False

    def heat_starts(self):
        """Temperatures count again, also when a roast goes on after COOL."""
        self._fired = {a for a in self._fired if a.when != TEMP}
        self._last_temp = float('-inf')

    def check(self, seconds, temp, events):
        """Return the alarms that are due now. Call it while roasting."""
        # Preheating may already have passed the temperatures.
        if ('CHARGE' in events) != self._charged:
            self._charged = not self._charged
            if self._charged:
                self._fired = {a for a in self._fired if a.when != TEMP}
        due = []
        for alarm in self.in_use():
            if alarm.when == TEMP:
                now = self._last_temp < alarm.value <= temp
            elif alarm.when == START:
                now = seconds >= alarm.value
            elif alarm.when in events:
                now = seconds - events[alarm.when] >= alarm.value
            else:
                self._fired.discard(alarm)      # the mark was removed
                now = False
            if now and alarm not in self._fired:
                self._fired.add(alarm)
                due.append(alarm)
        if temp == temp:
            self._last_temp = temp
        return due

    def cools_after_crack(self):
        """Seconds from 1C START to the first alarm that cools, or None."""
        return min((a.value for a in self.in_use()
                    if a.when == '1C START' and a.action == COOL), default=None)

    def load(self):
        self.rules = []
        for item in store.read_json(store.alarms_path(), list):
            try:
                alarm = Alarm(item['when'], int(item['value']), item['action'],
                              str(item['text']))
            except (KeyError, TypeError, ValueError):
                continue
            if alarm.when in WHEN and alarm.action in ACTIONS:
                self.rules.append(alarm)

    def save(self, rules):
        self.rules = list(rules)
        store.write_json(store.alarms_path(),
                         [alarm._asdict() for alarm in self.rules])
