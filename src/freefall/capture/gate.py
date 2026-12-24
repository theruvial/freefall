"""Pure-Pillow image helpers: downscale, JPEG encode and change gating."""

from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageStat

THUMB = (96, 60)

# The local (tile) pass, F-26. The global mean over the 96x60 thumbnail needs
# ~0.6% of the screen at full contrast, so a ticked checkbox (mean ~0.01)
# reads as "nothing changed" and the brain may click it again and untick it.
# The tile pass compares a larger thumbnail in 24px tiles and calls it a
# change when one tile holds at least TILE_MIN_HOT pixels differing by more
# than TILE_HOT_LEVEL gray levels, spread over at least TILE_MIN_SPAN rows
# AND columns. The span rule is what keeps a blinking caret out: a caret is a
# strong change too, but only 1-2 columns wide. Thresholds measured on
# synthetic 1280x800 frames (tests/test_capture_gate_tiles.py): a 13px
# checkbox tick gives a best tile of 8 hot pixels over 4 rows x 4 columns; a
# 2px caret gives 6 hot pixels over 6 rows x 1 column; a JPEG round-trip and
# sigma-4 sensor noise give no hot pixels at all. Tiles are evaluated on two
# grids (offset 0 and half a tile) so a small change straddling a tile edge
# still lands mostly inside one tile. The frames feeding this gate come from
# the local grabbers, which do not draw the pointer into the image.
TILE_THUMB = (384, 240)
TILE_SIZE = 24
TILE_HOT_LEVEL = 32
TILE_MIN_HOT = 4
TILE_MIN_SPAN = 3


def fit_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    """Size with the long edge capped at max_edge, aspect kept, never upscaled."""
    long_edge = max(width, height)
    if long_edge <= max_edge:
        return width, height
    s = max_edge / long_edge
    return max(1, round(width * s)), max(1, round(height * s))


def downscale(img: Image.Image, max_edge: int) -> Image.Image:
    size = fit_size(img.width, img.height, max_edge)
    if size == img.size:
        return img
    return img.resize(size, Image.Resampling.BILINEAR)


def encode_jpeg(img: Image.Image, quality: int = 70) -> bytes:
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def thumbnail(img: Image.Image) -> Image.Image:
    return img.convert("L").resize(THUMB, Image.Resampling.BILINEAR)


def tile_thumbnail(img: Image.Image) -> Image.Image:
    return img.convert("L").resize(TILE_THUMB, Image.Resampling.BILINEAR)


def local_change(a: Image.Image | None, b: Image.Image) -> bool:
    """True when a small area changed strongly between two tile thumbnails
    (see the TILE_* constants). None -> True, like `diff_score`."""
    if a is None:
        return True
    diff = ImageChops.difference(a, b)
    if diff.getextrema()[1] <= TILE_HOT_LEVEL:
        return False  # nothing anywhere is strongly different: noise at most
    w = diff.width
    tiles: dict[tuple[int, int, int], list] = {}
    for i, v in enumerate(diff.tobytes()):
        if v <= TILE_HOT_LEVEL:
            continue
        y, x = divmod(i, w)
        for origin in (0, TILE_SIZE // 2):
            key = (origin, (x - origin) // TILE_SIZE, (y - origin) // TILE_SIZE)
            entry = tiles.get(key)
            if entry is None:
                entry = tiles[key] = [0, set(), set()]
            entry[0] += 1
            entry[1].add(y)
            entry[2].add(x)
            if entry[0] >= TILE_MIN_HOT and len(entry[1]) >= TILE_MIN_SPAN and len(entry[2]) >= TILE_MIN_SPAN:
                return True
    return False


def diff_score(a: Image.Image | None, b: Image.Image) -> float:
    """Mean absolute difference of two gray thumbnails, 0..255. None -> 255."""
    if a is None:
        return 255.0
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


class ChangeGate:
    """Keep a frame when it differs enough from the last kept frame, or when
    `heartbeat_s` has passed so the model never works from a stale view.
    "Differs enough" is the global mean over the small thumbnail, or the
    tile pass (`local_change`) for a small strong change the mean dilutes."""

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0):
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self.last_thumb: Image.Image | None = None
        self.last_tile_thumb: Image.Image | None = None
        self.last_kept_t: float | None = None

    def check(self, img: Image.Image, t: float) -> tuple[bool, bool, float]:
        """Return (keep, changed, score). Score stays the global mean."""
        th = thumbnail(img)
        score = diff_score(self.last_thumb, th)
        changed = score >= self.threshold
        tile_thumb = None
        if not changed:
            tile_thumb = tile_thumbnail(img)
            changed = local_change(self.last_tile_thumb, tile_thumb)
        heartbeat = self.last_kept_t is None or (t - self.last_kept_t) >= self.heartbeat_s
        keep = changed or heartbeat
        if keep:
            self.last_thumb = th
            self.last_tile_thumb = tile_thumb if tile_thumb is not None else tile_thumbnail(img)
            self.last_kept_t = t
        return keep, changed, score
