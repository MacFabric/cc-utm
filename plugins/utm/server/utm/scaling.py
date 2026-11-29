"""Screenshot downscaling and mapping Claude's click coordinates back to capture pixels."""

from __future__ import annotations

from dataclasses import dataclass

MAX_EDGE = 1568


@dataclass(frozen=True)
class Frame:
    capture_w: int
    capture_h: int
    shown_w: int
    shown_h: int

    @property
    def scale(self) -> float:
        return self.shown_w / self.capture_w if self.shown_w != self.capture_w else 1.0


def fit(capture_w: int, capture_h: int, max_edge: int = MAX_EDGE) -> Frame:
    scale = min(1.0, max_edge / max(capture_w, capture_h))
    return Frame(capture_w, capture_h, round(capture_w * scale), round(capture_h * scale))


def to_capture(frame: Frame, x: int, y: int) -> tuple[int, int]:
    if not (0 <= x < frame.shown_w and 0 <= y < frame.shown_h):
        raise ValueError(
            f"({x}, {y}) is outside the screenshot: x must be 0..{frame.shown_w - 1}, "
            f"y must be 0..{frame.shown_h - 1}"
        )
    s = frame.scale
    return min(round(x / s), frame.capture_w - 1), min(round(y / s), frame.capture_h - 1)
