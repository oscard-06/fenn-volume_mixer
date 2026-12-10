"""Fenn entrypoint for the Volume Mixer plugin.

Orchestrates Windows Core Audio WASAPI polling, real-time VU meter pacing when
surfaces are visible (and near-zero CPU when resting), fast non-blocking drag
updates, wheel volume scrolling, taskbar context actions, and shutdown cleanup.
"""

from __future__ import annotations

import json
import threading

import fenn
from volume_mixer.app_icons import IconCache
from volume_mixer.booster import WasapiBooster
from volume_mixer.state import BOOST_LIMIT_PRESETS, DUCK_PRESETS, FILTER_MODES, MixerController
from volume_mixer.views import build_bar, build_page, build_popup, build_preview, build_tile
from volume_mixer.wasapi import WasapiMixer


IDLE_INTERVAL_S = 2.5
ACTIVE_INTERVAL_S = 0.14

app = fenn.Plugin()
backend = WasapiMixer()
booster = WasapiBooster()
icons = IconCache(app.data_dir)
controller = MixerController(backend=backend, icons=icons, store=app, booster=booster)

_notify_pending = threading.Event()

_surface_cache: dict[str, str] = {}
_primed: set[str] = set()
_layout_dims: dict[str, tuple[float | None, float | None]] = {
    "tile": (None, None),
    "page": (None, None),
    "popup": (None, None),
    "preview": (None, None),
}


def _emit_once(kind: str, payload: dict) -> None:
    sig = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    if _surface_cache.get(kind) != sig:
        _surface_cache[kind] = sig
        fenn.emit(payload)


def _sync_polling_cadence() -> None:
    controller.set_ui_open(app.page_open or (app.taskbar and app.popup_open))
    any_open = app.page_open or (app.taskbar and (app.popup_open or app.preview_open))
    target = ACTIVE_INTERVAL_S if any_open else IDLE_INTERVAL_S
    app.retime(poll_tick, target, now=False)


def render(refresh: bool = False, interactive_only: bool = False) -> None:
    """Pushes changed surfaces; `interactive_only` fast-paths open drag/scroll updates."""
    snap = controller.refresh() if (refresh or controller.last_snapshot is None) else controller.last_snapshot

    if not interactive_only:
        tile_w, tile_h = _layout_dims["tile"]
        _emit_once(
            "tile",
            {"type": "tile", "view": build_tile(snap, app.tile_size, tile_w, tile_h)},
        )

    if app.page_open or (not interactive_only and "page" not in _primed):
        _primed.add("page")
        page_w, page_h = _layout_dims["page"]
        view, actions = build_page(snap, page_w, page_h)
        _emit_once("page", {"type": "page", "view": view, "actions": actions})

    if app.taskbar:
        bar = build_bar(snap)
        # Emit directly when using a custom `view` so "segments" is omitted (segments win over view in Fenn).
        _emit_once("bar", {"type": "bar", **bar})
        # Send preview and popup once initially so Fenn knows hover/click open rich panels.
        if app.preview_open or (not interactive_only and "preview" not in _primed):
            _primed.add("preview")
            prev_w, _ = _layout_dims["preview"]
            app.preview(build_preview(snap, prev_w))
        if app.popup_open or (not interactive_only and "popup" not in _primed):
            _primed.add("popup")
            pop_w, _ = _layout_dims["popup"]
            pop_view, title, actions = build_popup(snap, pop_w)
            app.popup(pop_view, title=title, actions=actions)


def poll_tick() -> None:
    if controller.is_dragging():
        return
    render(refresh=True)


app.every(IDLE_INTERVAL_S, poll_tick)


def _on_wasapi_notify(reason: str) -> None:
    if not _notify_pending.is_set():
        _notify_pending.set()
        app.post({"type": "audio_changed", "reason": reason})


@app.on_message("hello")
def _on_hello(msg: dict) -> None:
    backend.start_watcher(_on_wasapi_notify)
    render(refresh=True)


@app.on_message("audio_changed")
def _on_audio_changed(msg: dict) -> None:
    _notify_pending.clear()
    if controller.is_dragging():
        return
    render(refresh=True)


@app.on_message("taskbar")
def _on_taskbar(msg: dict) -> None:
    _sync_polling_cadence()
    if msg.get("on"):
        render(refresh=False)


@app.on_message("theme")
def _on_theme(msg: dict) -> None:
    render(refresh=False)


@app.on_message("layout")
def _on_layout(msg: dict) -> None:
    target = msg.get("target")
    if target in _layout_dims:
        _layout_dims[target] = (msg.get("width"), msg.get("height"))
    render(refresh=False)


@app.on_message("page_open")
def _on_page_open(msg: dict) -> None:
    _sync_polling_cadence()
    render(refresh=True)


@app.on_message("page_close")
def _on_page_close(msg: dict) -> None:
    if controller.settings_open and not (app.taskbar and app.popup_open):
        controller.toggle_settings(False)
    _sync_polling_cadence()


@app.on_message("popup_open")
def _on_popup_open(msg: dict) -> None:
    _sync_polling_cadence()
    render(refresh=True)


