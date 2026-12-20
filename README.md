# GL.iNet Fingerbot for Home Assistant

The short version: the GL.iNet Fingerbot (FGB-01) works without the GL.iNet KVM. It's a plain Bluetooth LE device, and Home Assistant can drive it with any Bluetooth adapter it already uses. This is a small custom integration that does that.

GL.iNet sells the Fingerbot as a Comet KVM accessory and says it only works with their KVM. The "pairing" is stored in the USB receiver, not in the Fingerbot: the KVM's own `fingerbot` script writes the Fingerbot address into the receiver with a vendor HCI command. The Fingerbot itself accepts a connection from any adapter.

## What you get

- a Press button, with push time and hold time in the integration options (see Angle below)
- a battery sensor, read every 12 hours and after each press (if the Fingerbot doesn't answer, it tries again every 30 minutes and shows unavailable meanwhile)

![Device page in Home Assistant (French UI)](images/device.png)

## Install

Add this repo to HACS as a custom repository (type Integration), or copy `custom_components/gl_fingerbot` into your Home Assistant `config/custom_components/`, then restart. It needs Home Assistant 2026.12 or newer. The Fingerbot should show up as discovered (or go to Settings > Devices & services > Add integration > GL.iNet Fingerbot), give it a name and that's it. You need the Bluetooth integration working.

Unplug the GL.iNet USB receiver from the KVM first. When the KVM is connected to the Fingerbot, the Fingerbot stops advertising and Home Assistant can't see it.

## Delay

A press takes about 3 seconds right after the Fingerbot was used, and up to ~15 seconds otherwise. It only advertises every ~10.7 s to save its CR2 battery, so Home Assistant has to wait for it before connecting. I'm fine with that for a door intercom, so the integration connects on demand and doesn't keep the link open. If the Fingerbot is out of range, it can take about a minute before the error shows up.

A second press while the first one is still connecting is ignored, so a double tap doesn't press twice. If Home Assistant shows an error, look before pressing again: the press can have happened with only the reply lost.

## Angle

There is no force setting. The push time decides how far the arm turns. The KVM only offers two levels, "Lightly Press" (push 800 ms) and "Firmly Press" (1000 ms), and GL.iNet's product pictures give 90 and 120 degrees for them.

My intercom button sits flush with the base, and at 120 degrees it pushed hard enough that I was worried the Fingerbot would come off the wall. So I went down step by step: 633 ms and 647 ms didn't reach the button, 667 ms (roughly 70 degrees if the motor turns at a constant speed) did.

Both times are in the integration options (Settings > Devices & services > GL.iNet Fingerbot > Configure). The defaults are the KVM's light press, push 800 ms and hold 500 ms, and push stops at 1000 ms, the most the KVM uses. Pull is always push + 3 ms like the KVM does. Every press sends these values, so they don't depend on what the Fingerbot kept.

![Options (French UI)](images/options.png)

## Security

The Fingerbot has no authentication. Anything in Bluetooth range can connect to it and make it press, a phone with a BLE app is enough. That's how the device is built, with or without the KVM. Keep it in mind before putting it on a door.

## Protocol

Everything goes through one characteristic, `63630002-39fe-48d0-b1d8-d18d647d5fa9` (service `63630001-39fe-48d0-b1d8-d18d647d5fa9`).

| Write | Does |
|---|---|
| `04` | one press with the stored durations |
| `01` / `02` | push and stay / pull back |
| `00` | stop |
| `03 00` + push, hold, pull (uint16 LE, ms) | store the durations and press once |
| `05 00` + count, interval (uint16 LE) | repeat |
| `06` | stop repeating |
| `0A` | refresh battery |

Reading it returns 6 little-endian uint16: battery %, push ms, hold ms, pull ms, repeat count, repeat interval. The battery can read 101, the integration caps it at 100. The Fingerbot advertises as `FGB-01`, with its firmware version in manufacturer data `0xFFFF` (3 bytes, mine says 1.1.0). Firmware updates go through the standard Zephyr SMP service (`8d53dc1d-...`), which is what the KVM uses.

I found this by reading the `fingerbot` script on the KVM (`/usr/sbin/fingerbot`) and then testing from my NAS with bleak. Tested on one Fingerbot, Home Assistant 2026.12.2, TP-Link UB500 adapter.

Written with the help of [Claude Code](https://claude.com/claude-code).
