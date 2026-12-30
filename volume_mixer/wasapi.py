"""Reads and changes volumes, mutes and default devices through Windows Core Audio."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable

from .com import (
    CLSID_POLICY_CONFIG,
    DEVICE_STATE_ACTIVE,
    E_CAPTURE,
    E_COMMUNICATIONS,
    E_CONSOLE,
    E_MULTIMEDIA,
    E_RENDER,
    GUID,
    IID_IAUDIO_ENDPOINT_VOLUME,
    IID_IAUDIO_METER_INFORMATION,
    IID_IAUDIO_SESSION_CONTROL2,
    IID_IAUDIO_SESSION_MANAGER2,
    IID_IPOLICY_CONFIG,
    IID_ISIMPLE_AUDIO_VOLUME,
    PKEY_DEVICE_FRIENDLY_NAME,
    PROPERTYKEY,
    PROPVARIANT,
    STGM_READ,
    activate,
    cotask_str,
    create_instance,
    default_device,
    default_output,
    init_com,
    new_enumerator,
    ole32,
    query_interface,
    release,
    vcall,
)
from .models import (
    SESSION_STATE_ACTIVE,
    SESSION_STATE_EXPIRED,
    RawDevice,
    RawEndpoint,
    RawSession,
)
from .processes import (
    OWN_PID,
    friendly_app_name,
    make_app_key,
    owning_exe,
    process_exe_path,
    resolve_indirect_string,
)
from .watcher import AudioEventWatcher


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


class WasapiMixer:
    """Thread-safe Core Audio WASAPI controller scoped to the active COM apartment."""

    def __init__(self) -> None:
        self._com_ready = False
        self._watcher: AudioEventWatcher | None = None

    def _ensure_com(self) -> None:
        if self._com_ready:
            return
        if not init_com():
            raise OSError("COM could not be started on this thread")
        self._com_ready = True

    def _default_render_device(self) -> int | None:
        self._ensure_com()
        return default_output()

    def read_devices(self) -> list[RawDevice]:
        """Lists connected playback and recording devices, sorted by name within each kind."""
        self._ensure_com()
        enum = new_enumerator()
        if not enum:
            return []
        try:
            return self._read_flow(enum, E_RENDER) + self._read_flow(enum, E_CAPTURE)
        finally:
            release(enum)

    def _read_flow(self, enum: int, flow: int) -> list[RawDevice]:
        default_id = None
        default = default_device(enum, flow)
        if default:
            try:
                default_id, _ = self._device_metadata(default)
            finally:
                release(default)

        coll = ctypes.c_void_p()
        hr = vcall(
            enum,
            3,
            ctypes.c_long,
            (ctypes.c_int, flow),
            (wintypes.DWORD, DEVICE_STATE_ACTIVE),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(coll)),
        )
        if hr != 0 or not coll.value:
            return []
        devices: list[RawDevice] = []
        try:
            count = wintypes.UINT()
            vcall(coll.value, 3, ctypes.c_long, (ctypes.POINTER(wintypes.UINT), ctypes.byref(count)))
            for idx in range(count.value):
                dev = ctypes.c_void_p()
                hr = vcall(
                    coll.value,
                    4,
                    ctypes.c_long,
                    (wintypes.UINT, idx),
                    (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(dev)),
                )
                if hr != 0 or not dev.value:
                    continue
                try:
                    dev_id, name = self._device_metadata(dev.value)
                finally:
                    release(dev.value)
                if dev_id:
                    devices.append(RawDevice(dev_id, name, flow == E_CAPTURE, dev_id == default_id))
        finally:
            release(coll.value)
        return sorted(devices, key=lambda d: (d.name.lower(), d.device_id))

    def set_default_device(self, device_id: str) -> bool:
        """Makes `device_id` Windows' default for every role, calls included."""
        self._ensure_com()
        policy = create_instance(CLSID_POLICY_CONFIG, IID_IPOLICY_CONFIG)
        if not policy:
            return False
        try:
            results = [
                vcall(policy, 13, ctypes.c_long, (wintypes.LPCWSTR, device_id), (ctypes.c_int, role))
                for role in (E_CONSOLE, E_MULTIMEDIA, E_COMMUNICATIONS)
            ]
            return all(hr == 0 for hr in results)
        finally:
            release(policy)

    @staticmethod
    def _device_metadata(dev: int) -> tuple[str | None, str]:
        dev_id: str | None = None
        id_ptr = ctypes.c_wchar_p()
        if vcall(dev, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(id_ptr))) == 0:
            dev_id = cotask_str(id_ptr) or None

        dev_name = "Default Output"
        ps_ptr = ctypes.c_void_p()
        if (
            vcall(
                dev,
                4,
                ctypes.c_long,
                (wintypes.DWORD, STGM_READ),
                (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(ps_ptr)),
            )
            == 0
            and ps_ptr.value
        ):
            try:
                pv = PROPVARIANT()
                hr = vcall(
                    ps_ptr.value,
                    5,
                    ctypes.c_long,
                    (ctypes.POINTER(PROPERTYKEY), ctypes.byref(PKEY_DEVICE_FRIENDLY_NAME)),
                    (ctypes.POINTER(PROPVARIANT), ctypes.byref(pv)),
                )
                if hr == 0 and pv.vt == 31 and pv.val:
                    dev_name = ctypes.wstring_at(pv.val)
                ole32.PropVariantClear(ctypes.byref(pv))
            finally:
                release(ps_ptr.value)
        return dev_id, dev_name

    def read_snapshot(self) -> RawEndpoint:
        """Reads master endpoint state and grouped per-app WASAPI audio sessions."""
        dev = self._default_render_device()
        if not dev:
            return RawEndpoint(None, "No Output Device", 0.0, True, 0.0, [])

        try:
            dev_id, dev_name = self._device_metadata(dev)
            master_vol, master_muted = self._read_master_volume(dev)
            master_peak = self._read_master_peak(dev)
            sessions = self._read_grouped_sessions(dev)
            return RawEndpoint(
                device_id=dev_id,
                device_name=dev_name,
                master_volume=master_vol,
                master_muted=master_muted,
                master_peak=master_peak,
                sessions=sessions,
            )
        finally:
            release(dev)

    def _read_master_volume(self, dev: int) -> tuple[float, bool]:
        ep = activate(dev, IID_IAUDIO_ENDPOINT_VOLUME)
        if not ep:
            return 0.0, False
        try:
            vol = ctypes.c_float()
            muted = ctypes.c_int()
            vcall(ep, 9, ctypes.c_long, (ctypes.POINTER(ctypes.c_float), ctypes.byref(vol)))
            vcall(ep, 15, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(muted)))
            return _clamp01(vol.value), bool(muted.value)
        finally:
            release(ep)

    def _read_master_peak(self, dev: int) -> float:
        meter = activate(dev, IID_IAUDIO_METER_INFORMATION)
        if not meter:
            return 0.0
        try:
            peak = ctypes.c_float()
            vcall(meter, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_float), ctypes.byref(peak)))
            return _clamp01(peak.value)
        finally:
            release(meter)

    def _iter_device_sessions(self, dev: int):
        mgr = activate(dev, IID_IAUDIO_SESSION_MANAGER2)
        if not mgr:
            return
        try:
            se = ctypes.c_void_p()
            if vcall(mgr, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(se))) != 0 or not se.value:
                return
            try:
                count = ctypes.c_int()
                if vcall(se.value, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(count))) != 0:
                    return
                for idx in range(count.value):
                    sc = ctypes.c_void_p()
                    if (
                        vcall(
                            se.value,
                            4,
                            ctypes.c_long,
                            (ctypes.c_int, idx),
                            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(sc)),
                        )
                        == 0
                        and sc.value
                    ):
                        yield sc.value
            finally:
                release(se.value)
        finally:
            release(mgr)

    def _inspect_session(self, sc: int):
        sc2 = sav = meter = None
        try:
            sc2 = query_interface(sc, IID_IAUDIO_SESSION_CONTROL2)
            sav = query_interface(sc, IID_ISIMPLE_AUDIO_VOLUME)
            meter = query_interface(sc, IID_IAUDIO_METER_INFORMATION)

            state = ctypes.c_int()
            vcall(sc, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(state)))
            if state.value == SESSION_STATE_EXPIRED:
                return None

            dn_p = ctypes.c_wchar_p()
            vcall(sc, 4, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(dn_p)))
            raw_dn = cotask_str(dn_p)
            resolved_dn = resolve_indirect_string(raw_dn) if raw_dn.startswith("@") else raw_dn.strip()

            ip_p = ctypes.c_wchar_p()
            vcall(sc, 6, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(ip_p)))
            icon_res = cotask_str(ip_p) or None

            grp = GUID()
            vcall(sc, 8, ctypes.c_long, (ctypes.POINTER(GUID), ctypes.byref(grp)))

            sid_p = ctypes.c_wchar_p()
            vcall(sc2, 12, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(sid_p)))
            sid = cotask_str(sid_p)

            pid = ctypes.c_uint32()
            vcall(sc2, 14, ctypes.c_long, (ctypes.POINTER(ctypes.c_uint32), ctypes.byref(pid)))
            if pid.value == OWN_PID:
                return None
            is_sys = vcall(sc2, 15, ctypes.c_long) == 0

            vol = ctypes.c_float()
            muted = ctypes.c_int()
            peak = ctypes.c_float()
            vcall(sav, 4, ctypes.c_long, (ctypes.POINTER(ctypes.c_float), ctypes.byref(vol)))
            vcall(sav, 6, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(muted)))
            vcall(meter, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_float), ctypes.byref(peak)))

            exe_path = None if is_sys else process_exe_path(pid.value)
            owner_exe = owning_exe(pid.value, exe_path)
            if owner_exe != exe_path:
                # The helper's own name and icon ("Microsoft Edge WebView2") would hide the real app.
                exe_path, resolved_dn, icon_res = owner_exe, "", None
            display_name = friendly_app_name(resolved_dn, exe_path, is_sys, pid.value)
            app_key = make_app_key(is_sys, exe_path, grp.as_hex(), resolved_dn, sid)

            return {
                "app_key": app_key,
                "display_name": display_name,
                "exe_path": exe_path,
                "icon_resource": icon_res,
                "state": state.value,
                "volume": _clamp01(vol.value),
                "muted": bool(muted.value),
                "peak": _clamp01(peak.value),
                "is_system_sounds": is_sys,
                "pid": pid.value,
            }
        except OSError:
            return None
        finally:
            release(meter)
            release(sav)
            release(sc2)

    def _read_grouped_sessions(self, dev: int) -> list[RawSession]:
        grouped: dict[str, dict] = {}
        for sc in self._iter_device_sessions(dev):
            try:
                info = self._inspect_session(sc)
                if not info:
                    continue
                key = info["app_key"]
                bucket = grouped.get(key)
                if bucket is None:
                    grouped[key] = {
                        "items": [info],
                        "pids": [info["pid"]] if info["pid"] else [],
                    }
                else:
                    bucket["items"].append(info)
                    if info["pid"] and info["pid"] not in bucket["pids"]:
                        bucket["pids"].append(info["pid"])
            finally:
                release(sc)

        sessions: list[RawSession] = []
        for key, bucket in grouped.items():
            items = bucket["items"]
            primary = max(
                items,
                key=lambda s: (1 if s["state"] == SESSION_STATE_ACTIVE else 0, s["peak"], 1 if s["exe_path"] else 0),
            )
            best_icon = next((s["icon_resource"] for s in items if s["icon_resource"]), primary["icon_resource"])
            best_exe = next((s["exe_path"] for s in items if s["exe_path"]), primary["exe_path"])
            sessions.append(
                RawSession(
                    app_key=key,
                    display_name=primary["display_name"],
                    exe_path=best_exe,
                    icon_resource=best_icon,
                    state=max(s["state"] for s in items),
                    volume=primary["volume"],
                    muted=all(s["muted"] for s in items),
                    peak=max(s["peak"] for s in items),
                    is_system_sounds=any(s["is_system_sounds"] for s in items),
                    pids=tuple(bucket["pids"]),
                )
            )
        return sessions

    def _set_on_master(self, method_index: int, arg_type, arg_val) -> bool:
        dev = self._default_render_device()
        if not dev:
            return False
        try:
            ep = activate(dev, IID_IAUDIO_ENDPOINT_VOLUME)
            if not ep:
                return False
            try:
                return vcall(ep, method_index, ctypes.c_long, (arg_type, arg_val), (ctypes.c_void_p, None)) == 0
            finally:
                release(ep)
        finally:
            release(dev)

    def set_master_volume(self, level: float) -> bool:
        """Sets the default output's volume in `[0.0, 1.0]`."""
        return self._set_on_master(7, ctypes.c_float, _clamp01(level))

    def set_master_muted(self, muted: bool) -> bool:
        """Mutes or unmutes the default output."""
        return self._set_on_master(14, ctypes.c_int, 1 if muted else 0)

    @staticmethod
    def _quick_session_key(sc: int) -> str | None:
        """Resolves a session's `app_key` with minimal COM/Win32 work for fast drag updates."""
        sc2 = None
        try:
            sc2 = query_interface(sc, IID_IAUDIO_SESSION_CONTROL2)
            state = ctypes.c_int()
            vcall(sc, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(state)))
            if state.value == SESSION_STATE_EXPIRED:
                return None

            is_sys = vcall(sc2, 15, ctypes.c_long) == 0
            if is_sys:
                return "system-sounds"

            pid = ctypes.c_uint32()
            vcall(sc2, 14, ctypes.c_long, (ctypes.POINTER(ctypes.c_uint32), ctypes.byref(pid)))
            if pid.value == OWN_PID:
                return None
            exe_path = owning_exe(pid.value, process_exe_path(pid.value))
            if exe_path:
                return make_app_key(False, exe_path, "", "", "")

            dn_p = ctypes.c_wchar_p()
            vcall(sc, 4, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(dn_p)))
            raw_dn = cotask_str(dn_p)
            resolved_dn = resolve_indirect_string(raw_dn) if raw_dn.startswith("@") else raw_dn.strip()

            grp = GUID()
            vcall(sc, 8, ctypes.c_long, (ctypes.POINTER(GUID), ctypes.byref(grp)))

            sid_p = ctypes.c_wchar_p()
            vcall(sc2, 12, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(sid_p)))
            sid = cotask_str(sid_p)
            return make_app_key(False, None, grp.as_hex(), resolved_dn, sid)
        except OSError:
            return None
        finally:
            release(sc2)

    def _mutate_app_sessions(self, app_key: str, method_index: int, arg_type, arg_val) -> bool:
        dev = self._default_render_device()
        if not dev:
            return False
        changed = False
        try:
            for sc in self._iter_device_sessions(dev):
                try:
                    if self._quick_session_key(sc) != app_key:
                        continue
                    sav = query_interface(sc, IID_ISIMPLE_AUDIO_VOLUME)
                    try:
                        if vcall(sav, method_index, ctypes.c_long, (arg_type, arg_val), (ctypes.c_void_p, None)) == 0:
                            changed = True
                    finally:
                        release(sav)
                except OSError:
                    continue
                finally:
                    release(sc)
        finally:
            release(dev)
        return changed

    def set_app_volume(self, app_key: str, level: float) -> bool:
        """Sets volume across all active WASAPI sessions belonging to `app_key`."""
        return self._mutate_app_sessions(app_key, 3, ctypes.c_float, _clamp01(level))

    def set_app_muted(self, app_key: str, muted: bool) -> bool:
        """Sets mute across all active WASAPI sessions belonging to `app_key`."""
        return self._mutate_app_sessions(app_key, 5, ctypes.c_int, 1 if muted else 0)

    def start_watcher(self, on_change: Callable[[str], None]) -> None:
        """Registers native WASAPI COM callbacks for instant external volume & device change notifications."""
        if self._watcher is not None:
            return
        watcher = AudioEventWatcher(on_change)
        if watcher.start():
            self._watcher = watcher

    def stop_watcher(self) -> None:
        """Unregisters WASAPI COM callbacks and releases notification resources."""
        watcher, self._watcher = self._watcher, None
        if watcher is not None:
            watcher.stop()