@app.on_message("popup_close")
def _on_popup_close(msg: dict) -> None:
    if controller.settings_open and not app.page_open:
        controller.toggle_settings(False)
    _sync_polling_cadence()


@app.on_message("preview_open")
def _on_preview_open(msg: dict) -> None:
    _sync_polling_cadence()
    render(refresh=True)


@app.on_message("preview_close")
def _on_preview_close(msg: dict) -> None:
    _sync_polling_cadence()


@app.on_message("bar_scroll")
def _on_bar_scroll(msg: dict) -> None:
    delta = float(msg.get("delta", 0.0))
    if delta:
        controller.step_master_volume(delta)
        render(refresh=False)


@app.on_message("bar_click")
def _on_bar_click(msg: dict) -> None:
    if msg.get("button") == "middle":
        controller.toggle_master_mute()
        render(refresh=False)


@app.on_message("hotkey")
def _on_hotkey(msg: dict) -> None:
    render(refresh=True)
    app.show()


@app.on_message("shutdown")
def _on_shutdown(msg: dict) -> None:
    backend.stop_watcher()
    controller.shutdown_cleanup()


@app.on_message("event")
def _on_event(msg: dict) -> None:
    eid = str(msg.get("id", ""))
    kind = msg.get("kind", "click")
    val = msg.get("value")

    if eid == "vol:master":
        if isinstance(val, (int, float)):
            is_commit = kind == "commit"
            controller.set_master_volume(float(val), is_commit=is_commit)
            render(refresh=False, interactive_only=not is_commit)
        return

    if eid in ("mute:master", "menu:mute_master"):
        controller.toggle_master_mute()
        render(refresh=False)
        return

    if eid.startswith("vol:"):
        app_key = eid[4:]
        if isinstance(val, (int, float)):
            is_commit = kind == "commit"
            controller.set_app_volume(app_key, float(val), is_commit=is_commit)
            render(refresh=False, interactive_only=not is_commit)
        return

    if eid.startswith("mute:"):
        controller.toggle_app_mute(eid[5:])
        render(refresh=False)
        return

    if eid.startswith("pin:"):
        controller.toggle_pin(eid[4:])
        render(refresh=False)
        return

    if eid in ("duck_toggle", "act:duck_toggle", "menu:duck_toggle"):
        explicit = bool(val) if eid == "duck_toggle" and isinstance(val, bool) else None
        controller.toggle_duck(explicit)
        render(refresh=False)
        return

    if eid == "duck_cycle":
        controller.cycle_duck_percent()
        render(refresh=False)
        return

    if eid == "duck_preset":
        idx = val.get("index") if isinstance(val, dict) else val
        if isinstance(idx, int) and 0 <= idx < len(DUCK_PRESETS):
            controller.set_duck_percent(DUCK_PRESETS[idx])
            render(refresh=False)
        return

    if eid == "filter_mode":
        if isinstance(val, dict) and val.get("label") in FILTER_MODES:
            controller.set_filter(val["label"])
        elif isinstance(val, int) and 0 <= val < len(FILTER_MODES):
            controller.set_filter(FILTER_MODES[val])
        render(refresh=False)
        return

    if eid == "search_query":
        controller.set_search_query("" if val is None else str(val))
        render(refresh=False)
        return

    if eid == "clear_filters":
        controller.set_filter("All")
        controller.set_search_query("")
        render(refresh=False)
        return

    if eid in ("act:unmute_all", "menu:unmute_all"):
        controller.unmute_all_apps()
        render(refresh=False)
        return

    if eid in ("act:reset_all", "menu:reset_all"):
        controller.reset_all_volumes()
        render(refresh=False)
        return

    if eid == "act:refresh":
        controller.clear_locked_order()
        render(refresh=True)
        return

    if eid == "act:settings":
        controller.toggle_settings()
        render(refresh=False)
        return

    if eid == "act:settings_close":
        controller.toggle_settings(False)
        render(refresh=False)
        return

    if eid == "menu:settings":
        controller.toggle_settings(True)
        render(refresh=True)
        if app.taskbar:
            app.open_popup()
        else:
            app.show()
        return

    if eid in ("boost_toggle", "menu:boost_toggle"):
        explicit = bool(val) if eid == "boost_toggle" and isinstance(val, bool) else (not controller.boost_enabled)
        controller.set_boost_enabled(explicit)
        render(refresh=False)
        return

    if eid == "boost_limit_preset":
        idx = val.get("index") if isinstance(val, dict) else val
        if isinstance(idx, int) and 0 <= idx < len(BOOST_LIMIT_PRESETS):
            controller.set_boost_limit(BOOST_LIMIT_PRESETS[idx])
            render(refresh=False)
        return

    if eid == "boost_limit_slider":
        if isinstance(val, (int, float)):
            controller.set_boost_limit(int(round(val)), is_commit=(kind == "commit"))
            render(refresh=False)
        return

    if eid in ("act:sound_settings", "menu:sound_settings"):
        app.open("ms-settings:sound")
        return

    if eid in ("act:open_page", "menu:open_page"):
        app.close_popup()
        render(refresh=True)
        app.show()


if __name__ == "__main__":
    app.run()
