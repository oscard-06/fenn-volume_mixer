"""Domain state management, zero-lag slider drag handling, sticky pinning, and Duck Others."""

from __future__ import annotations

from dataclasses import dataclass, replace
import os
import time
from typing import Any, Callable, Protocol

from .app_icons import IconCache, resolve_fallback_icon
from .wasapi import AudioBackend, RawEndpoint, RawSession, SESSION_STATE_ACTIVE


FILTER_MODES = ("All", "Playing", "Pinned", "Muted")
DUCK_PRESETS = (30, 50, 70)
MAX_BAR_PINS = 3
_BACKEND_DRAG_INTERVAL_S = 0.025


class SettingsStore(Protocol):
    """Persistence interface matching `fenn.Plugin.load` / `fenn.Plugin.save`."""

    def load(self, name: str, default: Any = None) -> Any: ...
    def save(self, name: str, value: Any) -> None: ...


@dataclass(frozen=True)
class AppChannel:
    """View-ready state for a single grouped application audio channel."""

    key: str
    name: str
    volume: float
    slider_value: float
    muted: bool
    peak: float
    playing: bool
    pinned: bool
    ducked: bool
    is_system_sounds: bool
    exe_name: str
    icon_path: str | None
    fallback_icon: str
    session_count: int = 1
    offline: bool = False
    pin_index: int | None = None


@dataclass(frozen=True)
class MixerSnapshot:
    """Complete immutable snapshot passed cleanly to Fenn view builders."""

    device_id: str | None
    device_name: str
    master_volume: float
    master_slider_value: float
    master_muted: bool
    master_peak: float
    apps: list[AppChannel]
    filtered_apps: list[AppChannel]
    pinned_apps: list[AppChannel]
    active_count: int
    duck_enabled: bool
    duck_percent: int
    filter_mode: str
    search_query: str


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _round_vol(value: float) -> float:
    return round(_clamp01(value), 2)


def _exe_label(session: RawSession) -> str:
    if session.is_system_sounds:
        return "Windows System"
    if session.exe_path:
        return os.path.basename(session.exe_path)
    return "Audio Stream"


