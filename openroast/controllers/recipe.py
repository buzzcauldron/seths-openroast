# -*- coding: utf-8 -*-
# Roastero, released under GPLv3

import json
import logging
import openroast
from multiprocessing import sharedctypes, Array, RLock
import ctypes


# How long the COOL button cools, as in the first versions of Openroast.
COOL_SECONDS = 180
LONGEST_STEP = 900
MANUAL_LEAST = 180      # seconds that heat by hand begins with, at least
USUAL_BATCH = 4.0       # ounces that a recipe is for, unless it says so
# More beans follow the same air later. Measured on an SR700 with extension tube
# in two roasts of one bean: first crack, always at the same bean temperature,
# was 7:40 after the beans went in with 113 g and 8:36 with 149 g. With 90 g, a
# weaker fan and a shorter climb it was 7:46: fewer beans are not faster.
TIME_PER_OUNCE = 0.1
MOST_TIME = 0.3


def batch_of(recipe):
    """The ounces that a recipe is for."""
    ounces = recipe.get('batchOz')
    return ounces if type(ounces) in (int, float) and 1 <= ounces <= 16 else (
        USUAL_BATCH)


def time_for(ounces, made_for=USUAL_BATCH, recipe=None):
    """How much longer this weight takes than the usual one, 1 for as long."""
    if ounces is None:
        return 1
    more = (recipe or {}).get('timePerOunce')       # learned from its roasts
    if type(more) is not float or not 0 <= more <= 0.2:
        more = TIME_PER_OUNCE
    return 1 + min(MOST_TIME, max(0, more * (ounces - made_for)))


def fit_batch(recipe, ounces, done=0, times=True):
    """The recipe for this weight of green coffee: for each ounce more the fan
    is a step higher and the climb 10 % longer. Temperatures stay. For less
    than it was made for it stays as it is.

    ounces: None for the recipe as it was
    done: so many steps have begun, their time stays
    times: False to keep all times as they are now, for good"""
    recipe = json.loads(json.dumps(recipe))
    made_for = batch_of(recipe)
    more = 0 if ounces is None else max(0, int(round(ounces - made_for)))
    longer = time_for(ounces, made_for, recipe)
    recipe.pop('ounces', None)
    if ounces is not None:
        recipe['ounces'] = ounces
    for i, step in enumerate(recipe['steps']):
        if not times:
            step.pop('recipeTime', None)
        elif i >= done and not step.get('cooling'):
            time = step.pop('recipeTime', step['sectionTime'])
            step['sectionTime'] = time
            if longer != 1:
                step.update(recipeTime=time, sectionTime=round(time * longer))
        fan = step.pop('recipeFan', step['fanSpeed'])
        step['fanSpeed'] = fan
        if ounces is not None and not step.get('cooling'):
            step.update(recipeFan=fan, fanSpeed=min(9, max(1, fan + more)))
    return recipe


class RecipeError(ValueError):
    """A recipe that cannot be roasted; the text is meant for the user."""


def validate_recipe(recipe):
    """Raise RecipeError unless every step can be sent to the roaster.

    A bad value would otherwise only show up when its step begins, in the
    middle of a roast.
    """
    def number(step, key, low, high):
        value = step.get(key)
        if type(value) is not int or not low <= value <= high:
            raise RecipeError('Step %d: %s has to be a whole number from %d '
                              'to %d, not %r.' % (i, key, low, high, value))

    steps = recipe.get('steps') if isinstance(recipe, dict) else None
    if not isinstance(steps, list) or not steps:
        raise RecipeError('The recipe has no steps.')
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise RecipeError('Step %d is not readable.' % i)
        number(step, 'sectionTime', 0, 3599)
        number(step, 'fanSpeed', 1, 9)
        # Without a temperature 150 is used, as for cooling steps.
        if step.get('targetTemp'):
            number(step, 'targetTemp', 150, 550)


