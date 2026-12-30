"""Pieces that the taskbar popup and the notch page have in common."""

from __future__ import annotations

import fenn
from ..state import BOOST_LIMIT_PRESETS, DUCK_PRESETS, FILTER_MODES, MAX_BAR_PINS, AppChannel, MixerSnapshot
from . import kit

MAX_BOOST_TEXT = "High boost can damage hearing and speakers. Raise it slowly."
# Up to this many apps, filters and search only get in the way.
_FEW_APPS = 4
_CARD_PADDING = 10


def master_color(snap: MixerSnapshot) -> str:
    if snap.master_muted:
        return kit.RED
    return kit.CORAL if snap.master_volume > 1.005 else kit.BLUE


def app_color(app: AppChannel) -> str:
    if app.offline:
        return kit.GREY
    return kit.RED if app.muted else app.tint


def playing_text(snap: MixerSnapshot) -> str:
    if not snap.active_count:
        return "Nothing playing"
    return f"{snap.active_count} app{'' if snap.active_count == 1 else 's'} playing"


def app_icon(app: AppChannel, size: int) -> dict:
    if app.icon_path:
        return fenn.image(path=app.icon_path, width=size, height=size, rounding=round(size * 0.25))
    return kit.badge(app.fallback_icon, app_color(app), size)


def output_card(snap: MixerSnapshot, width: float) -> dict:
    """The output in use, which opens the list of outputs, and the Master level."""
    inner = width - 2 * _CARD_PADDING
    color = master_color(snap)
    head_w = inner - 36 - kit.ICON_BUTTON - 32
    value = kit.percent(snap.master_volume, snap.master_muted)
    value_w = kit.text_width(value, 20)
    name_w = head_w - value_w - 34
    name = kit.fit(snap.device_name, name_w)
    head = fenn.canvas(
        36,
        [
            fenn.label(0, 10, name, size=14, color="text", bold=True),
            fenn.label(0, 27, kit.fit(playing_text(snap), name_w, 12), size=12, color="dim"),
            fenn.glyph(min(name_w, kit.text_width(name, 14)) + 12, 11, _caret(snap, "output"), size=14, color="dim"),
            fenn.label(head_w - 2, 18, value, size=20, color=color, anchor="end", bold=True),
        ],
        width=head_w,
        id="dev:output",
        tooltip=f"Playing on {snap.device_name}. Click to change.",
    )
    children = [
        fenn.row(
            [
                kit.badge(kit.speaker_icon(snap.master_volume, snap.master_muted), color, 36),
                head,
                fenn.spacer(),
                kit.icon_button(
                    "mute:master",
                    "speaker-x" if snap.master_muted else "speaker-high",
                    "Unmute everything" if snap.master_muted else "Mute everything",
                    kit.RED if snap.master_muted else None,
                ),
            ],
            gap=10,
            align="center",
        ),
        fenn.slider(
            "vol:master",
            value=snap.master_slider_value,
            min=0,
            max=snap.max_volume,
            step=0.01,
            width=inner,
            tooltip="Master volume",
        ),
        fenn.canvas(4, kit.track(0, 0, inner, 4, 0.0 if snap.master_muted else snap.master_peak, color), width=inner),
    ]
    if snap.device_picker == "output":
        children += _device_rows(snap, inner)
    return fenn.card(children, padding=_CARD_PADDING, gap=8)


def _caret(snap: MixerSnapshot, kind: str) -> str:
    return "caret-up" if snap.device_picker == kind else "caret-down"


def _device_icon(name: str, is_input: bool) -> str:
    lowered = name.lower()
    if any(word in lowered for word in ("headset", "hands-free")):
        return "headset"
    if is_input:
        return "webcam" if "cam" in lowered else "microphone"
    if any(word in lowered for word in ("headphone", "buds", "airpods")):
        return "headphones"
    return "monitor" if any(word in lowered for word in ("hdmi", "display", "nvidia")) else "speaker-hifi"