class MixerController:
    """Coordinates audio polling, drag anchors, sticky pinning, filtering, and Duck Others."""

    def __init__(
        self,
        backend: AudioBackend,
        icons: IconCache,
        store: SettingsStore,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._backend = backend
        self._icons = icons
        self._store = store
        self._clock = clock

        saved = self._store.load("settings", {}) or {}
        self.pinned_keys: list[str] = list(dict.fromkeys(saved.get("pinned", [])))
        self.pinned_meta: dict[str, dict[str, Any]] = dict(saved.get("pinned_meta") or {})
        self.duck_enabled: bool = bool(saved.get("duck_enabled", False))
        duck_pct = saved.get("duck_percent", 50)
        self.duck_percent: int = duck_pct if duck_pct in DUCK_PRESETS else 50
        self.pre_duck_volumes: dict[str, float] = {
            str(k): _round_vol(v)
            for k, v in (saved.get("pre_duck_volumes") or {}).items()
            if isinstance(v, (int, float))
        }

        self.filter_mode: str = saved.get("filter_mode", "All")
        if self.filter_mode not in FILTER_MODES:
            self.filter_mode = "All"
        self.search_query: str = ""

        # Drag anchors preserve Fenn's slider thumb position while live % readouts stream updates.
        self._drag_anchors: dict[str, float] = {}
        self._last_backend_write: dict[str, float] = {}
        self._edit_locks: dict[str, tuple[float, float]] = {}
        self._peak_hold: dict[str, float] = {}
        self._duck_exempt: set[str] = set()
        self._scroll_accum: float = 0.0

        self._ui_open: bool = False
        self._locked_order: list[str] = []
        self._last_endpoint: RawEndpoint | None = None
        self.last_snapshot: MixerSnapshot | None = None

    def _save_settings(self) -> None:
        self._store.save(
            "settings",
            {
                "pinned": self.pinned_keys,
                "pinned_meta": self.pinned_meta,
                "duck_enabled": self.duck_enabled,
                "duck_percent": self.duck_percent,
                "filter_mode": self.filter_mode,
                "pre_duck_volumes": self.pre_duck_volumes,
            },
        )

    def set_ui_open(self, is_open: bool) -> None:
        """Freezes card ordering while an interactive panel is open to prevent target jumping."""
        if is_open and not self._ui_open and self.last_snapshot is not None:
            self._locked_order = [a.key for a in self.last_snapshot.apps]
        elif not is_open:
            self._locked_order.clear()
        self._ui_open = bool(is_open)

    def clear_locked_order(self) -> None:
        """Allows the next refresh to sort apps freshly (e.g. after explicit Refresh)."""
        self._locked_order.clear()

    def is_dragging(self) -> bool:
        """True while the user is actively sliding any volume thumb."""
        return bool(self._drag_anchors)

    def _smooth_peak(self, key: str, raw_peak: float) -> float:
        prev = self._peak_hold.get(key, 0.0) * 0.65
        smoothed = max(_clamp01(raw_peak), prev)
        if smoothed < 0.025:
            smoothed = 0.0
        self._peak_hold[key] = smoothed
        # Quantise to 5% visual steps so silent sub-noise never triggers constant redraws.
        return round(smoothed * 20.0) / 20.0

    def _effective_volume(self, key: str, backend_vol: float, now: float) -> float:
        lock = self._edit_locks.get(key)
        if lock is not None:
            target, expiry = lock
            if now < expiry:
                return target
            self._edit_locks.pop(key, None)
        return _round_vol(backend_vol)

    def _slider_value(self, key: str, current_vol: float) -> float:
        if key in self._drag_anchors:
            return self._drag_anchors[key]
        return current_vol

    def _reconcile_ducking(self, sessions: list[RawSession]) -> dict[str, float]:
        """Applies or clears Duck Others baselines cleanly, returning any immediate overrides."""
        overrides: dict[str, float] = {}
        if not self.duck_enabled:
            self._duck_exempt.clear()
            if self.pre_duck_volumes:
                for key, baseline in list(self.pre_duck_volumes.items()):
                    if any(s.app_key == key for s in sessions):
                        self._backend.set_app_volume(key, baseline)
                        self.pre_duck_volumes.pop(key, None)
                        overrides[key] = baseline
                self._save_settings()
            return overrides

        changed = False
        scale = max(0.0, 1.0 - (self.duck_percent / 100.0))
        pinned_set = set(self.pinned_keys)

        for s in sessions:
            key = s.app_key
            if s.is_system_sounds or key in pinned_set:
                self._duck_exempt.discard(key)
                if key in self.pre_duck_volumes:
                    baseline = self.pre_duck_volumes.pop(key)
                    self._backend.set_app_volume(key, baseline)
                    overrides[key] = baseline
                    changed = True
                continue

            if key in self._duck_exempt:
                continue

            if key not in self.pre_duck_volumes:
                baseline = _round_vol(s.volume)
                self.pre_duck_volumes[key] = baseline
                target = _round_vol(baseline * scale)
                if abs(target - s.volume) >= 0.01:
                    self._backend.set_app_volume(key, target)
                    overrides[key] = target
                changed = True

        if changed:
            self._save_settings()
        return overrides

    def _order_apps(self, apps: list[AppChannel]) -> list[AppChannel]:
        def default_key(a: AppChannel):
            return (
                0 if a.playing else 1,
                0 if a.pinned else 1,
                1 if a.is_system_sounds else 0,
                a.name.lower(),
                a.key,
            )

        if self._ui_open and self._locked_order:
            rank = {k: idx for idx, k in enumerate(self._locked_order)}
            sorted_apps = sorted(
                apps,
                key=lambda a: (0, rank[a.key]) if a.key in rank else (1, default_key(a)),
            )
            self._locked_order = [a.key for a in sorted_apps]
            return sorted_apps

        sorted_apps = sorted(apps, key=default_key)
        if self._ui_open:
            self._locked_order = [a.key for a in sorted_apps]
        return sorted_apps

    def _update_pinned_meta(self, live_by_key: dict[str, AppChannel]) -> None:
        dirty = False
        for key in self.pinned_keys:
            live = live_by_key.get(key)
            if live is None:
                continue
            entry = {
                "name": live.name,
                "exe_name": live.exe_name,
                "fallback_icon": live.fallback_icon,
                "icon_path": live.icon_path,
                "is_system_sounds": live.is_system_sounds,
            }
            if self.pinned_meta.get(key) != entry:
                self.pinned_meta[key] = entry
                dirty = True
        for stale in list(self.pinned_meta):
            if stale not in self.pinned_keys:
                self.pinned_meta.pop(stale, None)
                dirty = True
        if dirty:
            self._save_settings()

    def _build_pinned_list(self, live_by_key: dict[str, AppChannel]) -> list[AppChannel]:
        """Builds sticky pinned channels in explicit user pin order, including offline standbys."""
        pinned_list: list[AppChannel] = []
        for idx, key in enumerate(self.pinned_keys, start=1):
            live = live_by_key.get(key)
            if live is not None:
                pinned_list.append(replace(live, pin_index=idx))
                continue
            meta = self.pinned_meta.get(key)
            if not meta:
                continue
            icon_path = meta.get("icon_path")
            if icon_path and not os.path.isfile(icon_path):
                icon_path = None
            pinned_list.append(
                AppChannel(
                    key=key,
                    name=str(meta.get("name") or "Pinned App"),
                    volume=0.0,
                    slider_value=0.0,
                    muted=False,
                    peak=0.0,
                    playing=False,
                    pinned=True,
                    ducked=False,
                    is_system_sounds=bool(meta.get("is_system_sounds", False)),
                    exe_name=str(meta.get("exe_name") or "Standby"),
                    icon_path=icon_path,
                    fallback_icon=str(meta.get("fallback_icon") or "app-window"),
                    session_count=0,
                    offline=True,
                    pin_index=idx,
                )
            )
        return pinned_list

    def refresh(self) -> MixerSnapshot:
        """Reads live WASAPI state, reconciles ducking & locks, and builds a snapshot."""
        now = self._clock()
        raw = self._backend.read_snapshot()
        reconciled_vols = self._reconcile_ducking(raw.sessions)
        self._last_endpoint = raw

        master_vol = self._effective_volume("master", raw.master_volume, now)
        master_slider = self._slider_value("master", master_vol)
        master_peak = self._smooth_peak("master", raw.master_peak)

        pin_pos = {k: i + 1 for i, k in enumerate(self.pinned_keys)}
        scale = max(0.0, 1.0 - (self.duck_percent / 100.0))
        apps: list[AppChannel] = []

        for s in raw.sessions:
            is_ducked = self.duck_enabled and s.app_key in self.pre_duck_volumes
            backend_vol = reconciled_vols.get(s.app_key, s.volume)
            if is_ducked and s.app_key not in self._edit_locks and s.app_key not in reconciled_vols:
                baseline = self.pre_duck_volumes[s.app_key]
                expected = _round_vol(baseline * scale)
                if abs(expected - backend_vol) <= 0.02:
                    backend_vol = expected

            vol = self._effective_volume(s.app_key, backend_vol, now)
            slider_val = self._slider_value(s.app_key, vol)
            peak = self._smooth_peak(s.app_key, s.peak)
            playing = s.state == SESSION_STATE_ACTIVE or peak > 0.008
            icon_path = self._icons.get_icon_path(s.app_key, s.exe_path, s.icon_resource)
            fallback_icon = resolve_fallback_icon(
                s.app_key, s.exe_path, s.display_name, s.is_system_sounds
            )
            apps.append(
                AppChannel(
                    key=s.app_key,
                    name=s.display_name,
                    volume=vol,
                    slider_value=slider_val,
                    muted=s.muted,
                    peak=peak,
                    playing=playing,
                    pinned=s.app_key in pin_pos,
                    ducked=is_ducked,
                    is_system_sounds=s.is_system_sounds,
                    exe_name=_exe_label(s),
                    icon_path=icon_path,
                    fallback_icon=fallback_icon,
                    session_count=s.session_count,
                    offline=False,
                    pin_index=pin_pos.get(s.app_key),
                )
            )

        apps = self._order_apps(apps)
        live_by_key = {a.key: a for a in apps}
        self._update_pinned_meta(live_by_key)
        pinned_apps = self._build_pinned_list(live_by_key)

        filtered = self._apply_filters(apps, pinned_apps)
        active_count = sum(1 for a in apps if a.playing and not a.muted)

        snap = MixerSnapshot(
            device_id=raw.device_id,
            device_name=raw.device_name,
            master_volume=master_vol,
            master_slider_value=master_slider,
            master_muted=raw.master_muted,
            master_peak=master_peak,
            apps=apps,
            filtered_apps=filtered,
            pinned_apps=pinned_apps,
            active_count=active_count,
            duck_enabled=self.duck_enabled,
            duck_percent=self.duck_percent,
            filter_mode=self.filter_mode,
            search_query=self.search_query,
        )
        self.last_snapshot = snap
        return snap

    def _apply_filters(
        self, apps: list[AppChannel], pinned_apps: list[AppChannel]
    ) -> list[AppChannel]:
        if self.filter_mode == "Pinned":
            # Include offline pinned standbys in the Pinned tab so users can manage or unpin them.
            out = list(pinned_apps)
        elif self.filter_mode == "Playing":
            out = [a for a in apps if a.playing]
        elif self.filter_mode == "Muted":
            out = [a for a in apps if a.muted]
        else:
            out = list(apps)

        q = self.search_query.strip().lower()
        if q:
            out = [a for a in out if q in a.name.lower() or q in a.exe_name.lower()]
        return out

    def _should_write_backend(self, key: str, now: float, is_commit: bool) -> bool:
        if is_commit:
            self._last_backend_write[key] = now
            return True
        prev = self._last_backend_write.get(key, 0.0)
        if now - prev >= _BACKEND_DRAG_INTERVAL_S:
            self._last_backend_write[key] = now
            return True
        return False

    def set_master_volume(
        self,
        level: float,
        is_commit: bool = True,
        anchor_slider: bool = True,
    ) -> MixerSnapshot:
        """Sets master volume immediately in-memory during drag, committing cleanly on release."""
        target = _round_vol(level)
        now = self._clock()
        snap = self.last_snapshot

        if snap is None:
            self._backend.set_master_volume(target)
            return self.refresh()

        if anchor_slider and not is_commit:
            if "master" not in self._drag_anchors:
                self._drag_anchors["master"] = snap.master_slider_value
        else:
            self._drag_anchors.pop("master", None)

        self._edit_locks["master"] = (target, now + (0.30 if is_commit else 0.70))

        unmuted = snap.master_muted
        if snap.master_muted and target > 0.01:
            self._backend.set_master_muted(False)
            unmuted = False

        if self._should_write_backend("master", now, is_commit):
            self._backend.set_master_volume(target)

        patched = replace(
            snap,
            master_volume=target,
            master_slider_value=self._slider_value("master", target),
            master_muted=unmuted,
        )
        self.last_snapshot = patched
        return patched

    def step_master_volume(self, delta_notches: float) -> MixerSnapshot:
        """Adjusts master volume cleanly from mouse wheel notches or touchpad fractions."""
        self._scroll_accum += float(delta_notches) * 0.04
        step_pct = round(self._scroll_accum * 100)
        if step_pct == 0:
            if self.last_snapshot is not None:
                return self.last_snapshot
            return self.refresh()
        self._scroll_accum -= step_pct / 100.0

        snap = self.last_snapshot or self.refresh()
        base = 0.0 if (snap.master_muted and step_pct > 0) else snap.master_volume
        new_vol = _round_vol(base + (step_pct / 100.0))
        return self.set_master_volume(new_vol, is_commit=True, anchor_slider=False)

    def toggle_master_mute(self) -> MixerSnapshot:
        """Toggles master output mute."""
        cur = self.last_snapshot.master_muted if self.last_snapshot else self._backend.read_snapshot().master_muted
        self._backend.set_master_muted(not cur)
        return self.refresh()

    def set_app_volume(
        self,
        app_key: str,
        level: float,
        is_commit: bool = True,
        anchor_slider: bool = True,
    ) -> MixerSnapshot:
        """Updates an app's volume in real time during drag without COM blocking."""
        target = _round_vol(level)
        now = self._clock()
        snap = self.last_snapshot

        if snap is None:
            self._backend.set_app_volume(app_key, target)
            return self.refresh()

        cur_app = next((a for a in snap.apps if a.key == app_key), None)
        if anchor_slider and not is_commit:
            if app_key not in self._drag_anchors:
                self._drag_anchors[app_key] = cur_app.slider_value if cur_app else target
        else:
            self._drag_anchors.pop(app_key, None)

        self._edit_locks[app_key] = (target, now + (0.30 if is_commit else 0.70))

        if self.duck_enabled:
            self._duck_exempt.add(app_key)
            if app_key in self.pre_duck_volumes:
                self.pre_duck_volumes.pop(app_key, None)
                if is_commit:
                    self._save_settings()

        if cur_app and cur_app.muted and target > 0.01:
            self._backend.set_app_muted(app_key, False)

        if self._should_write_backend(app_key, now, is_commit):
            self._backend.set_app_volume(app_key, target)

        slider_val = self._slider_value(app_key, target)

        def _patch_list(items: list[AppChannel]) -> list[AppChannel]:
            return [
                replace(
                    a,
                    volume=target,
                    slider_value=slider_val,
                    muted=(False if (a.muted and target > 0.01) else a.muted),
                    ducked=False,
                )
                if a.key == app_key
                else a
                for a in items
            ]

        new_apps = _patch_list(snap.apps)
        new_pinned = _patch_list(snap.pinned_apps)
        new_filtered = _patch_list(snap.filtered_apps)
        patched = replace(
            snap,
            apps=new_apps,
            filtered_apps=new_filtered,
            pinned_apps=new_pinned,
            active_count=sum(1 for a in new_apps if a.playing and not a.muted),
        )
        self.last_snapshot = patched
        return patched

    def toggle_app_mute(self, app_key: str) -> MixerSnapshot:
        """Toggles mute on a grouped app channel."""
        cur = False
        if self.last_snapshot:
            match = next((a for a in self.last_snapshot.apps if a.key == app_key), None)
            if match is not None:
                cur = match.muted
        self._backend.set_app_muted(app_key, not cur)
        return self.refresh()

    def toggle_pin(self, app_key: str) -> MixerSnapshot:
        """Pins or unpins an app to prioritise it on the taskbar and exempt it from ducking."""
        if app_key in self.pinned_keys:
            self.pinned_keys.remove(app_key)
            self.pinned_meta.pop(app_key, None)
        else:
            self.pinned_keys.append(app_key)
            if self.last_snapshot:
                live = next((a for a in self.last_snapshot.apps if a.key == app_key), None)
                if live is not None:
                    self.pinned_meta[app_key] = {
                        "name": live.name,
                        "exe_name": live.exe_name,
                        "fallback_icon": live.fallback_icon,
                        "icon_path": live.icon_path,
                        "is_system_sounds": live.is_system_sounds,
                    }
        self._save_settings()
        return self.refresh()

    def toggle_duck(self, enabled: bool | None = None) -> MixerSnapshot:
        """Toggles Duck Others mode, saving or restoring unpinned app volumes."""
        target = (not self.duck_enabled) if enabled is None else bool(enabled)
        if target == self.duck_enabled:
            return self.last_snapshot or self.refresh()

        self.duck_enabled = target
        raw = self._backend.read_snapshot()
        scale = max(0.0, 1.0 - (self.duck_percent / 100.0))

        self._duck_exempt.clear()
        if self.duck_enabled:
            pinned_set = set(self.pinned_keys)
            for s in raw.sessions:
                if s.is_system_sounds or s.app_key in pinned_set:
                    continue
                baseline = _round_vol(s.volume)
                self.pre_duck_volumes[s.app_key] = baseline
                self._backend.set_app_volume(s.app_key, _round_vol(baseline * scale))
        else:
            self.restore_ducked(raw.sessions)

        self._save_settings()
        return self.refresh()

    def set_duck_percent(self, percent: int) -> MixerSnapshot:
        """Updates Duck Others attenuation percentage and re-applies if enabled."""
        if percent not in DUCK_PRESETS:
            return self.last_snapshot or self.refresh()
        self.duck_percent = percent
        if self.duck_enabled and self.pre_duck_volumes:
            scale = max(0.0, 1.0 - (self.duck_percent / 100.0))
            for key, baseline in self.pre_duck_volumes.items():
                self._backend.set_app_volume(key, _round_vol(baseline * scale))
        self._save_settings()
        return self.refresh()

    def cycle_duck_percent(self) -> MixerSnapshot:
        """Cycles attenuation level between 30%, 50%, and 70%."""
        idx = (DUCK_PRESETS.index(self.duck_percent) + 1) % len(DUCK_PRESETS)
        return self.set_duck_percent(DUCK_PRESETS[idx])

    def set_filter(self, mode: str) -> MixerSnapshot:
        """Changes the active app filter tab."""
        if mode in FILTER_MODES:
            self.filter_mode = mode
            self._save_settings()
        if self.last_snapshot is None:
            return self.refresh()
        filtered = self._apply_filters(self.last_snapshot.apps, self.last_snapshot.pinned_apps)
        snap = replace(self.last_snapshot, filter_mode=self.filter_mode, filtered_apps=filtered)
        self.last_snapshot = snap
        return snap

    def set_search_query(self, query: str) -> MixerSnapshot:
        """Filters visible apps immediately from search input changes."""
        self.search_query = str(query)
        if self.last_snapshot is None:
            return self.refresh()
        filtered = self._apply_filters(self.last_snapshot.apps, self.last_snapshot.pinned_apps)
        snap = replace(self.last_snapshot, search_query=self.search_query, filtered_apps=filtered)
        self.last_snapshot = snap
        return snap

    def unmute_all_apps(self) -> MixerSnapshot:
        """Unmutes master and every visible app session."""
        raw = self._backend.read_snapshot()
        self._backend.set_master_muted(False)
        for s in raw.sessions:
            if s.muted:
                self._backend.set_app_muted(s.app_key, False)
        return self.refresh()

    def reset_all_volumes(self) -> MixerSnapshot:
        """Disables Duck Others and restores all app sessions to 100% unmuted."""
        self.duck_enabled = False
        self._duck_exempt.clear()
        self.pre_duck_volumes.clear()
        self._edit_locks.clear()
        self._drag_anchors.clear()
        raw = self._backend.read_snapshot()
        for s in raw.sessions:
            self._backend.set_app_muted(s.app_key, False)
            self._backend.set_app_volume(s.app_key, 1.0)
        self._save_settings()
        return self.refresh()

    def restore_ducked(self, sessions: list[RawSession] | None = None) -> None:
        """Restores any active pre-duck baseline volumes cleanly."""
        if not self.pre_duck_volumes:
            return
        if sessions is None:
            sessions = self._backend.read_snapshot().sessions
        live_keys = {s.app_key for s in sessions}
        for key, baseline in list(self.pre_duck_volumes.items()):
            if key in live_keys:
                self._backend.set_app_volume(key, baseline)
        self.pre_duck_volumes.clear()
        self._save_settings()

    def shutdown_cleanup(self) -> None:
        """Restores pre-duck volumes before exit so background apps aren't left quiet."""
        if self.duck_enabled and self.pre_duck_volumes:
            self.restore_ducked()
