# Changelog

## 0.5.0 (2027-01-02)

- New option, Keep the connection open, off by default. A press is confirmed in about half a second instead of 10. Home Assistant reconnects by itself after a drop.
- A press that waited more than 2 minutes is also dropped if the time went into connecting.
- README: the time of 39 presses with and without the option, and what the battery did.

## 0.4.1 (2026-12-26)

Includes 0.4.0, which had no release.

- The battery is measured before it's read. The Fingerbot repeats its last measure until it's asked for a new one, so the sensor could stay at 100 for days, or drop to 0 with a battery that was fine.
- A press asked while another one is running now waits for its turn, up to 2 minutes. It used to be ignored, so `ignored` is gone from Last press result.
- Hold time goes up to 60 seconds, like on the KVM.
- Light press (90°) and Firm press (120°) buttons, off by default.
- Hold down gives an error if the Fingerbot kept a larger angle than the one in the options.
- Turning Hold down off or Bring the finger back stops a series and drops the presses waiting. Reloading the integration does too.
- A script stopped before the first press is confirmed gives `failed`. It used to leave the result of the press before.

## 0.3.0 (2026-12-23)

- A new install starts at 75 degrees, it was 90. An existing one keeps its angle, also if you never opened its options.
- Last press result has a new value, `partial` (Partly done): several presses were asked and the Bluetooth link dropped after the first ones. It used to say `failed` and Last press didn't move, so pressing again meant one press too many. The error now says how many presses were confirmed.
- A script stopped between two presses gives `partial` too. Before, the presses already done were lost.
- A Bluetooth disconnect that never ends no longer blocks the next presses.
- README: an automation to copy, and the USB receiver step comes first.
- If you have an automation that waits for `failed`, add `partial` to it. With a single press nothing changes.

## 0.2.0 (2026-12-21)

- The angle is set in degrees instead of the push time. A push time saved by an older version is converted (700 ms shows as 75).
- Several presses in a row, with a pause between them.
- Hold down switch and Bring the finger back button.
- Last press, Last press result and Bluetooth signal sensors (the signal is off by default).

## 0.1.0 (2026-12-20)

First version: press button, battery, push and hold time in the options.
