"""pick_display: a display number that does not exist is an error naming the
available displays (audit B-11). It used to clamp to the last display, so a
config naming a monitor that was unplugged captured another display and sent
that screen to the model instead.

Platform-independent: the display list and the cursor are faked, so no real
screen is read.
"""

from __future__ import annotations

import pytest

from freefall.capture import displays as displays_mod
from freefall.types import DisplayGeometry


def _display(display_id: int, main: bool = False) -> DisplayGeometry:
    return DisplayGeometry(
        display_id=display_id, x=0.0, y=0.0, width_pt=1920.0, height_pt=1080.0, scale=1.0, is_main=main
    )


@pytest.fixture
def two_displays(monkeypatch):
    displays = [_display(11, main=True), _display(22)]
    monkeypatch.setattr(displays_mod, "list_displays", lambda: displays)
    return displays


def test_pick_display_within_range(two_displays):
    assert displays_mod.pick_display(1) is two_displays[0]
    assert displays_mod.pick_display(2) is two_displays[1]


def test_pick_display_beyond_the_last_is_an_error_naming_the_displays(two_displays):
    with pytest.raises(ValueError) as exc:
        displays_mod.pick_display(3)
    message = str(exc.value)
    assert "3" in message  # the number asked for
    assert "1" in message and "2" in message  # the numbers that exist
    assert "1920x1080" in message  # enough to tell the displays apart


def test_pick_display_zero_is_the_display_under_the_cursor(two_displays, monkeypatch):
    monkeypatch.setattr(displays_mod, "cursor_position", lambda: (10.0, 10.0))
    assert displays_mod.pick_display(0) is two_displays[0]
