# -*- coding: utf-8 -*-
# Released under GPLv3
"""Windows for alarms, notes, beans, the roast log and the heat control."""
import io
import logging
import os

import segno

from openroast import alarms, phone, roasters, store, suggest, tuning
from openroast.qt import QtCore, QtGui, QtWidgets
from openroast.qt import Signal
from openroast.views.customqtwidgets import ComboBoxNoWheel, clock


def combo(items, current=None):
    box = ComboBoxNoWheel()
    box.addItems(items)
    if current is not None:
        box.setCurrentText(current)
    return box


def cell(text, editable=False):
    item = QtWidgets.QTableWidgetItem(text)
    if not editable:
        item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
    return item


class Dialog(QtWidgets.QDialog):
    """Contents above a row of buttons."""
    def __init__(self, parent, title, size):
        super(Dialog, self).__init__(parent)
        self.setWindowTitle(title)
        self.resize(*size)
        self.body = QtWidgets.QVBoxLayout(self)
        self.buttons = QtWidgets.QHBoxLayout()
        self.buttons.addStretch(1)

    def add_button(self, text, action):
        button = QtWidgets.QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: action())
        self.buttons.addWidget(button)
        return button

    def add_table(self, headers, stretch):
        table = QtWidgets.QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(36)
        table.setShowGrid(False)
        table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        table.horizontalHeader().setSectionResizeMode(
            stretch, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.body.addWidget(table, 1)
        return table

    def text(self, text):
        label = QtWidgets.QLabel(text)
        # Never as HTML: names can come from a page that was pasted.
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        self.body.addWidget(label)
        return label

    def complain(self, text):
        QtWidgets.QMessageBox.warning(self, self.windowTitle(), text)

    def save(self, function, *args):
        """Save and close, or say why not."""
        try:
            function(*args)
        except OSError as error:
            logging.exception('saving failed')
            self.complain('This could not be saved.\n\n%s' % error)
        else:
            self.accept()


class AlarmsDialog(Dialog):
    def __init__(self, parent, book):
        super(AlarmsDialog, self).__init__(parent, 'Alarms', (700, 380))
        self.book = book
        self.text('TEMP takes degrees, the others a time (m:ss) after that '
                  'moment. ALERT beeps and shows the text, COOL also presses '
                  'COOL.')
        self.table = self.add_table(('When', 'Value', 'Do', 'Text', ''), 3)
        for column, width in ((0, 130), (1, 80), (2, 110), (4, 44)):
            self.table.setColumnWidth(column, width)
        self.body.addLayout(self.buttons)
        self.add_button('ADD', self.add)
        self.add_button('TEST SOUND', beep)
        self.add_button('CANCEL', self.reject)
        self.add_button('SAVE', self.store)
        for alarm in book.rules:
            self.add(alarm)

    def add(self, alarm=alarms.Alarm(alarms.TEMP, 400, alarms.ALERT, '')):
        row = self.table.rowCount()
        self.table.insertRow(row)
        value = QtWidgets.QLineEdit(alarms.format_value(alarm.when, alarm.value))
        remove = QtWidgets.QPushButton('X')
        remove.setObjectName('eventButton')
        remove.setAutoDefault(False)
        remove.clicked.connect(lambda: self.remove(remove))
        for column, widget in enumerate((
                combo(alarms.WHEN, alarm.when), value,
                combo(alarms.ACTIONS, alarm.action),
                QtWidgets.QLineEdit(alarm.text), remove)):
            self.table.setCellWidget(row, column, widget)

    def remove(self, button):
        for row in range(self.table.rowCount()):
            if self.table.cellWidget(row, 4) is button:
                self.table.removeRow(row)
                return

    def store(self):
        rules = []
        for row in range(self.table.rowCount()):
            when, value, action, text = (
                self.table.cellWidget(row, column) for column in range(4))
            try:
                number = alarms.parse_value(when.currentText(), value.text())
            except ValueError:
                self.complain('Row %d: "%s" is not usable. Enter %s.' % (
                    row + 1, value.text(), '150 to 550 degrees'
                    if when.currentText() == alarms.TEMP else
                    'a time up to 60:00, such as 1:30'))
                return
            rules.append(alarms.Alarm(when.currentText(), number,
                                      action.currentText(),
                                      text.text().strip()))
        self.save(self.book.save, rules)


class NotesDialog(Dialog):
    def __init__(self, parent, notes, title='Roast Notes'):
        super(NotesDialog, self).__init__(parent, title, (460, 420))
        self.notes = dict(notes)
        form = QtWidgets.QFormLayout()
        self.body.addLayout(form)
        self.bean = combo([''] + [b['name'] for b in store.beans()])
        self.bean.setEditable(True)
        self.bean.setCurrentText(str(notes.get('bean', '')))
        self.green = QtWidgets.QLineEdit(str(notes.get('green', '')))
        self.roasted = QtWidgets.QLineEdit(str(notes.get('roasted', '')))
        self.loss = QtWidgets.QLabel()
        self.rating = combo([''] + list('12345'), str(notes.get('rating', '')))
        self.remarks = QtWidgets.QTextEdit()
        self.remarks.setPlainText(str(notes.get('text', '')))
        for label, widget in (
                ('Bean', self.bean), ('Green, g', self.green),
                ('Roasted, g', self.roasted), ('Loss', self.loss),
                ('Rating', self.rating), ('Notes', self.remarks)):
            form.addRow(QtWidgets.QLabel(label), widget)
        for edit in (self.green, self.roasted):
            edit.textChanged.connect(lambda _: self.show_loss())
        self.show_loss()
        self.body.addLayout(self.buttons)
        self.add_button('CANCEL', self.reject)
        self.add_button('SAVE', self.store)

    def values(self):
        notes = dict(self.notes, bean=self.bean.currentText().strip(),
                     green=self.green.text().strip(),
                     roasted=self.roasted.text().strip(),
                     rating=self.rating.currentText(),
                     text=self.remarks.toPlainText().strip())
        return {key: value for key, value in notes.items() if value != ''}

    def show_loss(self):
        loss = store.loss(self.values())
        self.loss.setText('--' if loss is None else '%.1f%%' % loss)

    def store(self):
        notes = self.values()
        for key in ('green', 'roasted'):
            if key in notes and store.number(notes[key]) is None:
                self.complain('"%s" is not a weight in grams.' % notes[key])
                return
        self.notes = notes
        self.accept()


def accuracy(score):
    """The score of a projection, see projection.Score."""
    try:
        return '%.0f%% \u00b1%.0f\u00b0' % (score['close'], score['error'])
    except (KeyError, TypeError):
        return ''


class BeansDialog(Dialog):
    def __init__(self, parent):
        super(BeansDialog, self).__init__(parent, 'Beans', (680, 420))
        self.used = store.beans_used()
        self.scores = store.bean_scores()
        self.text('Used is added up from the green weights in your roast '
                  'notes. Projection is how often the temperature was within '
                  '10\u00b0F of what was projected two minutes before, and '
                  'how far off it was on average.')
        self.table = self.add_table(
            ('Bean', 'Bought, g', 'Used, g', 'Left, g', 'Projection'), 0)
        for bean in store.beans():
            self.add(bean['name'], bean.get('bought', ''))
        self.table.cellChanged.connect(self.changed)
        self.body.addLayout(self.buttons)
        self.add_button('ADD', self.add_empty)
        self.add_button('REMOVE', self.remove)
        self.add_button('CANCEL', self.reject)
        self.add_button('SAVE', self.store)

    def add(self, name='', bought=''):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, cell(str(name), True))
        self.table.setItem(row, 1, cell(str(bought), True))
        self.changed(row, 1)

    def add_empty(self):
        self.add()
        row = self.table.rowCount() - 1
        self.table.setCurrentCell(row, 0)
        self.table.editItem(self.table.item(row, 0))

    def remove(self):
        if self.table.currentRow() >= 0:
            self.table.removeRow(self.table.currentRow())

    def changed(self, row, column):
        if column > 1:
            return
        name, bought = (self.table.item(row, c) for c in (0, 1))
        if not name or not bought:
            return
        used = self.used.get(name.text().strip(), 0)
        amount = store.number(bought.text())
        self.table.setItem(row, 2, cell('%.0f' % used))
        self.table.setItem(row, 3, cell(
            '--' if amount is None else '%.0f' % (amount - used)))
        close, error, _ = self.scores.get(name.text().strip(), (None,) * 3)
        self.table.setItem(row, 4, cell(
            accuracy(dict(close=close, error=error)) or '--'))

    def store(self):
        beans, names = [], set()
        for row in range(self.table.rowCount()):
            name, bought = (self.table.item(row, c).text().strip()
                            for c in (0, 1))
            if not name and not bought:
                continue
            if not name or name in names or store.number(bought or 0) is None:
                self.complain('Row %d needs a name of its own and a weight in '
                              'grams.' % (row + 1))
                return
            names.add(name)
            beans.append(dict(name=name, bought=bought))
        self.save(store.save_beans, beans)