def _device_rows(snap: MixerSnapshot, width: float) -> list[dict]:
    """The devices to choose from, with a tick on the one in use."""
    is_input = snap.device_picker == "input"
    color = kit.PINK if is_input else kit.BLUE
    rows = []
    for device in (d for d in snap.devices if d.is_input == is_input):
        shapes = [
            fenn.rect(0, 0, width, 34, fill=color + "38" if device.is_default else kit.SURFACE, radius=10),
            fenn.glyph(19, 17, _device_icon(device.name, is_input), size=17, color=color, fill=True),
            fenn.label(38, 17, kit.fit(device.name, width - 72), size=14, color="text", bold=device.is_default),
        ]
        if device.is_default:
            shapes.append(fenn.glyph(width - 18, 17, "check-circle", size=18, color=color, fill=True))
        rows.append(
            fenn.canvas(34, shapes, width=width, id=f"device:{device.device_id}", tooltip=f"Use {device.name}")
        )
    if not rows:
        rows.append(fenn.text(f"No {snap.device_picker} devices connected", size="small", color="dim"))
    if snap.device_error:
        rows.append(
            fenn.text("Windows didn't switch. Try its sound settings.", size="small", color=kit.RED)
        )
    return rows


def input_tile(snap: MixerSnapshot, width: float) -> dict:
    name = next((d.name for d in snap.devices if d.is_input and d.is_default), "No microphone")
    return kit.tile(
        "dev:input",
        "microphone",
        kit.PINK,
        name,
        "Microphone",
        width,
        f"Listening with {name}. Click to change.",
        trailing=_caret(snap, "input"),
    )


def duck_tile(snap: MixerSnapshot, width: float) -> dict:
    return kit.tile(
        "duck_toggle",
        "ear",
        kit.TEAL,
        "Duck others",
        f"Lowered {snap.duck_percent}%" if snap.duck_enabled else "Off",
        width,
        "Lower every app except the pinned ones",
        lit=snap.duck_enabled,
    )


def boost_tile(snap: MixerSnapshot, width: float) -> dict:
    state = f"Up to {snap.boost_limit_pct}%" if snap.boost_enabled else "Off"
    return kit.tile(
        "boost_toggle",
        "rocket-launch",
        kit.CORAL,
        "Boost",
        state if snap.boost_supported else "Needs a newer Windows",
        width,
        "Let volumes go above 100%",
        lit=snap.boost_enabled,
    )


def input_devices(snap: MixerSnapshot, width: float) -> list[dict]:
    """The microphones to choose from, while their tile is open."""
    if snap.device_picker != "input":
        return []
    return [fenn.card(_device_rows(snap, width - 2 * _CARD_PADDING), padding=_CARD_PADDING, gap=6)]


def mode_options(snap: MixerSnapshot) -> list[dict]:
    """How far to duck and boost, for whichever is on."""
    cards = []
    if snap.duck_enabled:
        options = [(str(p), f"{p}%") for p in DUCK_PRESETS]
        cards.append(_option_card("Lower others by", kit.pills("duck", options, str(snap.duck_percent), kit.TEAL)))
    if snap.boost_enabled:
        nearest = min(BOOST_LIMIT_PRESETS, key=lambda p: abs(p - snap.boost_limit_pct))
        options = [(str(p), f"{p}%") for p in BOOST_LIMIT_PRESETS]
        cards.append(
            _option_card(
                "Boost up to",
                kit.pills("boost", options, str(nearest), kit.CORAL),
                fenn.text(MAX_BOOST_TEXT, size="small", color="dim"),
            )
        )
    return cards


def _option_card(title: str, choices: list[dict], *notes: dict) -> dict:
    row = fenn.row([fenn.text(title, size="body"), fenn.spacer(), *choices], gap=6, align="center")
    return fenn.card([row, *notes], padding=_CARD_PADDING, gap=6)


