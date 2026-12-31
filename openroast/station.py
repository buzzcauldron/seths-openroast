# -*- coding: utf-8 -*-
# Released under GPLv3
"""A roasting computer without a screen, such as a Raspberry Pi.

The phone chooses the recipe, starts and marks. But the heat only begins when
the key at the roaster is pressed, within a minute after ROAST on the phone.
So somebody is there. In a roast the same key cools.

Any key does that, until the keys are taught: then each has its own job. With a
knob, the recipe and the ounces can be chosen without the phone: turn it, and
push it to go on. The page shows what is chosen.
"""
import json
import logging
import os
import threading
import time

from openroast import analysis, phone, roasters, store
from openroast.controllers.recipe import USUAL_BATCH, validate_recipe
from openroast.keys import Keys
from openroast.qt import QtCore, Signal
from openroast.thermometer import Finder

MARKS = tuple(e for e in analysis.EVENTS if e != 'DROP')
GO = 'START / COOL'
CRACK, MORE, CHARGE = 'FIRST CRACK', '+0:30', 'CHARGE'
HOTTER, COOLER = 'HOTTER', 'COOLER'
# In the order in which they are taught, with what the phone asks for.
JOBS = ((GO, 'Press the key that starts and cools'),
        (CRACK, 'Press the key for first crack'),
        (MORE, 'Press the key for 30 seconds more'),
        (HOTTER, 'Turn the knob to the right, one click'),
        (COOLER, 'Turn the knob to the left, one click'),
        (CHARGE, 'Push the knob, to mark that the beans go in'))


def wanted():
    return os.environ.get('OPENROAST_PI', '0') == '1'


def find_recipes():
    """{id: (group, name, seconds of heat, recipe)}. The id is the path in the
    folder of the recipes; the user's own come first."""
    top, found = os.path.join(store.folder(), 'Recipes'), []
    for folder, _, names in os.walk(top):
        for name in names:
            path = os.path.join(folder, name)
            if not name.endswith('.json'):
                continue
            try:
                with open(path, encoding='utf-8') as f:
                    recipe = json.load(f)
                validate_recipe(recipe)
                title = str(recipe.get('roastName') or name[:-5])
                heat = sum(s['sectionTime'] + 1 for s in recipe['steps']
                           if not s.get('cooling'))
            except (OSError, ValueError, KeyError, TypeError):
                continue
            key = os.path.relpath(path, top)
            group = key.split(os.sep)[0] if os.sep in key else ''
            found.append((group != 'My Recipes', group, title.lower(), key,
                          (group, title, heat, recipe)))
    return {entry[3]: entry[4] for entry in sorted(found, key=lambda e: e[:4])}


class Refused(Exception):
    """The text is meant for the phone."""


