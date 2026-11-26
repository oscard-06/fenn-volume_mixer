"""Responsive Fenn UI view builders for Notch tiles, Notch page, Taskbar bar, preview, and popup.

All Phosphor icon names are validated against Fenn's built-in icon list (`references/icons.txt`),
real `.exe` PNG icons are rendered via `fenn.image` with automatic rounded clipping, and every
panel scales cleanly from reported `layout` dimensions.
"""

from __future__ import annotations

import fenn
from .state import AppChannel, DUCK_PRESETS, FILTER_MODES, MAX_BAR_PINS, MixerSnapshot


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _pct_text(volume: float, muted: bool) -> str:
    if muted:
        return "Mute"
    return f"{round(_clamp01(volume) * 100)}%"


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def _speaker_icon(volume: float, muted: bool) -> str:
    if muted:
        return "speaker-x"
    if volume <= 0.01:
        return "speaker-none"
    if volume < 0.50:
        return "speaker-low"
    return "speaker-high"


def _tone_color(muted: bool, ducked: bool, peak: float) -> str:
    if muted:
        return "red"
    if ducked:
        return "orange"
    if peak > 0.015:
        return "green"
    return "accent"


def _peak_color(peak: float, muted: bool) -> str:
    if muted:
        return "red"
    if peak >= 0.88:
        return "red"
    if peak >= 0.68:
        return "yellow"
    return "green"


def _volume_pct_color(volume: float, muted: bool, ducked: bool = False, playing: bool = False) -> str:
    if muted:
        return "red"
    if ducked:
        return "orange"
    if round(_clamp01(volume) * 100) >= 99:
        return "accent"
    if playing:
        return "green"
    if volume <= 0.01:
        return "dim"
    return "text"


def _app_icon_node(app: AppChannel, size: int, rounding: int = 5):
    """Renders the extracted `.exe` PNG icon, or falls back to a matching Phosphor glyph."""
    if app.icon_path:
        return fenn.image(path=app.icon_path, width=size, height=size, rounding=rounding)
    color = "dim" if app.offline else ("red" if app.muted else ("orange" if app.ducked else "accent"))
    icon_name = "speaker-slash" if app.muted else app.fallback_icon
    return fenn.icon(icon_name, size=size, color=color)


