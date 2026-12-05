"""How evenly Haru's frames reach the hub (#438): the diagnostics a live test reads to tell a slow
model from a choppy player. Fakes only; real audio is UNVERIFIED on real hardware."""

import asyncio
import base64
import uuid
from typing import Any

from topcoat_hub.voice_dialogue import FrameClock, LiveDialogue


def test_even_frames_are_neither_late_nor_behind() -> None:
    clock = FrameClock()
    for i in range(5):
        clock.arrived(10 + i * 0.08, 80)
    assert clock.report() == {
        "frame_ms": 80,
        "gap_mean_ms": 80,
        "gap_max_ms": 80,
        "late_frames": 0,
        "lag_max_ms": 0,
    }


def test_a_frame_after_a_stall_is_late_and_the_stream_falls_behind() -> None:
    clock = FrameClock()
    for at in (0.0, 0.08, 0.16, 0.40, 0.41, 0.42):  # a 240 ms stall, then a burst
        clock.arrived(at, 80)
    report = clock.report()
    assert report["late_frames"] == 1  # jitter within the slack does not count, the stall does
    assert report["gap_max_ms"] == 240 and report["gap_mean_ms"] == 84
    assert report["lag_max_ms"] == 160  # 400 ms in, only 240 ms of audio had come


def test_jitter_within_the_slack_is_not_late() -> None:
    clock = FrameClock()
    for at in (0.0, 0.095, 0.17):
        clock.arrived(at, 80)
    assert clock.report()["late_frames"] == 0


def test_one_frame_has_no_gaps() -> None:
    clock = FrameClock()
    clock.arrived(1.0, 133)
    assert clock.report() == {
        "frame_ms": 133,
        "gap_mean_ms": None,
        "gap_max_ms": None,
        "late_frames": 0,
        "lag_max_ms": None,
    }


class Session:
    async def send(self, msg: dict[str, Any]) -> None:
        return None

    def close_stream(self, stream_id: str) -> None:
        return None


def test_the_end_event_says_how_the_frames_came() -> None:
    events: list[dict[str, Any]] = []

    async def nothing(*_: Any) -> None:
        return None

    async def diag(event: dict[str, Any]) -> None:
        events.append(event)

    d = LiveDialogue(
        Session(), "s", 16000, "de", uuid.uuid4(), False, nothing, nothing, nothing, None,  # type: ignore[arg-type]
        diag=diag,
    )  # fmt: skip
    d.model_rate = 24000
    pcm = base64.b64encode(b"\x00\x01" * 1920).decode()  # 80 ms at 24 kHz

    async def go() -> None:
        for seq in range(3):
            d.queue.put_nowait({"type": "dialogue_frame", "body": {"seq": seq, "pcm": pcm}})
        d.queue.put_nowait({"type": "dialogue_end", "body": {}})
        await d._pump()

    asyncio.run(go())
    [end] = [e for e in events if e["event"] == "end"]
    assert end["frames"] == 3 and end["frame_ms"] == 80
    assert end["late_frames"] == 0 and end["gap_max_ms"] is not None
