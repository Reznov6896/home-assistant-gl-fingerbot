# Changelog

## 0.4.0

- The battery is measured before it's read. The Fingerbot repeats its last measure until it's asked for a new one: mine showed 100 for five days, then 0, and it was at 69.
- A press asked while another one is running now waits for its turn. It used to be ignored, so `ignored` is gone from Last press result.
- Hold time goes up to 60 seconds, like on the KVM.
- Light press (90°) and Firm press (120°) buttons, off by default.
- Hold down gives an error if the Fingerbot kept a larger angle than the one in the options.
- A script stopped before the first press is confirmed gives `failed`. It used to leave the result of the press before.

## 0.3.0

- A new install starts at 75 degrees, it was 90. An existing one keeps its angle, also if you never opened its options.
- Last press result has a new value, `partial` (Partly done): several presses were asked and the Bluetooth link dropped after the first ones. It used to say `failed` and Last press didn't move, so pressing again meant one press too many. The error now says how many presses were confirmed.
- A script stopped between two presses gives `partial` too. Before, the presses already done were lost.
- A Bluetooth disconnect that never ends no longer blocks the next presses.
- README: an automation to copy, and the USB receiver step comes first.
- If you have an automation that waits for `failed`, add `partial` to it. With a single press nothing changes.

## 0.2.0

- The angle is set in degrees instead of the push time. A push time saved by an older version is converted (700 ms shows as 75).
- Several presses in a row, with a pause between them.
- Hold down switch and Bring the finger back button.
- Last press, Last press result and Bluetooth signal sensors (the signal is off by default).
