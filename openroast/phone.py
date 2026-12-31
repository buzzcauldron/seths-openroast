# -*- coding: utf-8 -*-
# Released under GPLv3
"""The roast on a phone in the same network: a page with the graph and COOL.

The computer keeps the control. The phone can only look and press COOL, it can
never heat. With a roasting computer (station.py) it can do more, but the heat
still needs a key pressed at the roaster. The address has a secret in it, and nothing goes over the internet.
"""
import hmac
import json
import logging
import os
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from openroast import page3d
from openroast import store
from openroast import utils
from openroast.qt import Signal
from openroast.qt import QtCore

PORT = 8700


def new_secret():
    return secrets.token_urlsafe(12)


def address():
    """Of this computer in the home network, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(('10.255.255.255', 1))        # sends nothing
            found = s.getsockname()[0]
        except OSError:
            return None
    return None if found.startswith('127.') else found


class Handler(BaseHTTPRequestHandler):
    LONGEST = 2000          # bytes of a command
    timeout = 3             # a silent connection does not keep its place
    server_version, sys_version = 'Openroast', ''

    def _path(self):
        """What is wanted after the secret, or None without it."""
        parts = self.path.split('?')[0].split('/')
        if len(parts) == 3 and hmac.compare_digest(
                parts[1].encode(), self.server.secret.encode()):
            return parts[2]
        return None

    def _send(self, body=b'', kind='application/json', status=200):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        wanted = self._path()
        if wanted == '':
            self._send(self.server.page, 'text/html; charset=utf-8')
        elif wanted == 'state':
            state, at = self.server.state
            self._send(json.dumps(dict(
                state, age=round(time.monotonic() - at, 1))).encode())
        elif wanted == '3d':
            # The real ones, also while the roaster is a simulated one.
            real = os.path.join(store.folder(), 'Roasts')
            text = page3d.page(paths=store.roasts(where=real)) or page3d.page()
            self._send((text or 'No roasts yet.').encode(),
                       'text/html; charset=utf-8')
        elif wanted == 'recipes' and self.server.control:
            self._send(json.dumps(self.server.control.recipes()).encode())
        else:
            self._send(status=404)

    def do_POST(self):
        # The header keeps other web pages from pressing it.
        if self._path() == 'cool' and self.headers.get('X-Openroast'):
            self.server.cool()
            self._send(b'{}')
        elif (self._path() == 'do' and self.headers.get('X-Openroast') and
                self.server.control):
            try:
                length = int(self.headers.get('Content-Length', ''))
                if not 0 < length <= self.LONGEST:
                    raise ValueError('length')
                asked = json.loads(self.rfile.read(length))
                what, value = asked['do'], asked.get('value')
            except (ValueError, KeyError, TypeError, AttributeError):
                self._send(status=400)
                return
            self._send(json.dumps(
                dict(why=self.server.control.ask(what, value))).encode())
        else:
            self._send(status=404)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    MOST = 24               # connections at a time

    def __init__(self, *args):
        self._room = threading.BoundedSemaphore(self.MOST)
        super(Server, self).__init__(*args)

    def process_request(self, request, client_address):
        # More than that is nobody's phone. They get nothing, the roast goes on.
        if not self._room.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super(Server, self).process_request(request, client_address)
        except Exception:
            self._room.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super(Server, self).process_request_thread(request, client_address)
        finally:
            self._room.release()

    def handle_error(self, request, client_address):
        logging.debug('phone: %s went away', client_address)


class Phone(QtCore.QObject):
    coolPressed = Signal()       # reaches the window's own thread

    def __init__(self, parent=None):
        super(Phone, self).__init__(parent)
        self._server = None

    @property
    def running(self):
        return self._server is not None

    def start(self, secret, port=PORT, host='', control=None):
        """Raises OSError if the port is taken. control: a Station."""
        self.stop()
        server = Server((host, port), Handler)
        server.secret = secret
        server.page = utils.get_resource_string('static/phone.html')
        server.state = {}, time.monotonic()
        server.control = control
        server.cool = self.coolPressed.emit
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self._server = server
        self.port = server.server_address[1]

    def stop(self):
        server, self._server = self._server, None
        if server:
            server.shutdown()
            server.server_close()

    def publish(self, state):
        if self._server:
            self._server.state = state, time.monotonic()


def snapshot(tab):
    """What the page shows, of a RoastTab."""
    graph, roaster = tab.graphWidget, tab.roaster

    def points(seconds, temps, step=1):
        found = [(round(s), round(t, 1)) for s, t in zip(seconds, temps)
                 if t is not None and t == t]
        return found[::step] + found[-1:]
    ror = graph.rorValueList[-1] if graph.rorValueList else float('nan')
    beans, air = tab.temperatures()
    ref = graph._aligned_reference() if graph.reference else ((), ())
    more = {} if tab.station is None else dict(station=tab.station.state())
    if graph.two_probes or tab.two_probes():
        more.update(
            # the air is a probe's, and the roaster has a curve of its own
            own=roaster.current_temp,
            airs=points(graph.graphXValueList, graph.airValueList, 3),
            owns=points(graph.graphXValueList, graph._own_curve(), 3))
    return dict(
        more, state=roaster.get_roaster_state(), connected=bool(roaster.connected),
        beans=beans, air=air, target=roaster.target_temp,
        fan=roaster.fan_speed, heat=tab.heat_level(),
        left=roaster.time_remaining,
        seconds=graph.graphXValueList[-1] if graph.graphXValueList else 0,
        ror=None if ror != ror else round(ror),
        length=graph._time_end(), events=graph.events,
        curve=points(graph.graphXValueList, graph.graphYValueList, 3),
        projected=points([p[0] for p in graph._projected],
                         [p[1] for p in graph._projected]),
        reference=points(*ref, 4),
        plan=[list(step) for step in graph.plan],
        behind=tab.behind(), cools=tab.cools_at(), expected=tab.expected_marks(),
        expects=points(*zip(*(tab.expected_curve() or [(0, None)]))), score=graph.score.result(),
        alarm='' if tab.alarmButton.isHidden() else tab.alarmButton.text(),
        fault=getattr(roaster, 'fault', None))
