"""The taskbar item, its hover preview and its popup."""

from __future__ import annotations

import fenn
from ..state import MAX_BAR_PINS, AppChannel, MixerSnapshot
from . import kit, shared

_PREVIEW_APPS = 6


def build_bar(snap: MixerSnapshot) -> dict:
    """Master, then the pinned apps with their real icons."""
    item = {"tooltip": _bar_tooltip(snap), "menu": _bar_menu(snap)}
    color = kit.TEAL if snap.duck_enabled and not snap.master_muted else shared.master_color(snap)
    icon = kit.speaker_icon(snap.master_volume, snap.master_muted)
    value = kit.percent(snap.master_volume, snap.master_muted)
    pinned = snap.pinned_apps[:MAX_BAR_PINS]
    if not pinned:
        level = 0.0 if snap.master_muted else kit.clamp01(snap.master_volume)
        return {"segments": [fenn.segment(value, icon=icon, color=color, level=level, fill=True)], **item}

    # Icons need a view of their own. All bars share one canvas, which keeps them on one line.
    slot, gap = 60, 8
    cells = [_bar_cell(fenn.icon(icon, size=17, color=color, fill=True), value, "text")]
    bars = kit.track(0, 0, slot - 6, 3, 0.0 if snap.master_muted else snap.master_volume, color)
    for i, app in enumerate(pinned, start=1):
        text = "–" if app.offline else kit.percent(app.volume, app.muted)
        cells.append(_bar_cell(shared.app_icon(app, 17), text, "dim" if app.offline else "text"))
        level = 0.0 if app.offline or app.muted else app.volume
        bars += kit.track(i * (slot + gap), 0, slot - 6, 3, level, shared.app_color(app))
    width = len(cells) * (slot + gap) - gap
    view = fenn.column(
        [fenn.grid(len(cells), cells, gap=gap), fenn.canvas(3, bars, width=width)], gap=4, justify="center"
    )
    return {"view": view, "width": width, **item}


def _bar_cell(icon: dict, text: str, color: str) -> dict:
    return fenn.row([icon, fenn.text(text, color=color, bold=True)], gap=5, align="center")


def _bar_tooltip(snap: MixerSnapshot) -> str:
    level = kit.percent(snap.master_volume, snap.master_muted)
    return f"{snap.device_name}: {level} · {shared.playing_text(snap)} · Scroll to change"


def _bar_menu(snap: MixerSnapshot) -> list[dict]:
    return [
        fenn.menu_item(
            "mute:master",
            "Unmute" if snap.master_muted else "Mute",
            "speaker-high" if snap.master_muted else "speaker-x",
        ),
        fenn.menu_item("menu:output", "Change output", "headphones"),
        fenn.menu_item("menu:input", "Change microphone", "microphone"),
        fenn.menu_item("duck_toggle", "Stop ducking" if snap.duck_enabled else "Duck others", "ear"),
        fenn.menu_item(
            "boost_toggle", "Turn boost off" if snap.boost_enabled else "Turn boost on", "rocket-launch"
        ),
        fenn.menu_item("unmute_all", "Unmute all apps", "speaker-high"),
        fenn.menu_item("reset_all", "Reset all apps to 100%", "arrow-counter-clockwise"),
        fenn.menu_item("open_page", "Open full mixer", "faders-horizontal"),
        fenn.menu_item("sound_settings", "Windows sound settings", "gear-six"),
    ]


def build_preview(snap: MixerSnapshot, inner_width: float | None = None) -> dict:
    """The card shown on hover: Master, then one line per app."""
    width = max(180.0, inner_width or 276)
    color = shared.master_color(snap)
    rows = [
        _preview_line(
            kit.badge(kit.speaker_icon(snap.master_volume, snap.master_muted), color, 26),
            snap.device_name, snap.master_volume, snap.master_muted, snap.master_peak, color, width,
        )
    ]
    for app in snap.apps[:_PREVIEW_APPS]:
        rows.append(_preview_app(app, width))
    more = len(snap.apps) - _PREVIEW_APPS
    if more > 0:
        rows.append(fenn.text(f"and {more} more", size="small", color="dim"))
    return fenn.column(rows, gap=9)


def _preview_app(app: AppChannel, width: float) -> dict:
    return _preview_line(
        shared.app_icon(app, 26), app.name, app.volume, app.muted, app.peak, shared.app_color(app), width
    )


def _preview_line(
    icon: dict, name: str, volume: float, muted: bool, peak: float, color: str, width: float
) -> dict:
    w = width - 26 - 14
    value = kit.percent(volume, muted)
    right = w - kit.text_width(value, 13)
    bars = [] if muted else kit.level_bars(right - 26, 9, peak, color, 12)
    name_w = right - (34 if bars else 10)
    shapes = [
        fenn.label(0, 9, kit.fit(name, name_w, 13), size=13, color="text", bold=True),
        *bars,
        fenn.label(w, 9, value, size=13, color=color, anchor="end", bold=True),
        *kit.track(0, 21, w, 4, 0.0 if muted else volume, color),
    ]
    return fenn.row([icon, fenn.canvas(26, shapes, width=w), fenn.spacer()], gap=10, align="center")


def build_popup(snap: MixerSnapshot, inner_width: float | None = None) -> tuple[dict, str, list[dict]]:
    """The panel shown on click, as `(view, title, actions)`."""
    width = max(240.0, inner_width or 392)
    half = (width - 8) / 2
    children = [
        shared.output_card(snap, width),
        shared.input_tile(snap, width),
        *shared.input_devices(snap, width),
        fenn.grid(2, [shared.duck_tile(snap, half), shared.boost_tile(snap, half)], gap=8),
        *shared.mode_options(snap),
    ]
    if shared.wants_filters(snap):
        children.append(fenn.row([*shared.filter_pills(snap), fenn.spacer()], gap=6, align="center"))
    children += [shared.app_card(app, width, snap.max_volume) for app in snap.filtered_apps]
    if not snap.filtered_apps:
        children.append(shared.empty_card(snap))
    actions = [
        {"id": "sound_settings", "icon": "gear-six", "tooltip": "Windows sound settings"},
        {"id": "open_page", "icon": "arrows-out", "tooltip": "Open the full mixer in the notch"},
    ]
    return fenn.column(children, gap=8, scroll=True, id="popup_scroll"), "Volume Mixer", actions
