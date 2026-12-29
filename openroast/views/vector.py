# -*- coding: utf-8 -*-
# Released under GPLv3
"""Thin white lines on black, like the computer displays of 1970s films."""
import logging

from openroast.qt import QtCore, QtGui, QtWidgets

FONT = 'Openroast Mono'


# The projected line is the only thing in color: a quiet orange.
PASTEL = '#e8b08a'


def gray(level):
    return QtGui.QColor(level, level, level)


def pen(level, width=1.0):
    return QtGui.QPen(gray(level), width)


def brackets(painter, rect, size=9):
    """Corners instead of a full frame."""
    x, y = QtCore.QPointF(size, 0), QtCore.QPointF(0, size)
    for corner, dx, dy in ((rect.topLeft(), 1, 1), (rect.topRight(), -1, 1),
                           (rect.bottomLeft(), 1, -1),
                           (rect.bottomRight(), -1, -1)):
        painter.drawLine(corner, corner + x * dx)
        painter.drawLine(corner, corner + y * dy)


def sight(painter, at, size=9):
    """A sight around a point."""
    brackets(painter, QtCore.QRectF(at.x() - size, at.y() - size,
                                    2 * size, 2 * size), size * 0.6)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        way = QtCore.QPointF(dx, dy)
        painter.drawLine(at + way * size, at + way * size * 1.8)


class Drawing(QtWidgets.QWidget):
    """Calls draw(painter). An error stops the picture, not the roast."""

    def __init__(self):
        super(Drawing, self).__init__()
        self.setMinimumSize(1, 1)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        try:
            painter.fillRect(self.rect(), gray(0))
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            self.draw(painter)
        except Exception:
            logging.exception('%s failed', type(self).__name__)
        finally:
            painter.end()


class Panel(QtWidgets.QWidget):
    """A box with marked corners."""
    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), gray(0))
        painter.setPen(pen(70))
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.drawRect(rect)
        painter.setPen(pen(255, 1.5))
        brackets(painter, rect.adjusted(0.5, 0.5, -0.5, -0.5))
        painter.end()


class Status(Drawing):
    """What the heat does, how far the target is, and when it is reached."""
    LEVELS = 8
    ROW = 26
    LONGEST = 600           # seconds; further ahead the rate says nothing

    def __init__(self):
        super(Status, self).__init__()
        self.off = self.heat = self.seconds = self.score = None
        self.heatClicked = None         # called for a click on that row
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding,
                           QtWidgets.QSizePolicy.Policy.Expanding)

    def show_values(self, temp, target, ror, heat, roasting, score=None,
                    manual=False):
        """ror: deg/min or NaN. heat: 0 to 8, None if it is not known. score:
        of the projection, see projection.Score."""
        self.score = score
        self.off = self.heat = self.seconds = None
        if roasting:
            self.heat = heat
            self.off = None if manual else temp - target
            if self.off is not None and ror == ror and ror * self.off < 0:
                seconds = -self.off / ror * 60
                self.seconds = seconds if seconds <= self.LONGEST else None
        self.update()

    def mousePressEvent(self, event):
        if self.heatClicked and event.position().y() < 6 + self.ROW:
            self.heatClicked()

    def rows(self):
        return (('HEAT', '--' if self.heat is None else
                 '%d/%d' % (self.heat, self.LEVELS)),
                ('FROM TARGET', '--' if self.off is None else
                 '%+.0f\u00b0' % self.off),
                ('AT TARGET IN', '--' if self.seconds is None else
                 '%d:%02d' % divmod(int(self.seconds), 60)),
                ('PROJECTION', '--' if self.score is None else
                 '%.0f%%  \u00b1%.0f\u00b0' % (
                     self.score['close'], self.score['error'])))

    def draw(self, painter):
        rows = self.rows()
        room = (self.height() - 8) // self.ROW
        painter.setFont(QtGui.QFont(FONT, 12))
        align = QtCore.Qt.AlignmentFlag
        for i, (name, value) in enumerate(rows[:room]):
            line = QtCore.QRectF(6, 6 + i * self.ROW, self.width() - 12,
                                 self.ROW)
            painter.setPen(pen(176))
            painter.drawText(line, align.AlignVCenter | align.AlignLeft, name)
            painter.setPen(pen(255))
            painter.drawText(line, align.AlignVCenter | align.AlignRight, value)
            if name == 'HEAT':
                self._bar(painter, line.adjusted(110, 7, -50, -7))

    def _bar(self, painter, box):
        step = box.width() / self.LEVELS
        for k in range(self.LEVELS):
            cell = QtCore.QRectF(box.x() + k * step + 2, box.y(), step - 4,
                                 box.height())
            painter.setPen(pen(110))
            painter.drawRect(cell)
            if self.heat is not None and k < self.heat:
                painter.fillRect(cell, gray(255))
