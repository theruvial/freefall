"""F-26: ChangeGate must see a ticked checkbox (a small, strong, two-dimensional
change) without calling a blinking caret or capture noise a change.

The frames are synthetic, at the capturer's usual scale (1280 wide). Measured
on these scenes: the global 96x60 mean for the checkbox tick is ~0.01, far
under the 1.5 threshold; the tick's best 24px tile holds 8 pixels differing by
more than 32 gray levels, spread over 4 rows and 4 columns; a 2px caret holds
6 such pixels but all in 1 column; a JPEG round-trip and sigma-4 noise hold
none. The thresholds in capture/gate.py come from these numbers.
"""

from __future__ import annotations

import io
import random

from PIL import Image, ImageChops, ImageDraw

from freefall.capture.gate import ChangeGate

W, H = 1280, 800
BOX = (700, 300, 13)  # x, y, edge of the checkbox


def scene() -> Image.Image:
    img = Image.new("RGB", (W, H), (240, 240, 240))
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, 1240, 120], fill=(60, 60, 60))
    for i in range(12):
        y = 160 + i * 34
        d.rectangle([60, y, 60 + random.Random(i).randint(300, 900), y + 12], fill=(120, 120, 120))
    d.rectangle([60, 640, 400, 690], outline=(90, 90, 90), width=2)
    return img


def with_checkbox(img: Image.Image, ticked: bool) -> Image.Image:
    img = img.copy()
    d = ImageDraw.Draw(img)
    x, y, box = BOX
    d.rectangle([x, y, x + box, y + box], fill=(255, 255, 255), outline=(70, 70, 70), width=1)
    if ticked:
        m = max(2, box // 5)
        w = max(2, box // 6)
        d.line([x + m, y + box // 2, x + box // 2, y + box - m], fill=(20, 20, 20), width=w)
        d.line([x + box // 2, y + box - m, x + box - m, y + m], fill=(20, 20, 20), width=w)
    return img


def with_caret(img: Image.Image, width_px: int) -> Image.Image:
    img = img.copy()
    d = ImageDraw.Draw(img)
    d.rectangle([120, 652, 120 + width_px - 1, 667], fill=(10, 10, 10))
    return img


def jpeg_roundtrip(img: Image.Image) -> Image.Image:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=70)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def sensor_noise(img: Image.Image, sigma: float = 4.0) -> Image.Image:
    noise = Image.effect_noise((W, H), sigma).convert("RGB")
    return ImageChops.add(img, noise, 1.0, -128)


def gate_after(first: Image.Image) -> ChangeGate:
    g = ChangeGate()
    keep, changed, _ = g.check(first, 0.0)
    assert keep and changed  # the first frame is always kept
    return g


def test_ticked_checkbox_is_a_change():
    g = gate_after(with_checkbox(scene(), ticked=False))
    keep, changed, score = g.check(with_checkbox(scene(), ticked=True), 0.5)
    assert score < 1.5  # the global mean alone misses it: that was the bug
    assert changed and keep


def test_unticked_checkbox_is_not_a_change():
    g = gate_after(with_checkbox(scene(), ticked=False))
    keep, changed, _ = g.check(with_checkbox(scene(), ticked=False), 0.5)
    assert not changed and not keep


def test_blinking_caret_is_not_a_change():
    for width_px in (1, 2):
        g = gate_after(scene())
        keep, changed, _ = g.check(with_caret(scene(), width_px), 0.5)
        assert not changed and not keep, width_px


def test_jpeg_noise_is_not_a_change():
    g = gate_after(scene())
    keep, changed, _ = g.check(jpeg_roundtrip(scene()), 0.5)
    assert not changed and not keep


def test_sensor_noise_is_not_a_change():
    g = gate_after(scene())
    keep, changed, _ = g.check(sensor_noise(scene()), 0.5)
    assert not changed and not keep
