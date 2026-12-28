# -*- coding: utf-8 -*-
# Released under GPLv3
"""The supported roasters and which of them to use."""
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
    return roaster
