# -*- coding: utf-8 -*-
# Released under GPLv3
"""A turning 3D view of the current roast in front of earlier ones."""
import logging
import math

from openroast.qt import QtCore, QtGui, QtWidgets

FRAME_MS = 33
DEGREES_PER_FRAME = 0.4
CAMERA = 4.0            # distance; the scene is about 2 wide
POINTS = 120            # per roast


class Roast3D(QtWidgets.QWidget):
    """Every roast is an upright sheet: time across, temperature up. They stand
    one behind the other, the current one in front.

    Drawn with QPainter and not with OpenGL: a crash in a graphics driver would
    end the program in the middle of a roast.
    """

    def __init__(self):
        super(Roast3D, self).__init__()
        self.yaw, self.pitch = -30.0, 20.0
        self.turning = True
        self._drag = None
        self._roasts = []           # (name, seconds, temperatures), new first
        self._sheets = []
        self.setMinimumSize(1, 1)
        self.setToolTip('Drag to turn, double-click to stop or go on.')
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self._turn)

    # -- data -----------------------------------------------------------------

    def set_roasts(self, roasts):
        self._roasts = []
        for name, seconds, temps in roasts:
            points = [(s, t) for s, t in zip(seconds, temps) if t == t]
            step = max(1, len(points) // POINTS)
            points = points[::step] + points[-1:]
            if len(points) > 1:
                self._roasts.append((name, points))
        self._build()
        self.update()

    def _build(self):
        """Scale the roasts into the scene."""
        every = [p for _, points in self._roasts for p in points]
        self.minutes = max([s for s, _ in every] + [60]) / 60.0
        self.low = min([t for _, t in every] + [150])
        self.high = max([t for _, t in every] + [self.low + 100])
        gap = min(0.25, 1.4 / max(len(self._roasts) - 1, 1))
        front = gap * (len(self._roasts) - 1) / 2
        self.depth = front + 0.15
        self._sheets = [
            (name, front - i * gap,
             [(self._x(s), self._y(t)) for s, t in points])
            for i, (name, points) in enumerate(self._roasts)]

    def _x(self, seconds):
        return 2 * seconds / 60.0 / self.minutes - 1

    def _y(self, temp):
        return 0.9 * (temp - self.low) / (self.high - self.low)

    # -- moving ---------------------------------------------------------------

    def showEvent(self, event):
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()

    def _turn(self):
        if self.turning and self._drag is None:
            self.yaw = (self.yaw + DEGREES_PER_FRAME) % 360
            self.update()

    def mousePressEvent(self, event):
        self._drag = event.position()

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            moved = event.position() - self._drag
            self._drag = event.position()
            self.yaw = (self.yaw + moved.x() * 0.5) % 360
            self.pitch = min(80, max(5, self.pitch + moved.y() * 0.5))
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        self.turning = not self.turning

    # -- drawing --------------------------------------------------------------

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        try:
            self._paint(painter)
        except Exception:
            # Better a still picture than an error 30 times a second.
            logging.exception('The 3D view failed')
            self.timer.stop()
        finally:
            painter.end()

    def _projection(self):
        """Return a function from scene to screen coordinates."""
        yaw, pitch = math.radians(self.yaw), math.radians(self.pitch)
        cy, sy, cp, sp = (math.cos(yaw), math.sin(yaw),
                          math.cos(pitch), math.sin(pitch))
        size = min(self.width() * 1.3, self.height() * 2.2)
        mid_x, mid_y = self.width() / 2.0, self.height() / 2.0

        def project(x, y, z):
            y -= 0.32
            across, away = x * cy + z * sy, z * cy - x * sy
            up, near = y * cp - away * sp, y * sp + away * cp
            scale = size / (CAMERA - near)
            return QtCore.QPointF(mid_x + across * scale, mid_y - up * scale)
        return project

    def _paint(self, painter):
        colors = QtGui.QColor
        painter.fillRect(self.rect(), colors(0, 0, 0))
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setFont(QtGui.QFont('VT323', 12))
        if not self._sheets:
            painter.setPen(colors(176, 176, 176))
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter,
                             'No roasts yet')
            return
        project = self._projection()
        self._paint_floor(painter, project)

        # Sheets hide what is behind them, so begin with the one farthest from
        # the camera. This order is right from every side.
        camera_z = (CAMERA * math.cos(math.radians(self.pitch)) *
                    math.cos(math.radians(self.yaw)))
        order = sorted(range(len(self._sheets)), reverse=True,
                       key=lambda i: abs(self._sheets[i][1] - camera_z))
        for i in order:
            name, z, points = self._sheets[i]
            level = 255 if i == 0 else max(90, 190 - 15 * i)
            top = [project(x, y, z) for x, y in points]
            base = [project(points[-1][0], 0, z), project(points[0][0], 0, z)]
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(colors(0, 0, 0, 225))
            painter.drawPolygon(QtGui.QPolygonF(top + base))
            if i == 0:
                painter.setPen(QtGui.QPen(colors(75, 75, 75), 1))
                for (x, _), point in list(zip(points, top))[::4]:
                    painter.drawLine(project(x, 0, z), point)
            painter.setPen(QtGui.QPen(colors(level, level, level),
                                      2.5 if i == 0 else 1.2))
            painter.drawPolyline(QtGui.QPolygonF(top))

        # The current roast stays visible from behind. Dates only for the first
        # and the last of the earlier ones, more would cover each other.
        for i in {len(self._sheets) - 1, min(1, len(self._sheets) - 1), 0}:
            name, z, points = self._sheets[i]
            level = 255 if i == 0 else 150
            painter.setPen(QtGui.QPen(colors(level, level, level), 2.5))
            if i == 0:
                painter.drawPolyline(QtGui.QPolygonF(
                    [project(x, y, z) for x, y in points]))
            x, y = points[-1]
            painter.drawText(project(x, y, z) + QtCore.QPointF(6, 4), name)

    def _paint_floor(self, painter, project):
        d = self.depth
        painter.setPen(QtGui.QPen(QtGui.QColor(60, 60, 60), 1))
        step = next(s for s in (1, 2, 5, 10, 100) if self.minutes / s <= 10)
        marks = [m * step for m in range(int(self.minutes / step) + 1)]
        for minute in marks:
            x = self._x(minute * 60)
            painter.drawLine(project(x, 0, -d), project(x, 0, d))
        for z in (-d, 0, d):
            painter.drawLine(project(-1, 0, z), project(1, 0, z))
        painter.setPen(QtGui.QColor(150, 150, 150))
        for minute in marks:
            painter.drawText(project(self._x(minute * 60), 0, d + 0.12),
                             '%d:00' % minute)