class Station(QtCore.QObject):
    MENU = 60               # seconds until the knob's choice is forgotten
    WAIT = 60               # seconds in which the key starts the heat
    BOUNCE = 1.0            # a key pressed twice by mistake does not cool
    ANSWER = 4              # seconds the phone waits for a command

    _asked = Signal(object)
    _key = Signal(int, bool)        # and whether it cooled
    DEGREES = 5             # of the target, for a click of the knob

    def __init__(self, tab, server, keys=None):
        super(Station, self).__init__()
        self.tab, self.server = tab, server
        self._until = None              # when ROAST on the phone is forgotten
        self._started = float('-inf')
        self._jobs = roasters.key_jobs()
        self._taught = None             # {code: job} while they are taught
        self._menu = None               # what the knob chooses, if it does
        self._menu_ends = self._place = 0
        self._choices = []
        self._asked.connect(self._answer)
        self._key.connect(self._after_key)
        self._chosen = None             # id of the recipe
        self.keys = keys or Keys(self.key_pressed)
        tab.station = self
        # A probe in the beans, if its board is plugged in.
        if tab.thermometer is not None:
            tab.thermometer.stop()
        self.probe = tab.thermometer = Finder()
        tab.thermometer_place = 'beans'
        self._second = QtCore.QTimer(self)
        self._second.setInterval(1000)
        self._second.timeout.connect(self.follow_probe)

    def start(self, port=phone.PORT, host=''):
        secret = roasters.phone_settings()[1] or phone.new_secret()
        roasters.save_phone_settings(True, secret)
        self.choose_again()
        self.server.start(secret, port, host, control=self)
        self.keys.start()
        self.probe.find()
        self._second.start()

    def stop(self):
        self._second.stop()
        self.probe.stop()
        self.keys.stop()
        self.server.stop()

    def follow_probe(self):
        self.probe.follow(self.tab.check_roaster_status())

    # -- the key, in its own thread -------------------------------------------

    def key_pressed(self, code):
        if self._taught is not None:
            self._key.emit(code, False)
            return
        if self._jobs and self._jobs.get(code) != GO:
            self._key.emit(code, False)
            return
        if time.monotonic() - self._started < self.BOUNCE:
            return
        cools = self.tab.roaster.get_roaster_state() == 'roasting'
        if cools:
            # Not by way of the window: this works even if that hangs.
            self.tab.recipes.cool_beans()
        self._key.emit(code, cools)

    def _after_key(self, code, cooled):
        job = self._jobs.get(code) if self._jobs else GO
        if cooled:
            self.tab.update_controllers()
        elif self._taught is not None:
            self._teach_key(code)
        elif job != GO:
            try:
                self._do_job(job)
            except Refused as why:
                self.tab.say(str(why))
        elif self.waiting():
            self._until = None
            try:
                self._check()
            except Refused as why:
                self.tab.say(str(why))
                return
            self._started = time.monotonic()
            self.tab.start_roast()

    def _do_job(self, job):
        tab = self.tab
        mark = {CRACK: '1C START', CHARGE: 'CHARGE'}.get(job)
        if not tab.check_roaster_status():
            if job in (HOTTER, COOLER):
                self._turn(1 if job == HOTTER else -1)
            elif job == CHARGE:
                self._push()
            return
        if tab.roaster.get_roaster_state() != 'roasting':
            return
        if mark:                # only the phone removes it again
            if mark not in tab.graphWidget.events:
                tab.mark_event(mark)
        elif job == MORE:
            tab.more_heat()
        elif job in (HOTTER, COOLER) and not tab.manual():
            step = self.DEGREES if job == HOTTER else -self.DEGREES
            tab.roaster.target_temp = min(550, max(
                150, tab.roaster.target_temp + step))
            tab.update_controllers()

    # -- choosing with the knob -----------------------------------------------

    def menu(self):
        """'recipe', 'ounces' or None: what the knob chooses now."""
        if (time.monotonic() > self._menu_ends or
                self.tab.check_roaster_status()):
            self._menu = None
        return self._menu

    def _open(self, menu):
        self._menu, self._menu_ends = menu, time.monotonic() + self.MENU
        self._until = None              # not while something is being changed

    def _turn(self, step):
        menu = self.menu()
        if menu is None:                # the first click only shows it
            self._choose_recipe()
        elif menu == 'recipe':
            self._place = (self._place + step) % len(self._choices)
            self._open('recipe')
        else:
            green = self.tab.green
            self._ounces(min(green.maximum(), max(
                2.0, (self.tab.ounces() or USUAL_BATCH) + step * 0.5)))
            self._open('ounces')

    def _choose_recipe(self):
        self._choices = [(key, found[1])
                         for key, found in find_recipes().items()]
        if not self._choices:
            raise Refused('There are no recipes.')
        loaded = self.tab.recipes.get_current_recipe()
        names = [name for _, name in self._choices]
        name = loaded.get('roastName') if loaded else None
        self._place = names.index(name) if name in names else 0
        self._open('recipe')

    def _push(self):
        menu = self.menu()
        if menu is None:
            self._choose_recipe()
        elif menu == 'recipe':
            self._load(self._choices[self._place][0])
            self._open('ounces')
        else:
            self._menu = None
            self._roast(None)

    def menu_text(self):
        menu = self.menu()
        if menu == 'recipe':
            return '%s (%d of %d). Push to choose.' % (
                self._choices[self._place][1], self._place + 1,
                len(self._choices))
        if menu == 'ounces':
            ounces = self.tab.ounces()
            return '%s. Push to get ready.' % (
                'Ounces not set' if ounces is None else '%g oz' % ounces)
        return None

    # -- teaching the keys ----------------------------------------------------

    def _teach(self, on):
        self._only_idle()
        self._until = self._menu = None
        if on is True:
            if not self.keys.present:
                raise Refused('Plug in the keys first.')
            self._taught, self._asked_for = {}, 0
        else:
            self._taught = None

    def _teach_key(self, code):
        if self.tab.check_roaster_status():
            self._taught = None
        elif code not in self._taught:
            self._taught[code] = JOBS[self._asked_for][0]
            self._next_job()

    def _skip(self, _value):
        # Without the first there would be no key to cool with.
        if not self._taught:
            raise Refused('That key is needed.')
        self._next_job()

    def _next_job(self):
        self._asked_for += 1
        if self._asked_for == len(JOBS):
            self._jobs, self._taught = self._taught, None
            roasters.save_key_jobs(self._jobs)

    # -- the phone ------------------------------------------------------------

    def recipes(self):
        """For the phone, called from its thread."""
        roasted = {}            # recipe: day of its latest roast
        for path in reversed(store.roasts()):
            if os.path.exists(store.notes_path(path)):
                name = store.read_notes(path).get('recipe')
                if isinstance(name, str):
                    roasted[name] = os.path.basename(path)[:19]
        found = []
        for key, (group, name, heat, recipe) in find_recipes().items():
            # A title is the bean, a comma and what is special.
            bean, _, kind = name.partition(',')
            level = recipe.get('roastDescription')
            level = level.get('roastType') if isinstance(level, dict) else None
            found.append(dict(
                id=key, group=group, name=name, heat=heat, bean=bean.strip(),
                kind=kind.strip(), level=str(level or ''),
                roasted=roasted.get(name, '')))
        return found

    def ask(self, what, value):
        """A command of the phone, called from its thread. Returns why it was
        refused, or ''."""
        question = dict(what=what, value=value, why='', done=threading.Event(),
                        until=time.monotonic() + self.ANSWER)
        self._asked.emit(question)
        if not question['done'].wait(self.ANSWER):
            return 'The roasting computer did not answer.'
        return question['why']

    def _answer(self, question):
        # Too late, the phone was already told that it failed.
        if time.monotonic() < question['until']:
            try:
                self.do(question['what'], question['value'])
            except Refused as why:
                question['why'] = str(why)
            except Exception:
                logging.exception('%s failed', question['what'])
                question['why'] = 'That did not work.'
        question['done'].set()

    def do(self, what, value=None):
        actions = dict(load=self._load, ounces=self._ounces,
                       grams=self._grams, weighed=self._weighed, tube=self._tube,
                       roast=self._roast, cancel=self._cancel, mark=self._mark,
                       more=self._more, extend=self._extend, teach=self._teach, skip=self._skip)
        if not isinstance(what, str) or what not in actions:
            raise Refused('Unknown command.')
        actions[what](value)
        if what in ('load', 'ounces', 'grams'):
            self._keep()

    SAME_BEANS = 12 * 3600      # seconds that a weight is remembered

    def _only_idle(self):
        if self.tab.check_roaster_status():
            raise Refused('Not during a roast.')

    def _load(self, key):
        self._only_idle()
        found = find_recipes().get(key) if isinstance(key, str) else None
        if found is None:
            raise Refused('That recipe is not there any more.')
        self._until = self._menu = None
        if self.tab.recipes.check_recipe_loaded():
            self.tab.clear_roast()
        elif self.tab.graphWidget.graphXValueList:
            self.tab.clear_roast_tab_gui()
        self.tab.recipes.load_recipe_json(found[3])
        self.tab.load_recipe_into_roast_tab()
        self._chosen = key

    def _keep(self):
        """Recipe and weight stay for the next roasts, also when Openroast
        starts again."""
        if self._chosen is None:    # a roast came back, with its recipe
            self._chosen = store.read_json(
                store.chosen_path(), dict).get('recipe')
        try:
            store.write_json(store.chosen_path(), dict(
                recipe=self._chosen, ounces=self.tab.ounces(),
                grams=self.tab.grams, at=time.time()))
        except OSError:
            logging.exception('the choice could not be kept')

    def choose_again(self):
        """What was chosen last. Not if a roast came back."""
        if (self.tab.check_roaster_status() or
                self.tab.recipes.check_recipe_loaded() or
                self.tab.graphWidget.graphXValueList):
            return
        kept = store.read_json(store.chosen_path(), dict)
        try:
            if kept.get('recipe') is not None:
                self._load(kept['recipe'])
            if time.time() - float(kept.get('at', 0)) < self.SAME_BEANS:
                if kept.get('grams'):
                    self._grams(kept['grams'])
                elif kept.get('ounces'):
                    self._ounces(kept['ounces'])
        except Exception:       # chosen by hand then
            logging.exception('the last choice did not come back')

    def _ounces(self, value):
        """Also in a roast: then the fan follows from the next step on."""
        green = self.tab.green
        if value is None:
            value = green.minimum()
        elif (type(value) not in (int, float) or
                not green.minimum() < value <= green.maximum()):
            raise Refused('From 2 to 9 oz.')
        self._until = None
        green.setValue(value)

    def _grams(self, value):
        if type(value) not in (int, float) or not 50 <= value <= 255:
            raise Refused('From 50 to 255 g.')
        self._until = None
        self.tab.set_grams(value)

    def _tube(self, on):
        self._only_idle()
        self._until = None
        roasters.save_extension_tube(on is True)

    def _check(self):
        """Raises Refused unless the heat could begin now."""
        tab = self.tab
        self._only_idle()
        if self._taught is not None:
            raise Refused('Finish teaching the keys first.')
        if not tab.roaster.connected:
            raise Refused('The roaster is not connected.')
        if not self.keys.present:
            raise Refused('Plug in the key first: it starts and cools.')
        if not tab.recipes.check_recipe_loaded():
            raise Refused('Choose a recipe first.')
        if tab.too_much():
            raise Refused('%g oz is too much, the most is %g oz %s tube.' % (
                tab.ounces(), tab.most_green(),
                'with the' if roasters.extension_tube() else 'without a'))

    def _roast(self, _value):
        self._check()
        if (self.tab.graphWidget.graphXValueList or
                self.tab.recipes.get_current_step_number()):
            self.tab.reset_current_roast()
        self.tab.alarmButton.hide()
        self._menu = None
        self.follow_probe()
        self._until = time.monotonic() + self.WAIT

    def _cancel(self, _value):
        self._until = None

    def _mark(self, name):
        if name not in MARKS or not self.tab.check_roaster_status():
            raise Refused('There is no roast to mark.')
        self.tab.mark_event(name)

    def _weighed(self, value):
        """What the last roast weighed: {'green' or 'roasted': grams}."""
        self._only_idle()
        path = self._last()
        if path is None:
            raise Refused('There is no roast from today.')
        if not isinstance(value, dict) or not value or any(
                name not in ('green', 'roasted') or
                type(grams) not in (int, float) or not 10 <= grams <= 400
                for name, grams in value.items()):
            raise Refused('From 10 to 400 g.')
        notes = store.read_notes(path)
        notes.update((name, '%g' % round(grams, 1))
                     for name, grams in value.items())
        green = store.number(notes.get('green'))
        roasted = store.number(notes.get('roasted'))
        if green and roasted and roasted >= green:
            raise Refused('Roasted beans weigh less than %g g green.' % green)
        store.write_notes(path, notes)
        graph = self.tab.graphWidget
        if graph.autosavePath == path:          # it is still on the screen
            graph.notes.update(green=notes.get('green', ''),
                               roasted=notes.get('roasted', ''))

    def _last(self):
        """The file of the latest roast, if it was in the last 12 hours."""
        for path in store.roasts(1):
            if time.time() - os.path.getmtime(path) < 12 * 3600:
                return path

    def last(self):
        """For the page, of the latest roast."""
        path = self._last()
        if path is None or self.tab.roaster.get_roaster_state() != 'idle':
            return None
        notes = store.read_notes(path)
        lost = store.loss(notes)
        return dict(name=str(notes.get('recipe') or 'LAST ROAST'),
                    green=store.number(notes.get('green')),
                    roasted=store.number(notes.get('roasted')),
                    lost=None if lost is None else round(lost, 1))

    def _more(self, _value):
        # Only longer. The heat never comes back from the phone.
        if self.tab.roaster.get_roaster_state() != 'roasting':
            raise Refused('Only while it is roasting.')
        self.tab.more_heat()

    def _extend(self, _value):
        if not self.tab.extend():
            raise Refused('It is not behind any more.')

    def waiting(self):
        """Seconds left in which the key starts the heat, or 0."""
        left = 0 if self._until is None else self._until - time.monotonic()
        if left <= 0 or not self.tab.roaster.connected or (
                not self.keys.present):
            self._until = None
            return 0
        return left

    def state(self):
        """For the page."""
        recipe = self.tab.recipes.get_current_recipe()
        return dict(last=self.last(), waiting=round(self.waiting()), key=self.keys.present,
                    recipe=recipe.get('roastName') if recipe else None,
                    ounces=self.tab.ounces(),
                    grams=self.tab.grams or self.tab.ounces() and round(
                        self.tab.ounces() * self.tab.OUNCE), tube=roasters.extension_tube(),
                    probe='used' if self.probe.active and
                    self.probe.temp is not None else
                    'silent' if self.probe.active or self.probe.found else
                    None, marks=MARKS, menu=self.menu_text(), teach=None if self._taught is None else
                    JOBS[self._asked_for][1])