def _vu_canvas(
    width: int,
    height: int,
    volume: float,
    peak: float,
    muted: bool,
    ducked: bool = False,
):
    """Draws a tactile volume track + overlaid live green/amber VU peak bar."""
    w = max(40, int(width))
    h = max(4, int(height))
    radius = max(2, h // 2)
    vol_w = 0 if muted else round(_clamp01(volume) * w)
    peak_w = 0 if muted else round(_clamp01(peak) * w)

    shapes = [fenn.rect(0, 0, w, h, fill="#FFFFFF18", radius=radius)]
    if vol_w >= 3:
        vol_fill = "#EF444466" if muted else ("#F9731680" if ducked else "#FFFFFF3A")
        shapes.append(fenn.rect(0, 0, vol_w, h, fill=vol_fill, radius=radius))
    if peak_w >= 2:
        shapes.append(
            fenn.rect(0, 0, peak_w, h, fill=_peak_color(peak, muted), radius=radius)
        )
    return fenn.canvas(height=h, width=w, shapes=shapes)


def _status_subtitle(app: AppChannel) -> str:
    if app.offline:
        slot = f" #{app.pin_index}" if app.pin_index else ""
        return f"Pinned{slot} · Waiting for audio"
    tags: list[str] = []
    if app.muted:
        tags.append("Muted")
    elif app.playing:
        tags.append("Playing")
    if app.ducked:
        tags.append("Ducked")
    if app.pinned:
        tags.append(f"Pinned #{app.pin_index}" if app.pin_index else "Pinned")
    if not tags:
        return app.exe_name
    return " · ".join(tags)


def _status_color(app: AppChannel) -> str:
    if app.offline:
        return "dim"
    if app.muted:
        return "red"
    if app.ducked:
        return "orange"
    if app.playing:
        return "green"
    if app.pinned:
        return "accent"
    return "dim"


def _empty_copy(snap: MixerSnapshot) -> tuple[str, str, str]:
    if snap.search_query:
        return (
            "magnifying-glass",
            "No apps match your search",
            f'No active audio streams matched "{_truncate(snap.search_query.strip(), 22)}".',
        )
    if snap.filter_mode == "Pinned":
        return (
            "push-pin",
            "No pinned apps yet",
            "Pin up to 3 apps to anchor them on your taskbar and exempt them from Duck Others.",
        )
    if snap.filter_mode == "Playing":
        return (
            "speaker-none",
            "Nothing playing right now",
            "Start audio in any app to see live peak meters here.",
        )
    if snap.filter_mode == "Muted":
        return (
            "speaker-high",
            "No muted apps",
            "All active audio applications are currently unmuted.",
        )
    return (
        "speaker-none",
        "No active audio apps",
        "Play audio in any app to control its volume and peak meter here.",
    )


def _pin_tooltip(app: AppChannel) -> str:
    if app.pinned:
        if app.pin_index and app.pin_index <= MAX_BAR_PINS:
            return f"Pinned on taskbar (#{app.pin_index} of {MAX_BAR_PINS}) — click to unpin"
        return "Exempt from Duck Others (top 3 pins show on taskbar) — click to unpin"
    return f"Pin to taskbar (up to {MAX_BAR_PINS} slots) & exempt from Duck Others"


# Notch tile -------------------------------------------------------------------

def build_tile(
    snap: MixerSnapshot,
    tile_size: str | None,
    width: float | None = None,
    height: float | None = None,
):
    """Builds a responsive Notch tile for `small`, `wide`, and `large` layouts."""
    size = tile_size or "large"
    w = int(width or {"small": 44, "wide": 104, "large": 104}.get(size, 104))
    h = int(height or {"small": 44, "wide": 36, "large": 104}.get(size, 104))

    if size == "small" or w < 72:
        return _small_tile(snap, min(w, h))
    if size == "wide" or h < 72:
        return _wide_tile(snap, w)
    return _large_tile(snap, w)


def _small_tile(snap: MixerSnapshot, side: int):
    box = max(32, min(42, side - 2))
    cx = cy = box / 2.0
    r = max(12.0, box / 2.0 - 4.0)
    track_col = "#EF444455" if snap.master_muted else "#FFFFFF22"
    arc_col = "red" if snap.master_muted else _tone_color(False, snap.duck_enabled, snap.master_peak)
    sweep_end = 210 + (300 * (0.0 if snap.master_muted else _clamp01(snap.master_volume)))

    shapes = [fenn.arc(cx, cy, r, 210, 510, color=track_col, width=3.5)]
    if snap.master_volume > 0.01 or snap.master_muted:
        shapes.append(
            fenn.arc(
                cx,
                cy,
                r,
                210,
                max(216, sweep_end if not snap.master_muted else 510),
                color=arc_col,
                width=3.5,
            )
        )
    center_text = "MUTE" if snap.master_muted else f"{round(snap.master_volume * 100)}"
    shapes.append(
        fenn.label(
            cx,
            cy - 1,
            center_text,
            size=9 if snap.master_muted else 11,
            color="red" if snap.master_muted else "text",
            anchor="center",
            bold=True,
        )
    )
    if snap.active_count > 0:
        shapes.append(fenn.circle(cx, box - 3, 2.2, fill="green"))

    return fenn.column([fenn.canvas(height=box, width=box, shapes=shapes)], align="center", justify="center")


def _wide_tile(snap: MixerSnapshot, width: int):
    focus_app = next((a for a in snap.apps if a.playing or a.pinned), None)
    bar_w = max(48, width - 12)

    if focus_app is not None:
        left_node = _app_icon_node(focus_app, size=14, rounding=4)
        headline = _truncate(focus_app.name, 8)
        pct = _pct_text(focus_app.volume, focus_app.muted)
        vu = _vu_canvas(
            bar_w,
            4,
            focus_app.volume,
            focus_app.peak,
            focus_app.muted,
            focus_app.ducked,
        )
        pct_color = _volume_pct_color(focus_app.volume, focus_app.muted, focus_app.ducked, focus_app.playing)
    else:
        left_node = fenn.icon(
            _speaker_icon(snap.master_volume, snap.master_muted),
            size=14,
            color="red" if snap.master_muted else "accent",
        )
        headline = "Master"
        pct = _pct_text(snap.master_volume, snap.master_muted)
        vu = _vu_canvas(bar_w, 4, snap.master_volume, snap.master_peak, snap.master_muted)
        pct_color = _volume_pct_color(snap.master_volume, snap.master_muted)

    return fenn.column(
        [
            fenn.row(
                [
                    left_node,
                    fenn.text(headline, size="small", bold=True),
                    fenn.spacer(),
                    fenn.text(pct, size="small", color=pct_color, mono=True, bold=True),
                ],
                gap=4,
                align="center",
            ),
            vu,
        ],
        gap=3,
        justify="center",
    )


def _large_tile(snap: MixerSnapshot, width: int):
    bar_w = max(60, width - 16)
    rows = [
        fenn.row(
            [
                fenn.icon(
                    _speaker_icon(snap.master_volume, snap.master_muted),
                    size=13,
                    color="red" if snap.master_muted else "accent",
                ),
                fenn.text("Master", size="small", bold=True),
                fenn.spacer(),
                fenn.text(
                    _pct_text(snap.master_volume, snap.master_muted),
                    size="small",
                    color=_volume_pct_color(snap.master_volume, snap.master_muted),
                    mono=True,
                    bold=True,
                ),
            ],
            gap=4,
            align="center",
        ),
        _vu_canvas(bar_w, 4, snap.master_volume, snap.master_peak, snap.master_muted),
        fenn.divider(),
    ]

    featured = snap.apps[:2]
    if not featured:
        rows.append(fenn.text("No active audio", size="small", color="dim"))
    else:
        for app in featured:
            rows.append(
                fenn.row(
                    [
                        _app_icon_node(app, size=14, rounding=4),
                        fenn.text(_truncate(app.name, 9), size="small"),
                        fenn.spacer(),
                        fenn.text(
                            _pct_text(app.volume, app.muted),
                            size="small",
                            color=_volume_pct_color(app.volume, app.muted, app.ducked, app.playing),
                            mono=True,
                        ),
                    ],
                    gap=4,
                    align="center",
                )
            )
            rows.append(_vu_canvas(bar_w, 3, app.volume, app.peak, app.muted, app.ducked))
    return fenn.column(rows, gap=2)


# Taskbar item, hover preview, and click popup ---------------------------------

def build_bar(snap: MixerSnapshot) -> dict:
    """Builds the Taskbar item (real app icons via custom `view` when pinned, else native segments)."""
    master_color = "red" if snap.master_muted else (
        "teal" if snap.duck_enabled else ("green" if snap.master_peak > 0.015 else "accent")
    )
    master_pct = _pct_text(snap.master_volume, snap.master_muted)
    duck_note = f" · Duck -{snap.duck_percent}%" if snap.duck_enabled else ""
    pin_summary = ""
    if snap.pinned_apps:
        pins = ", ".join(
            f"{a.name} ({'standby' if a.offline else _pct_text(a.volume, a.muted)})"
            for a in snap.pinned_apps[:MAX_BAR_PINS]
        )
        pin_summary = f" · Pinned: {pins}"
    tooltip = (
        f"Volume Mixer — {snap.device_name}: {master_pct}{duck_note} · "
        f"{snap.active_count} active{pin_summary} · Scroll to adjust"
    )

    menu = [
        fenn.menu_item(
            "menu:mute_master",
            "Unmute Master" if snap.master_muted else "Mute Master",
            icon="speaker-high" if snap.master_muted else "speaker-x",
        ),
        fenn.menu_item(
            "menu:duck_toggle",
            f"Disable Duck Others" if snap.duck_enabled else f"Duck Others (-{snap.duck_percent}%)",
            icon="ear" if snap.duck_enabled else "waveform",
        ),
        fenn.menu_item("menu:unmute_all", "Unmute All Apps", icon="speaker-high"),
        fenn.menu_item("menu:open_page", "Open Full Mixer", icon="sliders-horizontal"),
        fenn.menu_item("menu:sound_settings", "Windows Sound Settings", icon="gear"),
        fenn.menu_item("menu:reset_all", "Reset All Apps to 100%", icon="arrow-counter-clockwise"),
    ]

    pinned = snap.pinned_apps[:MAX_BAR_PINS]
    if not pinned:
        segments = [
            fenn.segment(
                text=master_pct,
                icon=_speaker_icon(snap.master_volume, snap.master_muted),
                badge="D" if snap.duck_enabled else None,
                color=master_color,
                level=0.0 if snap.master_muted else _clamp01(snap.master_volume),
                dim=snap.master_muted,
            )
        ]
        return {"segments": segments, "tooltip": tooltip, "menu": menu}

    # Place flat icon+label rows in an equal-column `grid` (zero nested columns inside `row`,
    # avoiding staircase baseline drift) and paint all level bars cleanly on one aligned `canvas`.
    n_slots = 1 + len(pinned)
    gap = 8
    col_w = 68 if snap.duck_enabled else 56
    total_w = n_slots * col_w + (n_slots - 1) * gap

    master_label = f"{master_pct} D" if snap.duck_enabled else master_pct
    cells = [
        fenn.row(
            [
                fenn.icon(
                    _speaker_icon(snap.master_volume, snap.master_muted),
                    size=15,
                    color=master_color,
                ),
                fenn.text(
                    master_label,
                    size="body",
                    color="teal" if (snap.duck_enabled and not snap.master_muted) else (
                        "red" if snap.master_muted else "text"
                    ),
                    bold=True,
                ),
            ],
            gap=4,
            align="center",
        )
    ]

    slot_specs: list[tuple[float, bool, str, bool]] = [
        (snap.master_volume, snap.master_muted, master_color, False)
    ]

    for app in pinned:
        app_label = "—" if app.offline else _pct_text(app.volume, app.muted)
        app_color = "dim" if app.offline else _tone_color(app.muted, app.ducked, app.peak)
        text_color = "dim" if app.offline else ("red" if app.muted else "text")
        icon_node = (
            fenn.image(path=app.icon_path, width=16, height=16, rounding=4)
            if app.icon_path
            else fenn.icon("speaker-slash" if app.muted else app.fallback_icon, size=15, color=app_color)
        )
        cells.append(
            fenn.row(
                [
                    icon_node,
                    fenn.text(app_label, size="body", color=text_color, bold=not app.offline),
                ],
                gap=4,
                align="center",
            )
        )
        slot_specs.append((app.volume, app.muted, app_color, app.offline))

    bar_shapes = []
    bar_track_w = col_w - 6
    for idx, (vol, muted, color, offline) in enumerate(slot_specs):
        bx = idx * (col_w + gap)
        bar_shapes.append(fenn.rect(bx, 0, bar_track_w, 3, fill="#FFFFFF1E", radius=1.5))
        if not offline and not muted:
            fill_w = round(_clamp01(vol) * bar_track_w)
            if fill_w >= 3:
                bar_shapes.append(fenn.rect(bx, 0, fill_w, 3, fill=color, radius=1.5))
        elif muted and not offline:
            bar_shapes.append(fenn.rect(bx, 0, 6, 3, fill="red", radius=1.5))

    bar_view = fenn.column(
        [
            fenn.grid(n_slots, cells, gap=gap),
            fenn.canvas(height=3, width=total_w, shapes=bar_shapes),
        ],
        gap=4,
        justify="center",
    )
    return {"view": bar_view, "width": total_w, "tooltip": tooltip, "menu": menu}


def build_preview(snap: MixerSnapshot, inner_width: float | None = None):
    """Builds the glass hover preview showing live output + per-app real icons & VU peaks."""
    w = max(180, int(inner_width or 276))
    rows = [
        fenn.row(
            [
                fenn.icon(
                    _speaker_icon(snap.master_volume, snap.master_muted),
                    size=16,
                    color="red" if snap.master_muted else "accent",
                ),
                fenn.column(
                    [
                        fenn.text(_truncate(snap.device_name, 26), size="body", bold=True),
                        fenn.text(
                            f"Ducking -{snap.duck_percent}% active"
                            if snap.duck_enabled
                            else f"{snap.active_count} playing · {len(snap.apps)} sessions",
                            size="small",
                            color="teal" if snap.duck_enabled else "dim",
                        ),
                    ],
                    gap=1,
                ),
                fenn.spacer(),
                fenn.text(
                    _pct_text(snap.master_volume, snap.master_muted),
                    size="title",
                    color=_volume_pct_color(snap.master_volume, snap.master_muted),
                    mono=True,
                    bold=True,
                ),
            ],
            gap=8,
            align="center",
        ),
        _vu_canvas(w, 6, snap.master_volume, snap.master_peak, snap.master_muted),
        fenn.divider(),
    ]

    preview_apps = snap.apps[:6]
    if not preview_apps:
        rows.append(fenn.text("No app audio sessions active right now.", size="small", color="dim"))
    else:
        for app in preview_apps:
            rows.append(
                fenn.row(
                    [
                        _app_icon_node(app, size=18, rounding=5),
                        fenn.text(_truncate(app.name, 22), size="small", bold=app.playing),
                        fenn.spacer(),
                        fenn.text(
                            _pct_text(app.volume, app.muted),
                            size="small",
                            color=_volume_pct_color(app.volume, app.muted, app.ducked, app.playing),
                            mono=True,
                        ),
                    ],
                    gap=6,
                    align="center",
                )
            )
            rows.append(_vu_canvas(w, 4, app.volume, app.peak, app.muted, app.ducked))

    extra = len(snap.apps) - len(preview_apps)
    footer = (
        f"+{extra} more app{'s' if extra != 1 else ''} · Click to mix"
        if extra > 0
        else "Scroll wheel adjusts Master · Middle-click mutes"
    )
    rows.append(fenn.text(footer, size="small", color="dim"))
    return fenn.column(rows, gap=7)


def _master_card(snap: MixerSnapshot, card_inner_w: int):
    slider_w = max(140, card_inner_w - 46)
    sub = (
        "Muted"
        if snap.master_muted
        else f"{snap.active_count} playing · {len(snap.apps)} active stream{'s' if len(snap.apps) != 1 else ''}"
    )
    return fenn.card(
        [
            fenn.row(
                [
                    fenn.icon(
                        _speaker_icon(snap.master_volume, snap.master_muted),
                        size=16,
                        color="red" if snap.master_muted else "accent",
                    ),
                    fenn.column(
                        [
                            fenn.text(_truncate(snap.device_name, 30), size="body", bold=True),
                            fenn.text(
                                sub,
                                size="small",
                                color="red" if snap.master_muted else "dim",
                            ),
                        ],
                        gap=1,
                    ),
                    fenn.spacer(),
                    fenn.text(
                        _pct_text(snap.master_volume, snap.master_muted),
                        size="title",
                        color=_volume_pct_color(snap.master_volume, snap.master_muted),
                        mono=True,
                        bold=True,
                    ),
                ],
                gap=8,
                align="center",
            ),
            fenn.row(
                [
                    fenn.button(
                        "mute:master",
                        icon=_speaker_icon(snap.master_volume, snap.master_muted),
                        primary=snap.master_muted,
                        tooltip="Toggle master mute",
                    ),
                    fenn.slider(
                        "vol:master",
                        value=snap.master_slider_value,
                        min=0.0,
                        max=1.0,
                        step=0.01,
                        width=slider_w,
                        tooltip="Master output volume",
                    ),
                ],
                gap=8,
                align="center",
            ),
            _vu_canvas(card_inner_w, 5, snap.master_volume, snap.master_peak, snap.master_muted),
        ],
        padding=10,
        gap=6,
    )


def _app_card(app: AppChannel, card_inner_w: int, icon_px: int = 24, name_limit: int = 24):
    key = app.key
    if app.offline:
        return fenn.card(
            [
                fenn.row(
                    [
                        _app_icon_node(app, size=icon_px, rounding=6),
                        fenn.column(
                            [
                                fenn.text(_truncate(app.name, name_limit), size="body", bold=True, color="dim"),
                                fenn.text(_status_subtitle(app), size="small", color="dim"),
                            ],
                            gap=1,
                        ),
                        fenn.spacer(),
                        fenn.button(
                            f"pin:{key}",
                            icon="push-pin",
                            primary=True,
                            tooltip=_pin_tooltip(app),
                        ),
                    ],
                    gap=7,
                    align="center",
                )
            ],
            padding=9,
        )

    pct = _pct_text(app.volume, app.muted)
    pct_color = _volume_pct_color(app.volume, app.muted, app.ducked, app.playing)

    return fenn.card(
        [
            fenn.row(
                [
                    _app_icon_node(app, size=icon_px, rounding=6),
                    fenn.column(
                        [
                            fenn.text(_truncate(app.name, name_limit), size="body", bold=True),
                            fenn.text(
                                _status_subtitle(app),
                                size="small",
                                color=_status_color(app),
                            ),
                        ],
                        gap=1,
                    ),
                    fenn.spacer(),
                    fenn.text(pct, size="body", color=pct_color, mono=True, bold=True),
                    fenn.button(
                        f"pin:{key}",
                        icon="push-pin" if app.pinned else "push-pin-simple",
                        primary=app.pinned,
                        tooltip=_pin_tooltip(app),
                    ),
                    fenn.button(
                        f"mute:{key}",
                        icon="speaker-x" if app.muted else "speaker-high",
                        primary=app.muted,
                        tooltip=f"{'Unmute' if app.muted else 'Mute'} {app.name}",
                    ),
                ],
                gap=7,
                align="center",
            ),
            fenn.slider(
                f"vol:{key}",
                value=app.slider_value,
                min=0.0,
                max=1.0,
                step=0.01,
                width=card_inner_w,
                tooltip=f"{app.name} volume",
            ),
            _vu_canvas(card_inner_w, 4, app.volume, app.peak, app.muted, app.ducked),
        ],
        padding=9,
        gap=5,
    )


def _section_header(snap: MixerSnapshot):
    label = f"{snap.filter_mode.upper()} ({len(snap.filtered_apps)})"
    pin_count = min(len(snap.pinned_apps), MAX_BAR_PINS)
    right = f"{pin_count}/{MAX_BAR_PINS} bar pins" if snap.pinned_apps else "Pin apps to anchor on bar"
    return fenn.row(
        [
            fenn.text(label, size="small", color="dim", bold=True),
            fenn.spacer(),
            fenn.text(right, size="small", color="dim"),
        ],
        gap=8,
        align="center",
    )


def build_popup(snap: MixerSnapshot, inner_width: float | None = None) -> tuple:
    """Builds the interactive Taskbar click popup `(view, title, actions)`."""
    w = max(240, int(inner_width or 392))
    card_inner_w = max(180, w - 20)
    filter_idx = FILTER_MODES.index(snap.filter_mode) if snap.filter_mode in FILTER_MODES else 0

    children = [
        _master_card(snap, card_inner_w),
        fenn.card(
            [
                fenn.row(
                    [
                        fenn.toggle(
                            "duck_toggle",
                            value=snap.duck_enabled,
                            label="Duck others",
                            tooltip="Lowers unpinned background apps",
                        ),
                        fenn.spacer(),
                        fenn.button(
                            "duck_cycle",
                            label=f"-{snap.duck_percent}%",
                            icon="waveform",
                            tooltip="Cycle ducking attenuation (30% / 50% / 70%)",
                        ),
                    ],
                    gap=8,
                    align="center",
                ),
                fenn.chips("filter_mode", list(FILTER_MODES), selected=filter_idx),
            ],
            padding=8,
            gap=6,
        ),
        _section_header(snap),
    ]

    if snap.filtered_apps:
        for app in snap.filtered_apps:
            children.append(_app_card(app, card_inner_w, icon_px=24, name_limit=24))
    else:
        empty_icon, empty_title, empty_desc = _empty_copy(snap)
        row_items = [
            fenn.icon(empty_icon, size=18, color="dim"),
            fenn.column(
                [
                    fenn.text(empty_title, size="body", bold=True),
                    fenn.text(empty_desc, size="small", color="dim", wrap=True),
                ],
                gap=1,
            ),
        ]
        card_children = [fenn.row(row_items, gap=8, align="center")]
        if snap.filter_mode != "All" or snap.search_query:
            card_children.append(fenn.button("clear_filters", label="Show All Apps"))
        children.append(fenn.card(card_children, padding=10, gap=6))

    actions = [
        {
            "id": "act:duck_toggle",
            "icon": "ear" if snap.duck_enabled else "waveform",
            "tooltip": "Toggle Duck Others",
        },
        {
            "id": "act:unmute_all",
            "icon": "speaker-high",
            "tooltip": "Unmute all apps",
        },
        {
            "id": "act:open_page",
            "icon": "sliders-horizontal",
            "tooltip": "Open full mixer in Notch",
        },
    ]
    view = fenn.column(children, gap=7, scroll=True, id="popup_scroll")
    return view, "Volume Mixer", actions


# Full Notch Page --------------------------------------------------------------

def build_page(
    snap: MixerSnapshot,
    inner_width: float | None = None,
    inner_height: float | None = None,
) -> tuple:
    """Builds the expanded responsive Notch Page `(view, actions)`."""
    del inner_height
    w = max(260, int(inner_width or 588))
    two_col = w >= 480
    col_w = (w - 8) // 2 if two_col else w
    card_inner_w = max(180, col_w - 20)

    filter_idx = FILTER_MODES.index(snap.filter_mode) if snap.filter_mode in FILTER_MODES else 0
    duck_idx = DUCK_PRESETS.index(snap.duck_percent) if snap.duck_percent in DUCK_PRESETS else 1

    duck_card = fenn.card(
        [
            fenn.row(
                [
                    fenn.icon("waveform", size=16, color="teal" if snap.duck_enabled else "accent"),
                    fenn.column(
                        [
                            fenn.text("Smart Focus & Ducking", size="body", bold=True),
                            fenn.text(
                                f"Keeps {len(snap.pinned_apps)} pinned app(s) full; dims rest -{snap.duck_percent}%",
                                size="small",
                                color="teal" if snap.duck_enabled else "dim",
                            ),
                        ],
                        gap=1,
                    ),
                    fenn.spacer(),
                    fenn.toggle("duck_toggle", value=snap.duck_enabled, label=""),
                ],
                gap=8,
                align="center",
            ),
            fenn.row(
                [
                    fenn.text("Attenuation", size="small", color="dim"),
                    fenn.spacer(),
                    fenn.chips("duck_preset", [f"-{p}%" for p in DUCK_PRESETS], selected=duck_idx),
                ],
                gap=8,
                align="center",
            ),
        ],
        padding=10,
        gap=8,
    )

    hero = fenn.grid(2 if two_col else 1, [_master_card(snap, card_inner_w), duck_card], gap=8)

    toolbar = fenn.row(
        [
            fenn.chips("filter_mode", list(FILTER_MODES), selected=filter_idx),
            fenn.spacer(),
            fenn.text_input(
                "search_query",
                value=snap.search_query,
                hint="Filter apps…",
                width=min(190, max(120, w // 3)),
                live=True,
            ),
        ],
        gap=8,
        align="center",
    )

    if snap.filtered_apps:
        name_limit = 17 if two_col else 24
        app_cards = [
            _app_card(app, card_inner_w, icon_px=26, name_limit=name_limit)
            for app in snap.filtered_apps
        ]
        apps_section = fenn.grid(2 if two_col else 1, app_cards, gap=8)
    else:
        empty_icon, empty_title, empty_desc = _empty_copy(snap)
        empty_col = [
            fenn.icon(empty_icon, size=24, color="dim"),
            fenn.text(empty_title, size="body", bold=True),
            fenn.text(empty_desc, size="small", color="dim", wrap=True),
        ]
        if snap.filter_mode != "All" or snap.search_query:
            empty_col.append(fenn.button("clear_filters", label="Show All Apps", primary=True))
        apps_section = fenn.card(
            [fenn.column(empty_col, gap=6, align="center", justify="center")],
            padding=16,
        )

    actions = [
        {"id": "act:refresh", "icon": "arrow-clockwise", "tooltip": "Refresh audio sessions"},
        {"id": "act:unmute_all", "icon": "speaker-high", "tooltip": "Unmute all apps"},
        {"id": "act:sound_settings", "icon": "gear", "tooltip": "Windows Sound Settings"},
        {"id": "act:reset_all", "icon": "arrow-counter-clockwise", "tooltip": "Reset all apps to 100%"},
    ]
    view = fenn.column(
        [hero, toolbar, _section_header(snap), apps_section],
        gap=8,
        scroll=True,
        id="page_scroll",
    )
    return view, actions
