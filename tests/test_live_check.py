"""Live `check` with the offline decider: it cannot judge, so it must not say yes."""

from __future__ import annotations

import asyncio
from io import BytesIO

from PIL import Image

from freefall.config import Config
from freefall.server.session import Session
from freefall.types import Frame


def _jpeg(w: int = 1280, h: int = 831) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), "black").save(buf, "JPEG")
    return buf.getvalue()


def test_check_with_the_offline_decider_cannot_tell():
    async def run():
        cfg = Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture")
        s = Session(cfg)
        s.ring.push(Frame(_jpeg(), 1280, 831, s.clock.now()))
        await s.live_start()
        try:
            out = await s.live.tool_check("Is the task done?")
            # F-08: the offline decider has no judgement here, so check must
            # not report "yes" from an invented 0.5 probability.
            assert out["ok"] is False
            assert "answer" not in out
        finally:
            await s.live_stop()

    asyncio.run(run())
