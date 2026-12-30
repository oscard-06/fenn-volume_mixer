"""The look shared by every surface: colours, badges, tiles, pills and level bars.

Colours are fixed rather than Fenn's accent, which can be too dark to read. Clickable pieces are
canvases with an id because Fenn's own buttons cannot be coloured.
"""

from __future__ import annotations

import fenn


PINK = "#FF5CA8"
CORAL = "#FF7A59"
YELLOW = "#F5B83D"
TEAL = "#2BC4C4"
BLUE = "#4DA3FF"
PURPLE = "#A66BFF"
RED = "#FF5F57"
GREY = "#8A8799"

SURFACE = "#8A879926"  # a quiet fill that shows on light and dark glass alike
TRACK = "#8A879940"

ICON_BUTTON = 28
TILE_HEIGHT = 50
PILL_HEIGHT = 26

_BAR_SHAPE = (0.6, 1.0, 0.75, 0.45)


def clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def fit(text: str, width: float, size: float = 14) -> str:
    """Cuts `text` to `width` points: Fenn does not shorten text on a canvas."""
    limit = max(1, int(width / (size * 0.52)))
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def text_width(text: str, size: float) -> float:
    return len(text) * size * 0.58


def percent(volume: float, muted: bool) -> str:
    return "Muted" if muted else f"{round(max(0.0, volume) * 100)}%"


def speaker_icon(volume: float, muted: bool) -> str:
    if muted:
        return "speaker-x"
    if volume <= 0.01:
        return "speaker-none"
    return "speaker-low" if volume < 0.5 else "speaker-high"


def badge_shapes(icon: str, color: str, size: float, x: float = 0, y: float = 0) -> list[dict]:
    """A white icon on a coloured tile, lit from above."""
    radius = size * 0.28
    return [
        fenn.rect(x, y, size, size, fill=color, radius=radius),
        fenn.rect(x, y, size, size / 2, fill="#FFFFFF1F", radius=radius),
        fenn.glyph(x + size / 2, y + size / 2, icon, size=size * 0.6, color="white", fill=True),
    ]


def badge(icon: str, color: str, size: float = 30) -> dict:
    return fenn.canvas(size, badge_shapes(icon, color, size), width=size)


def icon_button(id: str, icon: str, tooltip: str, color: str | None = None) -> dict:
    """A small button; with `color` it is lit, meaning on."""
    size = ICON_BUTTON
    shapes = (
        badge_shapes(icon, color, size)
        if color
        else [
            fenn.rect(0, 0, size, size, fill=SURFACE, radius=size * 0.28),
            fenn.glyph(size / 2, size / 2, icon, size=size * 0.57, color="text"),
        ]
    )
    return fenn.canvas(size, shapes, width=size, id=id, tooltip=tooltip)


def tile(
    id: str,
    icon: str,
    color: str,
    title: str,
    subtitle: str,
    width: float,
    tooltip: str,
    lit: bool = True,
    trailing: str | None = None,
) -> dict:
    """A quick-settings tile: click anywhere on it. Lit tiles take their colour, others are grey."""
    h, pad, size = TILE_HEIGHT, 10, 30
    text_x = pad + size + 9
    room = width - text_x - (30 if trailing else 8)
    shapes = [
        fenn.rect(0, 0, width, h, fill=color + "38" if lit else SURFACE, radius=13),
        *badge_shapes(icon, color if lit else GREY, size, pad, (h - size) / 2),
        fenn.label(text_x, 17, fit(title, room), size=14, color="text", bold=True),
        fenn.label(text_x, 34, fit(subtitle, room, 12), size=12, color="dim"),
    ]
    if trailing:
        shapes.append(fenn.glyph(width - 18, h / 2, trailing, size=14, color="dim"))
    return fenn.canvas(h, shapes, width=width, id=id, tooltip=tooltip)


def pill(id: str, text: str, color: str, selected: bool, tooltip: str | None = None) -> dict:
    width = round(text_width(text, 12.5) + 20)
    return fenn.canvas(
        PILL_HEIGHT,
        [
            fenn.rect(0, 0, width, PILL_HEIGHT, fill=color if selected else SURFACE, radius=PILL_HEIGHT / 2),
            fenn.label(
                width / 2,
                PILL_HEIGHT / 2,
                text,
                size=12.5,
                color="white" if selected else "text",
                anchor="center",
                bold=selected,
            ),
        ],
        width=width,
        id=id,
        tooltip=tooltip,
    )


def pills(prefix: str, options: list[tuple[str, str]], selected: str, color: str) -> list[dict]:
    """One pill per `(value, text)`, with ids like `duck:50`."""
    return [pill(f"{prefix}:{value}", text, color, value == selected) for value, text in options]


def level_bars(x: float, y: float, peak: float, color: str, height: float = 14) -> list[dict]:
    """Four little bars that dance with the sound; nothing while it is silent."""
    if peak <= 0:
        return []
    shapes = []
    for i, share in enumerate(_BAR_SHAPE):
        h = max(3.0, round(height * share * min(1.0, 0.25 + peak), 1))
        shapes.append(fenn.rect(x + i * 5, y - h / 2, 3, h, fill=color, radius=1.5))
    return shapes


def track(x: float, y: float, width: float, height: float, level: float, color: str) -> list[dict]:
    """A level from 0 to 1 as a filled line."""
    shapes = [fenn.rect(x, y, width, height, fill=TRACK, radius=height / 2)]
    if level > 0.005:
        shapes.append(fenn.rect(x, y, max(height, round(width * clamp01(level), 1)), height, fill=color, radius=height / 2))
    return shapes