class Recipe(object):
    def __init__(self, roaster, app, max_recipe_size_bytes=64*1024):
        # this object is accessed by multiple processes, in part because
        # freshroastsr700 calls Recipe.move_to_next_section() from a
        # child process.  Therefore, all data handling must be process-safe.

        # recipe step currently being applied
        self.currentRecipeStep = sharedctypes.Value('i', 0)
        # Stores recipe
        # Here, we need to use shared memory to store the recipe.
        # Tried multiprocessing.Manager, wasn't very successful with that,
        # resorting to allocating a fixed-size, large buffer to store a JSON
        # string.  This Array needs to live for the lifetime of the object.
        self.recipe_str = Array(ctypes.c_char, max_recipe_size_bytes)

        # Held while the step changes: the section timer and the buttons act
        # from different threads.
        self._step_lock = RLock()

        # Tells if a recipe has been loaded
        self.recipeLoaded = sharedctypes.Value('i', 0)  # boolean
        # The heat is set by hand: the recipe waits
        self.manual = sharedctypes.Value('i', 0)

        # we are not storing this object in a process-safe manner,
        # but its members are process-safe (make sure you only use
        # its process-safe members from here!)
        self.roaster=roaster
        self.app = app

    def _recipe(self):
        # retrieve the recipe as a JSON string in shared memory.
        # needed to allow freshroastsr700 to access Recipe from
        # its child process
        if self.recipeLoaded.value:
            return json.loads(self.recipe_str.value.decode('utf_8'))
        else:
            return {}

    def load_recipe_json(self, recipeJson):
        # recipeJson is actually a dict...
        validate_recipe(recipeJson)
        encoded = json.dumps(recipeJson).encode('utf_8')
        if len(encoded) >= len(self.recipe_str):
            raise RecipeError('The recipe is too long.')
        self.recipe_str.value = encoded
        self.recipeLoaded.value = 1

    def load_recipe_file(self, recipeFile):
        # Load recipe file
        recipeFileHandler = open(recipeFile)
        recipe_dict = json.load(recipeFileHandler)
        recipeFileHandler.close()
        self.load_recipe_json(recipe_dict)

    def clear_recipe(self):
        self.recipeLoaded.value = 0
        self.recipe_str.value = ''.encode('utf_8')
        self.currentRecipeStep.value = 0

    def check_recipe_loaded(self):
        return self.recipeLoaded.value != 0

    def get_num_recipe_sections(self):
        if not self.check_recipe_loaded():
            return 0
        return len(self._recipe()["steps"])

    def get_current_step_number(self):
        return self.currentRecipeStep.value

    def get_current_fan_speed(self):
        crnt_step = self.currentRecipeStep.value
        return self._recipe()["steps"][crnt_step]["fanSpeed"]

    def get_current_target_temp(self):
        crnt_step = self.currentRecipeStep.value
        if(self._recipe()["steps"][crnt_step].get("targetTemp")):
            return self._recipe()["steps"][crnt_step]["targetTemp"]
        else:
            return 150

    def get_current_section_time(self):
        crnt_step = self.currentRecipeStep.value
        return self._recipe()["steps"][crnt_step]["sectionTime"]

    def restart_current_recipe(self):
        self.currentRecipeStep.value = 0
        self.load_current_section()

    def more_recipe_sections(self):
        if not self.check_recipe_loaded():
            return False
        if(len(self._recipe()["steps"]) - self.currentRecipeStep.value == 0):
            return False
        else:
            return True

    def get_current_cooling_status(self):
        crnt_step = self.currentRecipeStep.value
        if(self._recipe()["steps"][crnt_step].get("cooling")):
            return self._recipe()["steps"][crnt_step]["cooling"]
        else:
            return False

    def get_section_time(self, index):
        return self._recipe()["steps"][index]["sectionTime"]

    def get_section_temp(self, index):
        if(self._recipe()["steps"][index].get("targetTemp")):
            return self._recipe()["steps"][index]["targetTemp"]
        else:
            return 150

    def reset_roaster_settings(self):
        self.roaster.target_temp = 150
        self.roaster.fan_speed = 1
        self.roaster.time_remaining = 0

    def set_roaster_settings(self, targetTemp, fanSpeed, sectionTime, cooling):
        if cooling:
            self.roaster.cool()

        # Prevent the roaster from starting when section time = 0 (ex clear)
        if(not cooling and sectionTime > 0 and
           self.currentRecipeStep.value > 0):
            self.roaster.roast()

        self.roaster.target_temp = targetTemp
        self.roaster.fan_speed = fanSpeed
        self.roaster.time_remaining = sectionTime

    def load_current_section(self):
        self.set_roaster_settings(self.get_current_target_temp(),
                                self.get_current_fan_speed(),
                                self.get_current_section_time(),
                                self.get_current_cooling_status())

    def move_to_next_section(self):
        # this gets called from freshroastsr700's timer process, which
        # is spawned using multiprocessing.  Therefore, all things
        # accessed in this function must be process-safe!
        with self._step_lock:
            try:
                self._move_to_next_section()
            except Exception:
                # Without this the thread calling us would die, and the roaster
                # would go on heating with nothing left to end the roast.
                logging.exception(
                    'The next recipe step failed, cooling instead')
                self.recipeLoaded.value = 0
                self.roaster.cool()
                self.roaster.time_remaining = COOL_SECONDS

    def start_manual(self, level, seconds):
        """Heat by hand. When the time is up it cools."""
        with self._step_lock:
            self.manual.value = 1
            self.roaster.manual_level = level
            self.roaster.time_remaining = min(
                LONGEST_STEP, max(MANUAL_LEAST, seconds))

    def end_manual(self, temp=None):
        """Back to the thermostat. In a roast the recipe goes on with the first
        step that is as hot as temp."""
        with self._step_lock:
            if not self.manual.value:
                return
            self.manual.value = 0
            self.roaster.manual_level = None
            if not self.check_recipe_loaded():
                return
            if self.roaster.get_roaster_state() == 'roasting':
                steps = self._recipe()['steps']
                heat = [i for i, s in enumerate(steps) if not s.get('cooling')
                        and i >= self.currentRecipeStep.value]
                if heat:
                    self.currentRecipeStep.value = next(
                        (i for i in heat if temp is not None and
                         (steps[i].get('targetTemp') or 150) >= temp), heat[-1])
                    self.load_current_section()
            elif (self.roaster.get_roaster_state() == 'idle' and
                    self.currentRecipeStep.value == 0):
                # Not a later step, that would start the heat again after STOP.
                self.load_current_section()

    def more_time(self, seconds):
        """Make the present step longer, while roasting."""
        with self._step_lock:
            if self.roaster.get_roaster_state() == 'roasting':
                self.roaster.time_remaining = min(
                    LONGEST_STEP, self.roaster.time_remaining + seconds)

    def heat_at_least(self, seconds):
        """Do not let the end of the recipe cool before that."""
        with self._step_lock:
            if self.roaster.get_roaster_state() != 'roasting':
                return
            if self.check_recipe_loaded() and not self.manual.value:
                steps = self._recipe()['steps']
                after = steps[self.currentRecipeStep.value + 1:]
                if any(not s.get('cooling') for s in after):
                    return
            if self.roaster.time_remaining < seconds:
                self.roaster.time_remaining = seconds

    def heat_again(self, step, target, fan, seconds):
        """Go back from the cooling to the end of the heat."""
        with self._step_lock:
            if self.check_recipe_loaded():
                self.currentRecipeStep.value = step
            self.roaster.target_temp = target
            self.roaster.fan_speed = fan
            self.roaster.time_remaining = seconds
            self.roaster.roast()

    def learn(self, time_per_ounce):
        """What the roasts of this recipe showed, or None. Before set_batch."""
        with self._step_lock:
            if self.check_recipe_loaded():
                recipe = self._recipe()
                recipe.pop('timePerOunce', None)
                if time_per_ounce is not None:
                    recipe['timePerOunce'] = time_per_ounce
                self.load_recipe_json(recipe)

    def longer_heat(self, seconds):
        """The last step of the heat takes longer, in this roast. Returns if it
        does."""
        with self._step_lock:
            if (not self.check_recipe_loaded() or self.manual.value or
                    self.roaster.get_roaster_state() != 'roasting'):
                return False
            recipe, now = self._recipe(), self.currentRecipeStep.value
            hot = [i for i, step in enumerate(recipe['steps'])
                   if not step.get('cooling') and i >= now]
            if not hot:
                return False
            if hot[-1] == now:
                self.more_time(seconds)
                return True
            step = recipe['steps'][hot[-1]]
            step.setdefault('recipeTime', step['sectionTime'])  # next time
            step['sectionTime'] = min(LONGEST_STEP,
                                      step['sectionTime'] + seconds)
            self.load_recipe_json(recipe)
            return True

    def set_batch(self, ounces):
        """Fit fan and time to the batch. In a roast, from the next step on."""
        with self._step_lock:
            if self.check_recipe_loaded():
                roasting = self.roaster.get_roaster_state() != 'idle'
                self.load_recipe_json(fit_batch(
                    self._recipe(), ounces,
                    self.currentRecipeStep.value + 1 if roasting else 0))

    def replace_rest(self, steps):
        """Go on with these steps at once, in the middle of a roast. Returns if
        it did. What was roasted so far stays as it was."""
        with self._step_lock:
            if (not self.check_recipe_loaded() or
                    self.roaster.get_roaster_state() != 'roasting'):
                return False
            recipe, now = self._recipe(), self.currentRecipeStep.value
            present = recipe['steps'][now]
            present['sectionTime'] = max(
                0, present['sectionTime'] - self.roaster.time_remaining)
            recipe['steps'] = recipe['steps'][:now + 1] + list(steps)
            self.load_recipe_json(fit_batch(
                recipe, recipe.get('ounces'), times=False))
            self.currentRecipeStep.value = now + 1
            self.load_current_section()
            return True

    def cool_beans(self):
        """End the roast early and cool.

        Going to the last step makes the roaster idle when the time is up.
        Otherwise the recipe would carry on and heat the beans again.
        """
        with self._step_lock:
            if self.check_recipe_loaded():
                self.currentRecipeStep.value = self.get_num_recipe_sections() - 1
            self.manual.value = 0
            self.roaster.manual_level = None
            self.roaster.time_remaining = COOL_SECONDS
            self.roaster.cool()
            self.roaster.target_temp = 150
            self.roaster.fan_speed = 9

    def _move_to_next_section(self):
        if self.manual.value and self.roaster.get_roaster_state() == 'roasting':
            # Also called for a time that was up just before it was changed.
            if self.roaster.time_remaining < 2:
                self.cool_beans()
                self.app.roasttab_flag_update_controllers()
            return
        if self.check_recipe_loaded():
            if(
                (self.currentRecipeStep.value + 1) >=
                    self.get_num_recipe_sections()):
                self.roaster.idle()
            else:
                self.currentRecipeStep.value += 1
                self.load_current_section()
                # call back into RoastTab window
                self.app.roasttab_flag_update_controllers()
        elif self.roaster.get_roaster_state() == 'roasting':
            # The time is up: do not leave the beans in the heat.
            self.roaster.time_remaining = COOL_SECONDS
            self.roaster.cool()
            self.roaster.target_temp = 150
            self.roaster.fan_speed = 9
            self.app.roasttab_flag_update_controllers()
        else:
            self.roaster.idle()

    def get_current_recipe(self):
        return self._recipe()