class RoastLogDialog(Dialog):
    HEADERS = ('Date', 'Bean', 'Green', 'Roasted', 'Loss', 'Time', 'Dev', 'Rating',
               'Projection')

    def __init__(self, parent, graph):
        super(RoastLogDialog, self).__init__(parent, 'Roast Log', (880, 460))
        self.graph = graph
        self.table = self.add_table(self.HEADERS, 1)
        self.table.setColumnWidth(0, 150)
        for column in range(2, len(self.HEADERS)):
            self.table.setColumnWidth(column, 72)
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.cellDoubleClicked.connect(lambda *_: self.edit())
        self.body.addLayout(self.buttons)
        self.add_button('NOTES', self.edit)
        self.add_button('AS REFERENCE', self.use)
        self.add_button('CLOSE', self.reject)
        self.fill()

    def fill(self):
        self.roasts = [store.summary(path) for path in store.roasts()]
        self.table.setRowCount(len(self.roasts))
        for row, roast in enumerate(self.roasts):
            notes, loss = roast['notes'], store.loss(roast['notes'])
            date, _, at = roast['date'].partition(' ')
            for column, text in enumerate((
                    date + ' ' + at.replace('-', ':'), notes.get('bean', ''),
                    notes.get('green', ''), notes.get('roasted', ''),
                    '' if loss is None else '%.1f%%' % loss,
                    '--' if roast['seconds'] is None else clock(roast['seconds']),
                    '' if roast['development'] is None else
                    '%.0f%%' % roast['development'],
                    notes.get('rating', ''), accuracy(notes.get('projected')))):
                self.table.setItem(row, column, cell(str(text)))
        if self.roasts:
            self.table.selectRow(0)

    def selected(self):
        row = self.table.currentRow()
        return self.roasts[row]['path'] if 0 <= row < len(self.roasts) else None

    def edit(self):
        path = self.selected()
        if path is None:
            return
        row = self.table.currentRow()
        dialog = NotesDialog(self, store.read_notes(path))
        if not dialog.exec():
            return
        try:
            store.write_notes(path, dialog.notes)
        except OSError as error:
            self.complain('This could not be saved.\n\n%s' % error)
        if path == self.graph.autosavePath:
            self.graph.notes = dialog.notes     # the roast on the screen
        self.fill()
        self.table.selectRow(row)

    def use(self):
        path = self.selected()
        if path and self.graph.try_reference(path):
            self.accept()


