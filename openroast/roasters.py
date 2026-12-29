# -*- coding: utf-8 -*-
# Released under GPLv3
"""The supported roasters and which of them to use."""
import json
import os

from openroast.qt import QtCore

MODELS = (
    ('sr700', 'FreshRoast SR700 (USB)'),
    ('sr900', 'FreshRoast SR900 (Bluetooth, beta)'),
)
DEFAULT_MODEL = 'sr700'


def _settings():
    return QtCore.QSettings('Openroast', 'Openroast')


def selected_model():
    """OPENROAST_ROASTER if set, else the model chosen in the menu."""
    model = (os.environ.get('OPENROAST_ROASTER') or
             _settings().value('roaster') or DEFAULT_MODEL).lower()
    if model not in dict(MODELS):
        raise ValueError('Unknown roaster %r, use one of: %s' % (
            model, ', '.join(name for name, _ in MODELS)))
    return model


def save_model(model):
    settings = _settings()
    settings.setValue('roaster', model)
    settings.sync()


def sr700_cool_pulses():
    """Whether to cool between heat pulses, for SR700s that ignore heat off."""
    return _settings().value('sr700_cool_pulses') in (True, 'true')


def save_sr700_cool_pulses(on):
    settings = _settings()
    settings.setValue('sr700_cool_pulses', bool(on))
    settings.sync()


# P, I and D for the SR700, with the limits of what can be chosen.
SR700_GAINS = (0.06, 0.0075, 0.01)
SR700_GAIN_LIMITS = (0.5, 0.05, 1.0)


def sr700_gains():
    try:
        gains = tuple(float(_settings().value('sr700_%s' % name, default))
                      for name, default in zip('pid', SR700_GAINS))
    except (TypeError, ValueError):
        return SR700_GAINS
    if not all(0 <= g <= m for g, m in zip(gains, SR700_GAIN_LIMITS)):
        return SR700_GAINS
    return gains


def save_sr700_gains(gains):
    settings = _settings()
    for name, value in zip('pid', gains):
        settings.setValue('sr700_%s' % name, value)
    settings.sync()


def graph_view():
    return _settings().value('graph_view') or 'DETAIL'


def save_graph_view(name):
    settings = _settings()
    settings.setValue('graph_view', name)
    settings.sync()


def thermometer_settings():
    """(port or None, unit 'F' or 'C', place 'beans' or 'air')"""
    value = _settings().value
    return (value('thermometer_port') or None,
            'F' if value('thermometer_unit') == 'F' else 'C',
            'air' if value('thermometer_place') == 'air' else 'beans')


def save_thermometer_settings(port, unit, place):
    settings = _settings()
    settings.setValue('thermometer_port', port or '')
    settings.setValue('thermometer_unit', unit)
    settings.setValue('thermometer_place', place)
    settings.sync()


def learning():
    """Does the projection use earlier roasts?"""
    return _settings().value('learning') not in (False, 'false')


def save_learning(on):
    settings = _settings()
    settings.setValue('learning', bool(on))
    settings.sync()


def zones():
    """Are drying and browning shaded in the graph?"""
    return _settings().value('zones') in (True, 'true')


def save_zones(on):
    settings = _settings()
    settings.setValue('zones', bool(on))
    settings.sync()


def levels():
    """Are heat and fan drawn in the graph?"""
    return _settings().value('levels') in (True, 'true')


def save_levels(on):
    settings = _settings()
    settings.setValue('levels', bool(on))
    settings.sync()


def extension_tube():
    """Is there an extension tube on the SR700?"""
    return _settings().value('extensionTube') in (True, 'true')


def save_extension_tube(on):
    settings = _settings()
    settings.setValue('extensionTube', bool(on))
    settings.sync()


def phone_settings():
    """(on, secret or None)"""
    value = _settings().value
    return value('phone_on') in (True, 'true'), value('phone_secret') or None


def save_phone_settings(on, secret):
    settings = _settings()
    settings.setValue('phone_on', bool(on))
    settings.setValue('phone_secret', secret)
    settings.sync()


def key_jobs():
    """{code: job} of the keys of a roasting computer, see station.py."""
    try:
        return {int(code): str(job) for code, job in json.loads(
            _settings().value('key_jobs') or '{}').items()}
    except (ValueError, TypeError, AttributeError):
        return {}


def save_key_jobs(jobs):
    settings = _settings()
    settings.setValue('key_jobs', json.dumps(jobs))
    settings.sync()


def create_roaster(model, mock=False):
    if model == 'sr900':
        if mock:
            from openroast.sr900_sim import simulated_sr900
            return simulated_sr900()
        from openroast.sr900 import SR900
        return SR900()
    if mock:
        from openroast import freshroastsr700_mock as driver
    else:
        from openroast import sr700 as driver
    roaster = driver.freshroastsr700(thermostat=True)
    roaster.cool_pulses = sr700_cool_pulses()
    roaster.gains = sr700_gains()
    return roaster
