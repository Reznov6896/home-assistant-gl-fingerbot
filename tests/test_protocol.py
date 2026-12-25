"""Angle <-> push time, and the bytes written for a press."""

import json
from pathlib import Path
import re

import pytest

from custom_components.gl_fingerbot import angle_to_ms, ms_to_angle, options_angle, press_command

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize(
    ("angle", "push_ms"),
    [(15, 300), (70, 667), (75, 700), (90, 800), (120, 1000)],
)
def test_angle_to_ms(angle: int, push_ms: int) -> None:
    """90 and 120 degrees are the KVM's light and firm press (800 and 1000 ms)."""
    assert angle_to_ms(angle) == push_ms
    assert ms_to_angle(push_ms) == angle


def test_options_angle() -> None:
    assert options_angle({}) == 90  # installed before 0.3.0, options never saved
    assert options_angle({"angle": 75}) == 75
    # 0.1.0 saved the push time itself.
    assert options_angle({"push_time": 700}) == 75
    assert options_angle({"push_time": 667}) == 70
    assert options_angle({"angle": 80, "push_time": 700}) == 80


def test_press_command() -> None:
    """0x03 00, then push, hold, pull = push + 3 (ms, uint16 little-endian)."""
    command = bytes.fromhex("0300bc02f401bf02")  # 700, 500, 703
    assert press_command({"angle": 75, "hold_time": 500}) == command
    assert press_command({"push_time": 700, "hold_time": 500}) == command
    assert press_command({}) == bytes.fromhex("03002003f4012303")  # 800, 500, 803


def test_version_is_the_one_of_the_changelog() -> None:
    manifest = json.loads((ROOT / "custom_components/gl_fingerbot/manifest.json").read_text())
    changelog = (ROOT / "CHANGELOG.md").read_text()
    assert re.search(r"^## (\S+)", changelog, re.MULTILINE)[1] == manifest["version"]
