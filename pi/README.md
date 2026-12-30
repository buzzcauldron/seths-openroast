# A Raspberry Pi as roasting computer

The Pi stays at the roaster and starts Openroast by itself. The phone is the
screen. A key at the roaster starts the heat, and cools. **Not yet tried on a
real Pi or with a real roaster.**

## What it needs

- Raspberry Pi 4 or 5, 64-bit Raspberry Pi OS **Lite**, based on Debian 13 (Trixie)
- any USB key pad or keyboard
- a phone in the same Wi-Fi

## Setting it up

1. With Raspberry Pi Imager, write Raspberry Pi OS Lite (64-bit) to the card. In
   its settings choose the name `openroast`, a user, your Wi-Fi, and turn on SSH.
2. On the Mac, in this folder: `pi/send.sh USER@openroast.local`
3. `ssh USER@openroast.local`, then `openroast/pi/install.sh --try` for the
   simulated roaster. Without `--try` it is the real one.
4. Scan the code it shows. Keep the address to yourself: whoever has it and is
   in your Wi-Fi can use the page.
5. **SET UP KEYS** on the phone gives each key its job. Before that, any key
   starts and cools, also a turn of a knob.

## Roasting

1. On the phone: recipe, ounces, extension tube, **ROAST**.
2. Within a minute, press the key at the roaster. Only that starts the heat.
3. Mark first crack with the key or on the phone. The recipe cools by itself, and
   the key or COOL on the phone cools at once.

If the phone goes away, the roast goes on as planned and cools. If Openroast
ends or crashes, the roaster is put into cooling.

**If the Pi loses its power, nothing can tell the roaster to cool: it may go on
heating.** Never switch the Pi off during a roast, and stay with the roaster.
Try with the empty roaster what its own buttons do while the Pi controls it.

With a knob it also works without touching the phone: turn it to a recipe, push,
turn it to the ounces, push, then press the start key. The page shows each step.
In a roast, the knob moves the target by 5 degrees, and a push marks CHARGE.

The phone's screen stays on after a tap on the page, until 5 minutes after the
roast. That uses a silent video, which may pause music on the phone.

## A probe in the beans

Load `arduino/thermometer` onto the Arduino once, from any computer. Then plug it
into the Pi: it is found by itself and becomes BEANS, and the roaster's own sensor
is shown below the graph. Plug it in before the roast, during one nothing changes.
Without it, or without a reading, the roaster's sensor is used as before. The
targets always refer to the roaster's sensor.

Two probes work on one Arduino, each with its own MAX6675. They share 5V, GND, SCK
(13) and SO (12). CS of the board for the beans goes to pin 9, CS of the other to
pin 10. Each may also have an Arduino of its own, in any USB port. The second becomes AIR, and the roaster's sensor is shown below the graph.

## Afterwards

- `openroast/venv/bin/python -m openroast --phone-address` shows the code again
  (inside the `openroast` folder)
- `journalctl -u openroast` shows what went wrong
- `sudo poweroff` before you unplug the Pi