class HeatDialog(Dialog):
    """P, I and D of the SR700's thermostat."""
    def __init__(self, parent, roaster):
        super(HeatDialog, self).__init__(parent, 'SR700 Heat Control', (480, 330))
        self.roaster = roaster
        self.text(
            'For small changes, one at a time, between roasts. New values are '
            'used from the next roast on.\n\n'
            'P: heat for each degree below the target. Lower it if the '
            'temperature swings.\n'
            'I: makes up for what is missing over time. Lower it if the '
            'temperature shoots past the target.\n'
            'D: brakes while the temperature rises.')
        form = QtWidgets.QFormLayout()
        self.body.addLayout(form)
        self.boxes = []
        for name, value, limit in zip('PID', roaster.gains,
                                      roasters.SR700_GAIN_LIMITS):
            box = QtWidgets.QDoubleSpinBox()
            box.setDecimals(4)
            box.setRange(0, limit)
            box.setSingleStep(limit / 100)
            box.setValue(value)
            box.setButtonSymbols(
                QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)
            self.boxes.append(box)
            form.addRow(QtWidgets.QLabel(name), box)
        self.body.addStretch(1)
        self.body.addLayout(self.buttons)
        self.add_button('DEFAULTS', self.defaults)
        self.add_button('CANCEL', self.reject)
        self.add_button('SAVE', self.store)

    def defaults(self):
        for box, value in zip(self.boxes, roasters.SR700_GAINS):
            box.setValue(value)

    def store(self):
        gains = tuple(round(box.value(), 4) for box in self.boxes)
        if gains[0] == 0:
            self.complain('With a P of 0 the roaster would hardly heat.')
            return
        self.roaster.gains = gains
        roasters.save_sr700_gains(gains)
        self.accept()


