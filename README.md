# GL.iNet Fingerbot (FGB-01) for Home Assistant, over Bluetooth without the KVM

A Home Assistant custom integration for the GL.iNet Fingerbot (FGB-01): it drives the Fingerbot over plain Bluetooth LE, without the GL.iNet Comet KVM, through the Bluetooth adapter Home Assistant already uses.

GL.iNet sells the Fingerbot as a Comet KVM accessory, and their [user guide](https://docs.gl-inet.com/kvm/en/user_guide/gl-fgb-01/) says it can currently only be used with a GL.iNet KVM. The "pairing" is stored in the USB receiver, not in the Fingerbot: the KVM's own `fingerbot` script writes the Fingerbot address into the receiver with a vendor HCI command. The Fingerbot itself accepts a connection without pairing. It was only tried with one adapter, a TP-Link UB500. Bluetooth proxies (ESPHome) haven't been tried.

## What you get

- Press (button): presses with the angle and times set in the options. It can also press several times in a row.
- Light press (90°) and Firm press (120°) (buttons, off by default): the two presses of the KVM, whatever the angle in the options. The hold time and the number of presses still come from the options. The firm one can knock a badly stuck Fingerbot off its mount.
- Hold down (switch): pushes and stays down until you turn it off.
- Bring the finger back (button, under Configuration): sends the Fingerbot's own "return" command, in case the finger ever stays down.
- Battery (sensor): measured every 12 hours and after each press (not after a press of more than 5 seconds, going down and up included). If the Fingerbot doesn't answer, it tries again every 30 minutes and shows unavailable meanwhile.
- Last press (sensor): time of the last press the Fingerbot acknowledged, kept across restarts.
- Last press result (sensor): Done, Failed, or Partly done when several presses were asked and only the first ones were done (Bluetooth link dropped, script stopped).
- Bluetooth signal (sensor, off by default): signal strength of the last advertisement, about every 10.7 seconds.

![Device page in Home Assistant (French UI)](images/device.png)

## Options

Settings > Devices & services > GL.iNet Fingerbot > Configure. They apply right away, no reload needed.

| Option | Range | Default |
| --- | --- | --- |
| Angle (approximate, see [below](#angle)) | 15 to 120 degrees | 75 |
| Hold time | 100 to 60000 ms | 500 |
| Number of presses | 1 to 5 | 1 |
| Pause between presses | 300 to 5000 ms | 1000 |
| Keep the connection open (see [below](#keeping-the-connection-open)) | on or off | off |

![The options of the Fingerbot in Home Assistant, with Keep the connection open at the bottom](images/options.png)

## Install

It needs Home Assistant 2026.12 or newer and the Bluetooth integration working.

1. If you use the Fingerbot with the KVM, unplug its USB receiver from the KVM. While the KVM is connected to it, Home Assistant may not find it.
2. Add this repo to HACS as a custom repository (type Integration), or copy `custom_components/gl_fingerbot` into your Home Assistant `config/custom_components/`.
3. Restart Home Assistant.
4. The Fingerbot should show up as discovered (or go to Settings > Devices & services > Add integration > GL.iNet Fingerbot), give it a name and that's it.

## Use it in an automation

With a Fingerbot named `Desk PC`, this presses at 8:00 and leaves a notification if the press isn't confirmed:

```yaml
alias: Desk PC, power on in the morning
triggers:
  - trigger: time
    at: "08:00:00"
actions:
  - action: button.press
    target:
      entity_id: button.desk_pc_press
    continue_on_error: true   # go on to the check below
  - if:
      - condition: not
        conditions:
          - condition: state
            entity_id: sensor.desk_pc_last_press_result
            state: ok
    then:
      - action: persistent_notification.create
        data:
          title: Fingerbot
          message: "Press not confirmed: {{ states('sensor.desk_pc_last_press_result') }}"
```

The result is `ok`, `failed` or `partial`. Don't press again by itself on `failed`: the press can have happened with only the reply lost, and a second one could turn the PC off. These are the English entity IDs, Home Assistant makes them in its own language, so copy yours from the device page.

## Delay

The Fingerbot only advertises every ~10.7 s to save its CR2 battery. By default the integration connects on demand, so it has to wait for that before each press. With Keep the connection open turned on, the link is already there.

Time between the press in Home Assistant and the confirmation by the Fingerbot, on the one tested:

| Keep the connection open | Presses | Median | Shortest and longest |
| --- | --- | --- | --- |
| off | 20 | 10.2 s | 1.5 s, 15.7 s |
| on | 19 | 0.5 s | 0.3 s, 0.9 s |

If the Fingerbot is out of range, it can take about a minute before the error shows up.

Presses asked while one is running wait for their turn, so a double tap presses twice. Each one needs its own connection, which can add up to ~15 seconds (not when the connection is kept open). One that waited more than 2 minutes is dropped with an error. Turning Hold down off, or Bring the finger back, stops a series after the press under way and drops the presses waiting. If Home Assistant shows an error, look before pressing again: the press can have happened with only the reply lost.

`Done` means the Fingerbot took the order. It can't tell whether the button went down.

## Angle

There is no force setting. The push time decides how far the arm turns. The KVM only offers two levels, "Lightly Press" (push 800 ms) and "Firmly Press" (1000 ms), and GL.iNet's product pictures give 90 and 120 degrees for them. The integration draws a straight line through those two points (push ms = (angle + 30) / 0.15), so 75 degrees is 700 ms. That assumes the motor turns at a constant speed. The real angle hasn't been measured, so treat the number as approximate and adjust it.

Start low: a new install is set to 75 degrees, below the KVM's light press. On a button flush with the base, 65 and 67 degrees didn't reach it, 70 didn't press it all the way and 75 worked. At 120 it pushed hard enough to risk knocking the Fingerbot off its mount. Leave some margin. At 80, with two presses 11 seconds apart, the second one didn't push the button. At 85 both worked.

Every press sends the angle and hold time, with pull = push + 3 ms like the KVM does, so they don't depend on what the Fingerbot kept. Several presses run on one connection: the integration waits for the whole movement (down, hold, up) plus the pause before sending the next one.

Hold down doesn't send an angle. The Fingerbot goes to the one it kept, which is the angle of the last press, and there's no known command to change it without pressing. If that angle is larger than the one in the options, after a firm press for example, Hold down gives an error instead: press once with Press, then try again. It can't tell whether its finger is down, so the switch shows what Home Assistant last sent: Press and Bring the finger back turn it off, and it's restored after a restart.

## Security

The Fingerbot has no authentication. Anything in Bluetooth range can connect to it and make it press, a phone with a BLE app is enough. That's how the device is built, with or without the KVM. Keep it in mind before putting it on a door.

Turning on Keep the connection open doesn't hide the Fingerbot. While connected to Home Assistant, the one tested kept advertising as connectable and a phone still listed it. Whether a second device can press it at the same time hasn't been tried.

## Keeping the connection open

It takes up a connection slot of the Bluetooth adapter. The battery reading didn't go down in the first 6 days: 94 when the option was turned on, 99 after 19 presses. It was already climbing before that, so it doesn't say how long a battery lasts.

After a drop or a restart, Home Assistant reconnects at the next advertisement, then waits longer between tries (up to 10 minutes) if the link keeps failing. A press that got no answer is never sent again. If the kept connection turns out to be dead, Hold down, Bring the finger back and the 12-hour battery measure are tried once more on a new one. A press asked while Home Assistant can't hear the Fingerbot waits up to 30 seconds for it, then gives an error.

## Protocol

Everything goes through one characteristic, `63630002-39fe-48d0-b1d8-d18d647d5fa9` (service `63630001-39fe-48d0-b1d8-d18d647d5fa9`).

| Write | Does |
| --- | --- |
| `04` | one press with the stored durations |
| `01` / `02` | push and stay / pull back |
| `00` | stop |
| `03 00` + push, hold, pull (uint16 LE, ms) | store the durations and press once |
| `05 00` + count, interval (uint16 LE) | repeat (not used here) |
| `06` | stop repeating |
| `09` | bring the finger back to rest |
| `0A` | measure the battery |

Reading it returns 6 little-endian uint16: battery %, push ms, hold ms, pull ms, repeat count, repeat interval. The battery value is the last measure: on the one tested it read 0 until `0A` was sent, then 68. Two measures an hour apart gave 69 and 75, so don't read too much into a few points. It can read 101, the integration caps it at 100. The Fingerbot advertises as `FGB-01`, with its firmware version in manufacturer data `0xFFFF` (3 bytes, 1.1.0 on the one tested). Firmware updates go through the standard Zephyr SMP service (`8d53dc1d-...`), which is what the KVM uses.

The protocol comes from reading the `fingerbot` script on the KVM (`/usr/sbin/fingerbot`), then testing with bleak.

## Tested on

One Fingerbot (firmware 1.1.0), Home Assistant 2026.12.2, TP-Link UB500 adapter. Press, several presses, two presses asked at once, Bring the finger back, the battery measure and Keep the connection open were tried on the Fingerbot. The commands of Hold down (`01`, `02`) were too, from a script, not with the switch. Light press, Firm press, the 60 s hold time, the 2 minute limit, stopping a series and the second try on a dead connection were only tried against the fake one below.

The tests run without any Bluetooth hardware, against a fake Fingerbot, with Home Assistant's own `pytest-homeassistant`:

```shell
pip install -r requirements_test.txt
pytest
```

Written with the help of [Claude Code](https://claude.com/claude-code).

What changed between versions is in [CHANGELOG.md](CHANGELOG.md).

## License

MIT, see [LICENSE](LICENSE).
