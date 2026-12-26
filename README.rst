Seth's Openroast
================

A fork of `Roastero/Openroast <https://github.com/Roastero/Openroast>`_,
updated to run on current systems. Changes are listed in ``CHANGELOG.md``.

Run it with Docker
------------------

::

    docker compose up -d --build

Then open http://localhost:6080/vnc.html?autoconnect=1&resize=scale

- To try it without a roaster: ``OPENROAST_MOCK=1 docker compose up -d --build``
- To use a real SR700 (Linux hosts only)::

    docker compose -f compose.yaml -f compose.hardware.yaml up -d --build

  Plug the roaster in first. Set ``ROASTER_DEVICE`` if it is not ``/dev/ttyUSB0``.
  Docker Desktop on macOS and Windows does not pass USB serial devices to
  containers, so run natively there.
- Recipes and saved files are kept in the ``openroast-home`` volume.
- The browser view has no password and is only reachable from the same computer.

Run it natively
---------------

Needs Python 3.10 or newer (the one that comes with macOS is too old)::

    python3 -m venv venv
    venv/bin/pip install .
    venv/bin/openroast

Set ``OPENROAST_MOCK=1`` to use a simulated roaster.

FreshRoast SR900 (beta)
-----------------------

Choose the SR900 in the Roaster menu, then restart Openroast. **This has not
been tested on a real SR900 yet. Stay with the roaster, and try it empty first.**

- Run it natively. Docker does not pass Bluetooth through.
- macOS asks for permission to use Bluetooth the first time. Allow it.
- The bean probe has to be in place. It controls the heat.
- The roaster ends any roast after 15 minutes, cooling follows by itself.
- If the connection drops during a roast, the roaster keeps heating at its last
  level until Openroast reconnects or the 15 minutes are over. Use the controls
  on the roaster.
- During cooling the roaster sets its own fan speed.
- Recipes made for the SR700 need adjusting. Heat, airflow and the position of
  the temperature probe differ.
- Connecting sets the roaster's mains voltage setting to 113-118 V. Set
  ``OPENROAST_SR900_VOLTAGE`` to ``0`` for less or ``2`` for more, and
  ``OPENROAST_SR900_HIGH_ALTITUDE=1`` above 3000 ft.

Licenses
--------

Openroast is licensed under the GPL v3 (``LICENSE``). The SR900 driver and
simulator are derived from `Artisan <https://artisan-scope.org>`_ and are
licensed under the AGPL v3 or later (``openroast/static/License/LICENSE.AGPL``).

The rest of this document is the original project's README. Its installers are
for Openroast 1.2, not this fork.

About Openroast
===============

Openroast is an open source, cross-platform application for home coffee
roasting. Openroast is currently designed to interface with the
FreshRoast SR700 USB controlled coffee roaster, with the capability of
extending to any computer assisted home roasting device. Openroast makes
it simple to dial-in recipes in a repeatable, consistent manner allowing
a user to achieve the same results every time.

Features
--------

-  Roast Graph
-  Simplified user interface
-  Superior temperature control - ability to set specific target
   temperatures rather than just low, medium, or high heat settings
-  Create/Import/Export Recipes

Screenshots
-----------

|Roast Tab Screenshot| |Recipe Edit Tab Screenshot|

Installing Openroast
====================
Latest Release
--------------
Openroast 1.2 is currently in 'rc' or 'release candidate' phase. The alpha releases have done quite well with early testers, so the app is ready for a broader audience.

*For Windows or Mac, you do not need to install python interpreters or any other software, other than what is included in the install packages.*

- `Openroast 1.2 for Windows 10 64-bit`_ (for most Windows users)
- `Openroast 1.2 for Mac`_
- `Openroast 1.2 for Windows 10 32-bit`_ (for those running on very old hardware)

For Linux OSes, downloading the project files and performing a :code:`py35 -mpip install .` in the project root directory is the only way to install the software at this time.

Installation Instructions
-------------------------
- Windows - see `For Users: Installing Openroast for Windows`_
- Mac - see `For Users: Installing Openroast for Mac`_
- Ubuntu/Linux - see `For Developers: Installing and Running Openroast`_

Developer Corner
================
We have recently made this project easier to manage from a build generation perspective, facilitating future maintenance and updates. See `For Developers`_ pages in the project wiki for details.

License
-------

The Openroast app code is released under GPL v3.

.. _Openroast 1.2 for Windows 10 64-bit: https://github.com/Roastero/Openroast/releases/tag/v1.2.0rc3
.. _Openroast 1.2 for Windows 10 32-bit: https://github.com/Roastero/Openroast/releases/tag/v1.2.0rc3
.. _Openroast 1.2 for Mac: https://github.com/Roastero/Openroast/releases/tag/v1.2.0rc3

.. _For Users\: Installing Openroast for Windows: https://github.com/Roastero/Openroast/wiki/For-Users:-Installing-Openroast-for-Windows
.. _For Users\: Installing Openroast for Mac: https://github.com/Roastero/Openroast/wiki/For-Users:-Installing-Openroast-for-Mac
.. _For Developers\: Installing and Running Openroast: https://github.com/Roastero/Openroast/wiki/For-Developers:-Installing-and-Running-Openroast
.. _For Developers: https://github.com/Roastero/Openroast/wiki/For-Developers

.. |Gitter| image:: https://badges.gitter.im/Join%20Chat.svg
   :target: https://gitter.im/Roastero/openroast?utm_source=badge&utm_medium=badge&utm_campaign=pr-badge
.. |Roast Tab Screenshot| image:: docs/wiki/img/Openroast_1.2.png
.. |Recipe Edit Tab Screenshot| image:: docs/wiki/img/Openroast_1.2_recipeedit.png