def app_card(app: AppChannel, width: float, max_volume: float) -> dict:
    """One app: icon, name, level, mute and pin, with its slider below."""
    inner = width - 2 * _CARD_PADDING
    color = app_color(app)
    buttons = 1 if app.offline else 2
    head_w = inner - 30 - buttons * (kit.ICON_BUTTON + 8) - 18
    value = "Not playing" if app.offline else kit.percent(app.volume, app.muted)
    value_size = 12 if app.offline else 14
    right = head_w - 6 - kit.text_width(value, value_size)
    shapes = [
        fenn.label(head_w - 2, 15, value, size=value_size, color="dim" if app.offline else color, anchor="end",
                   bold=not app.offline)
    ]
    if app.ducked:
        right -= 18
        shapes.append(fenn.glyph(right + 7, 15, "ear", size=14, color=kit.TEAL, fill=True))
    if app.boosted:
        right -= 18
        shapes.append(fenn.glyph(right + 7, 15, "rocket-launch", size=14, color=kit.CORAL, fill=True))
    bars = [] if app.muted else kit.level_bars(right - 24, 15, app.peak, color)
    name_w = right - (30 if bars else 8)
    name = fenn.label(0, 15, kit.fit(app.name, name_w), size=14, color="dim" if app.offline else "text", bold=True)

    row = [
        app_icon(app, 30),
        fenn.canvas(30, [name, *bars, *shapes], width=head_w, tooltip=app.name),
        fenn.spacer(),
    ]
    if not app.offline:
        row.append(
            kit.icon_button(
                f"mute:{app.key}",
                "speaker-x" if app.muted else "speaker-high",
                f"{'Unmute' if app.muted else 'Mute'} {app.name}",
                kit.RED if app.muted else None,
            )
        )
    row.append(
        kit.icon_button(
            f"pin:{app.key}", "push-pin", _pin_tooltip(app), kit.YELLOW if app.pinned else None
        )
    )
    children = [fenn.row(row, gap=8, align="center")]
    if not app.offline:
        children.append(
            fenn.slider(
                f"vol:{app.key}",
                value=app.slider_value,
                min=0,
                max=1 if app.is_system_sounds else max_volume,
                step=0.01,
                width=inner,
                tooltip=f"{app.name} volume",
            )
        )
    return fenn.card(children, padding=_CARD_PADDING, gap=6)


def _pin_tooltip(app: AppChannel) -> str:
    if app.pinned:
        return f"Unpin {app.name}"
    return f"Pin {app.name}: keeps it on the taskbar (first {MAX_BAR_PINS}) and never ducks it"


def wants_filters(snap: MixerSnapshot) -> bool:
    return len(snap.apps) > _FEW_APPS or snap.filter_mode != "All" or bool(snap.search_query)


def filter_pills(snap: MixerSnapshot) -> list[dict]:
    return kit.pills("filter", [(mode, mode) for mode in FILTER_MODES], snap.filter_mode, kit.PURPLE)


def empty_card(snap: MixerSnapshot) -> dict:
    """What takes the place of the apps when there are none to show."""
    if snap.search_query:
        icon, title, hint = "magnifying-glass", "No matches", "No app with sound has that name."
    else:
        icon, title, hint = {
            "Playing": ("music-notes", "Nothing playing", "Apps show up here while they make sound."),
            "Pinned": ("push-pin", "No pinned apps", "Pin an app to keep it on the taskbar."),
            "Muted": ("speaker-x", "Nothing muted", "Every app can be heard."),
        }.get(snap.filter_mode, ("music-notes", "It's quiet", "Play something and its app shows up here."))
    row = [
        kit.badge(icon, kit.PURPLE, 34),
        fenn.column([fenn.text(title, bold=True), fenn.text(hint, size="small", color="dim")], gap=1),
        fenn.spacer(),
    ]
    if wants_filters(snap):
        row.append(kit.pill("clear_filters", "Show all", kit.PURPLE, True))
    return fenn.card([fenn.row(row, gap=10, align="center")], padding=_CARD_PADDING)
