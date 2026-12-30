"""The notch tile in its three sizes, and the page it opens."""

from __future__ import annotations

import fenn
from ..state import MixerSnapshot
from . import kit, shared


def build_tile(
    snap: MixerSnapshot,
    tile_size: str | None,
    width: float | None = None,
    height: float | None = None,
) -> dict:
    size = tile_size or "large"
    w = width or (44 if size == "small" else 104)
    h = height or {"small": 44, "wide": 36}.get(size, 104)
    if size == "small" or w < 72:
        return _small_tile(snap, min(w, h))
    if size == "wide" or h < 72:
        return _wide_tile(snap, w)
    return _large_tile(snap, w)


def _small_tile(snap: MixerSnapshot, side: float) -> dict:
    """A dial round the level."""
    middle, color = side / 2, shared.master_color(snap)
    radius = middle - 3
    level = 0.0 if snap.master_muted else kit.clamp01(snap.master_volume)
    shapes = [fenn.arc(middle, middle, radius, -140, 140, color=kit.TRACK, width=4)]
    if level > 0.01:
        shapes.append(fenn.arc(middle, middle, radius, -140, -140 + 280 * level, color=color, width=4))
    if snap.master_muted:
        shapes.append(fenn.glyph(middle, middle, "speaker-x", size=18, color=color, fill=True))
    else:
        number = str(round(snap.master_volume * 100))
        shapes.append(fenn.label(middle, middle, number, size=13, color="text", anchor="center", bold=True))
    return fenn.column([fenn.canvas(side, shapes, width=side)], align="center", justify="center")


def _master_canvas(snap: MixerSnapshot, width: float) -> dict:
    """Badge, level and a bar."""
    color = shared.master_color(snap)
    value = kit.percent(snap.master_volume, snap.master_muted)
    text_x = 38
    return fenn.canvas(
        30,
        [
            *kit.badge_shapes(kit.speaker_icon(snap.master_volume, snap.master_muted), color, 30),
            fenn.label(text_x, 10, value, size=17, color="text", bold=True),
            *kit.track(text_x, 24, width - text_x, 4, 0.0 if snap.master_muted else snap.master_volume, color),
        ],
        width=width,
    )


def _wide_tile(snap: MixerSnapshot, width: float) -> dict:
    return fenn.column([_master_canvas(snap, width - 2)], align="center", justify="center")


def _large_tile(snap: MixerSnapshot, width: float) -> dict:
    """Master above a small mixing desk: a coloured fader for each of the first four apps."""
    children = [_master_canvas(snap, width - 2)]
    apps = snap.apps[:4]
    if not apps:
        children.append(fenn.text("It's quiet", size="small", color="dim"))
    else:
        faders = []
        for app in apps:
            level = 0.0 if app.muted else kit.clamp01(app.volume)
            filled = max(8.0, round(34 * level, 1)) if level > 0.005 else 0
            shapes = [fenn.rect(4, 0, 8, 34, fill=kit.TRACK, radius=4)]
            if filled:
                shapes.append(fenn.rect(4, 34 - filled, 8, filled, fill=shared.app_color(app), radius=4))
            faders.append(
                fenn.column(
                    [fenn.canvas(34, shapes, width=16), shared.app_icon(app, 16)],
                    gap=5,
                    align="center",
                    tooltip=f"{app.name}: {kit.percent(app.volume, app.muted)}",
                )
            )
        children.append(fenn.grid(4, faders, gap=4))
    return fenn.column(children, gap=10, justify="center")


def build_page(
    snap: MixerSnapshot, inner_width: float | None = None, inner_height: float | None = None
) -> tuple[dict, list[dict]]:
    """The full mixer, as `(view, actions)`: two columns where they fit."""
    del inner_height
    width = max(260.0, inner_width or 588)
    columns = 2 if width >= 480 else 1
    column_w = (width - 8 * (columns - 1)) / columns
    third = (width - 16) / 3
    tiles = [shared.input_tile, shared.duck_tile, shared.boost_tile]
    children = [
        shared.output_card(snap, width),
        fenn.grid(3, [make(snap, third) for make in tiles], gap=8)
        if columns == 2
        else fenn.column([make(snap, width) for make in tiles], gap=8),
        *shared.input_devices(snap, width),
        *shared.mode_options(snap),
    ]
    if shared.wants_filters(snap):
        search = fenn.text_input(
            "search_query", value=snap.search_query, hint="Find an app", width=min(170, width / 3), live=True
        )
        children.append(fenn.row([*shared.filter_pills(snap), fenn.spacer(), search], gap=6, align="center"))
    if snap.filtered_apps:
        cards = [shared.app_card(app, column_w, snap.max_volume) for app in snap.filtered_apps]
        children.append(fenn.grid(columns, cards, gap=8))
    else:
        children.append(shared.empty_card(snap))
    actions = [
        {"id": "reset_all", "icon": "arrow-counter-clockwise", "tooltip": "Unmute all apps and reset them to 100%"},
        {"id": "sound_settings", "icon": "gear-six", "tooltip": "Windows sound settings"},
    ]
    return fenn.column(children, gap=8, scroll=True, id="page_scroll"), actions
