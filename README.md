# GL.iNet Fingerbot for Home Assistant

The short version: the GL.iNet Fingerbot (FGB-01) works without the GL.iNet KVM. It's a plain Bluetooth LE device, and Home Assistant can drive it with any Bluetooth adapter it already uses. This is a small custom integration that does that.

GL.iNet sells the Fingerbot as a Comet KVM accessory and says it only works with their KVM. The "pairing" is actually stored in the USB receiver, not in the Fingerbot. The Fingerbot itself accepts a connection from any adapter.

## What you get

- a Press button (one push with the durations stored in the Fingerbot)
- a battery sensor, read every 12 hours and after each press

## Install

Copy `custom_components/gl_fingerbot` into your Home Assistant `config/custom_components/` and restart. The Fingerbot should show up as discovered (or go to Settings > Devices & services > Add integration > GL.iNet Fingerbot), give it a name and that's it. You need the Bluetooth integration working.

Unplug the GL.iNet USB receiver from the KVM first. When the KVM is connected to the Fingerbot, the Fingerbot stops advertising and Home Assistant can't see it.

## Delay

A press takes about 3 seconds right after the Fingerbot was used, and up to ~15 seconds otherwise. It only advertises every ~10.7 s to save its CR2 battery, so Home Assistant has to wait for it before connecting. I'm fine with that for a door intercom, so the integration connects on demand and doesn't keep the link open.

## Security

The Fingerbot has no authentication. Anything in Bluetooth range can connect to it and make it press, a phone with a BLE app is enough. That's how the device is built, with or without the KVM. Keep it in mind before putting it on a door.

## Protocol

Everything goes through one characteristic, `63630002-39fe-48d0-b1d8-d18d647d5fa9` (service `63630001-39fe-48d0-b1d8-d18d647d5fa9`).

| Write | Does |
|---|---|
| `04` | one press |
| `01` / `02` | push and stay / pull back |
| `00` | stop |
| `03 00` + push, hold, pull (uint16 LE, ms) | set the durations |
| `05 00` + count, interval (uint16 LE) | repeat |
| `06` | stop repeating |
| `0A` | refresh battery |

Reading it returns 6 little-endian uint16: battery %, push ms, hold ms, pull ms, repeat count, repeat interval. The battery can read 101. The Fingerbot advertises as `FGB-01`, with its firmware version in manufacturer data `0xFFFF` (3 bytes, mine says 1.1.0). Firmware updates go through the standard Zephyr SMP service (`8d53dc1d-…`), which is what the KVM uses.

I found this by reading the `fingerbot` script on the KVM (`/usr/sbin/fingerbot`) and then testing from my NAS with bleak. Tested on one Fingerbot, Home Assistant 2026.12.2, TP-Link UB500 adapter.

Written with the help of [Claude Code](https://claude.com/claude-code).