def beep(times=5):
    """The alert sound of the system, repeated to be heard over the fan."""
    QtWidgets.QApplication.beep()
    if times > 1:
        QtCore.QTimer.singleShot(600, lambda: beep(times - 1))


class PhoneDialog(Dialog):
    def __init__(self, parent, server):
        super(PhoneDialog, self).__init__(parent, 'Phone View', (460, 620))
        self.server = server
        self.text(
            'Shows the roast on an iPhone or Android phone in the same Wi-Fi, '
            'with a COOL button. It cannot heat. Point the camera at the code, '
            'then add the page to your home screen.\n\n'
            'Anyone with this address and in your network can see the roast '
            'and press COOL. Stay with the roaster: the phone may sleep or '
            'lose the connection.')
        self.code = QtWidgets.QLabel()
        self.code.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.body.addWidget(self.code, 1)
        self.address = self.text('')
        self.address.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.addLayout(self.buttons)
        self.switch = self.add_button('', self.toggle)
        self.add_button('NEW ADDRESS', self.renew)
        self.add_button('CLOSE', self.reject)
        self.show_address()

    def _start(self, secret):
        try:
            self.server.start(secret)
        except OSError as error:
            self.complain('The phone view cannot start.\n\n%s' % error)
            return
        roasters.save_phone_settings(True, secret)

    def toggle(self):
        secret = roasters.phone_settings()[1] or phone.new_secret()
        if self.server.running:
            self.server.stop()
            roasters.save_phone_settings(False, secret)
        else:
            self._start(secret)
        self.show_address()

    def renew(self):
        """The old address stops working."""
        self._start(phone.new_secret())
        self.show_address()

    def show_address(self):
        on, host = self.server.running, phone.address()
        self.switch.setText('TURN OFF' if on else 'TURN ON')
        self.code.clear()
        if not on:
            self.address.setText('The phone view is off.')
            return
        if host is None:
            self.address.setText('This computer is in no network.')
            return
        url = 'http://%s:%d/%s/' % (host, self.server.port,
                                    roasters.phone_settings()[1])
        self.address.setText(url)
        picture = io.BytesIO()
        segno.make(url, micro=False).save(picture, kind='png', scale=7, border=3)
        pixmap = QtGui.QPixmap()
        pixmap.loadFromData(picture.getvalue())
        self.code.setPixmap(pixmap)


class Tuning(QtCore.QThread):
    progress = Signal(int)
    result = Signal(object)

    def __init__(self, parent, *task):
        super(Tuning, self).__init__(parent)
        self.task = task
        self.stopped = False

    def run(self):
        try:
            self.result.emit(tuning.improve(
                *self.task, progress=self.progress.emit,
                stop=lambda: self.stopped))
        except Exception as error:
            logging.exception('tuning failed')
            self.result.emit(error)


