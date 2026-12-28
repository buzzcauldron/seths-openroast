# -*- coding: utf-8 -*-
"""Qt binding shim.

Chooses PyQt6 (default) or PySide6 via the OPENROAST_QT environment
variable and exposes QtCore, QtGui and QtWidgets. For PyQt6 the old
unscoped enum names (e.g. Qt.AlignCenter) are restored so the rest of the
code base can keep using them.
"""
import enum
import os

BINDING = os.environ.get('OPENROAST_QT', 'pyqt6').lower()
# matplotlib reads QT_API to pick the matching backend binding.
os.environ['QT_API'] = BINDING

if BINDING == 'pyside6':
    from PySide6 import QtCore, QtGui, QtNetwork, QtWidgets
elif BINDING == 'pyqt6':
    from PyQt6 import QtCore, QtGui, QtNetwork, QtWidgets

    def _promote_enums(module):
        for cls in list(vars(module).values()):
            if not isinstance(cls, type):
                continue
            for _name in dir(cls):
                enum_cls = getattr(cls, _name, None)
                if isinstance(enum_cls, type) and issubclass(enum_cls, enum.Enum):
                    for _mname, member in enum_cls.__members__.items():
                        if not hasattr(cls, _mname):
                            try:
                                setattr(cls, _mname, member)
                            except (AttributeError, TypeError):
                                pass

    for _module in (QtCore, QtGui, QtWidgets):
        _promote_enums(_module)
else:
    raise ImportError('OPENROAST_QT must be pyqt6 or pyside6, not %r' % BINDING)

QAction = QtGui.QAction
Signal = QtCore.pyqtSignal if BINDING == 'pyqt6' else QtCore.Signal

# Qt6 moved QFileSystemModel from QtWidgets to QtGui.
if not hasattr(QtWidgets, 'QFileSystemModel'):
    QtWidgets.QFileSystemModel = QtGui.QFileSystemModel