class TuneDialog(Dialog):
    """Fits the projection to the saved roasts, see tuning.py."""

    def __init__(self, parent, tab):
        super(TuneDialog, self).__init__(parent, 'Improve Projection', (520, 340))
        self.tab, self.kind = tab, tab.graphWidget.roaster
        self.thread = None
        self.text(
            'Repeats your saved roasts with other settings of the projection. '
            'The latest ones are held back as a test, and new settings are '
            'only kept if they are better there too. It changes the orange '
            'line and nothing about the heat.')
        self.roasts = store.roasts_to_tune(self.kind)
        self.says = self.text('')
        self.bar = QtWidgets.QProgressBar()
        self.bar.hide()
        self.body.addWidget(self.bar)
        self.body.addStretch(1)
        self.body.addLayout(self.buttons)
        self.go = self.add_button('START', self.start)
        self.back = self.add_button('DEFAULTS', self.reset)
        self.add_button('CLOSE', self.reject)
        self.show_ready()

    def show_ready(self):
        count = len(self.roasts)
        self.go.setEnabled(count >= tuning.LEAST)
        self.back.setEnabled(store.projection_settings(self.kind) is not None)
        self.says.setText(
            '%d %s roasts can be used.' % (count, self.kind) +
            ('' if count >= tuning.LEAST else ' It needs %d of 3 minutes or '
             'more, saved by this version.' % tuning.LEAST))

    def start(self):
        if self.tab.check_roaster_status():
            self.complain('Not during a roast.')
            return
        self.go.setEnabled(False)
        self.back.setEnabled(False)
        self.bar.setValue(0)
        self.bar.show()
        self.thread = Tuning(self, self.roasts, self.tab.new_control,
                             store.projection_settings(self.kind))
        self.thread.progress.connect(self.watch)
        self.thread.result.connect(self.finished_with)
        self.thread.start()

    def watch(self, percent):
        self.bar.setValue(percent)
        if self.tab.check_roaster_status():     # a roast began meanwhile
            self.thread.stopped = True

    def finished_with(self, result):
        self.bar.hide()
        self.show_ready()
        if result is None:
            self.says.setText('Stopped. Nothing was changed.')
        elif isinstance(result, Exception):
            self.says.setText('That did not work: %s' % result)
        else:
            text = ('Mean error for the %d roasts held back: %.1f\u00b0F '
                    'before, %.1f\u00b0F with the new settings. ' % (
                        result['held'], result['before'], result['after']))
            if result['settings']:
                try:
                    store.save_projection_settings(self.kind, result['settings'])
                    text += 'The new ones are used from the next roast on.'
                    self.back.setEnabled(True)
                except OSError as error:
                    text += 'They could not be saved: %s' % error
            else:
                text += 'That is not better, so nothing was changed.'
            self.says.setText(text)

    def reset(self):
        store.save_projection_settings(self.kind, None)
        self.show_ready()

    def done(self, code):
        if self.thread is not None:
            self.thread.stopped = True
            self.thread.wait()
        super(TuneDialog, self).done(code)


class SuggestDialog(Dialog):
    """A recipe to begin with, see suggest.py."""

    def __init__(self, parent, roaster):
        super(SuggestDialog, self).__init__(parent, 'Suggest a Roast', (560, 600))
        self.recipe = None
        self.sr700 = roaster == 'SR700'
        self.crack = (store.first_crack(roaster) if self.sr700 and
                      roasters.learning() else None)
        mine = [b['name'] for b in store.beans()]
        self.bean = combo([''] + mine + [
            o for o in sorted(suggest.ORIGINS) if o not in mine])
        self.bean.setEditable(True)
        self.kind = combo(list(suggest.KINDS), suggest.OTHER)
        form = QtWidgets.QFormLayout()
        form.addRow(QtWidgets.QLabel('Bean'), self.bean)
        form.addRow(QtWidgets.QLabel('Kind'), self.kind)
        self.body.addLayout(form)
        self.advice = []
        self.paste = QtWidgets.QPushButton('PASTE A BEAN PAGE OR LINK')
        self.paste.setAutoDefault(False)
        self.paste.setToolTip('Copy the link or, for the recommended roast too, '
                              'the whole text of a bean\'s page')
        self.paste.clicked.connect(lambda _checked=False: self.read_page())
        self.body.addWidget(self.paste)
        self.found = self.text('')
        self.found.hide()
        row = QtWidgets.QHBoxLayout()
        self.known = QtWidgets.QSpinBox()
        self.known.setRange(suggest.CRACK - suggest.MOST_SHIFT - 1,
                            suggest.CRACK + suggest.MOST_LATER)
        self.known.setSpecialValueText('not known')     # the lowest value
        self.known.setSuffix('\u00b0F')
        if self.crack is not None:
            self.known.setValue(max(self.known.minimum() + 1,
                                    int(round(self.crack))))
        form.addRow(QtWidgets.QLabel('First crack at'), self.known)
        self.guessing = QtWidgets.QPushButton(
            'FIRST GUESS: CLIMB UNTIL I MARK FIRST CRACK')
        self.guessing.setObjectName('viewButton')
        self.guessing.setCheckable(True)
        self.guessing.setAutoDefault(False)
        self.guessing.toggled.connect(lambda _on: self.show_recipe())
        self.body.addWidget(self.guessing)
        self.levels = QtWidgets.QButtonGroup(self)
        for level in suggest.LEVELS:
            button = QtWidgets.QPushButton(level)
            button.setObjectName('viewButton')
            button.setCheckable(True)
            button.setAutoDefault(False)
            self.levels.addButton(button)
            row.addWidget(button)
        self.body.addLayout(row)
        self.says = self.text('')
        self.body.addStretch(1)
        self.body.addLayout(self.buttons)
        self.keep = self.add_button('SAVE', self.store)
        self.add_button('CANCEL', self.reject)
        self.load = self.add_button('LOAD', self.accept)
        self.bean.editTextChanged.connect(self.guess)
        self.kind.currentTextChanged.connect(self.usual_level)
        self.levels.buttonClicked.connect(lambda _: self.show_recipe())
        self.known.valueChanged.connect(lambda _: self.show_recipe())
        self.usual_level()

    def name(self):
        return self.bean.currentText().strip()

    def guess(self):
        kind = suggest.kind_of(self.name())
        if kind and kind != self.kind.currentText():
            self.kind.setCurrentText(kind)
        else:
            self.show_recipe()

    def read_page(self):
        """Only what was copied by hand; nothing is fetched."""
        page = suggest.read_page(QtWidgets.QApplication.clipboard().text())
        self.found.show()
        if not any(page.values()):
            self.found.setText(
                'No bean found in what you copied. On its page in your '
                'browser, select all, copy, and press this again.')
            return
        self.advice = []
        if page['name']:
            self.bean.setEditText(page['name'])
        if page['kind']:
            self.kind.setCurrentText(page['kind'])
        self.advice = page['levels']
        self.usual_level()
        self.found.setText('From the page: %s. Recommended: %s. Check it.' % (
            page['name'] or 'no name',
            ' to '.join(dict.fromkeys((self.advice[0], self.advice[-1])))
            if self.advice else 'not found'))
        if not self.advice:
            self.found.setText(
                'Found: %s. The roast level is the usual one for this kind. '
                'For the seller\'s, select all on the page, copy, and press '
                'this again.' % (page['name'] or page['kind'] or 'no name'))

    def usual_level(self, *_):
        usual = suggest.KINDS[self.kind.currentText()][0]
        if self.advice and usual not in self.advice:
            usual = self.advice[len(self.advice) // 2]
        for button in self.levels.buttons():
            button.setChecked(button.text() == usual)
        self.show_recipe()

    def show_recipe(self):
        chosen = (self.name(), self.kind.currentText(),
                  self.levels.checkedButton().text())
        guess = self.guessing.isChecked()
        self.known.setEnabled(not guess)
        crack = self.known.value()
        self.recipe = (suggest.first_guess(*chosen) if guess else suggest.recipe(
            *chosen, crack=crack if crack > self.known.minimum() else None))
        steps = [s for s in self.recipe['steps'] if not s.get('cooling')]
        text = '%s %s, up to %d\u00b0F.\n\n%s' % (
            'Heat for at most' if guess else 'Heat for',
            clock(sum(s['sectionTime'] + 1 for s in steps)),
            max(s['targetTemp'] for s in steps),
            self.recipe['roastDescription']['description'])
        if not self.sr700:
            text += ('\n\nThis is for the SR700. The SR900 measures '
                     'elsewhere, so the temperatures do not fit it.')
        self.says.setText(text)
        self.load.setEnabled(self.sr700)
        self.keep.setText('SAVE')

    def store(self):
        try:
            store.save_recipe(self.recipe)
        except OSError as error:
            self.complain('This could not be saved.\n\n%s' % error)
        else:
            self.keep.setText('SAVED')
