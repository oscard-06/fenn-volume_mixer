"""Tells the plugin at once when the volume, mute or default output changes elsewhere in Windows."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
from typing import Callable

from .com import (
    E_MULTIMEDIA,
    E_NOINTERFACE,
    E_RENDER,
    GUID,
    IID_IAGILE_OBJECT,
    IID_IAUDIO_ENDPOINT_VOLUME,
    IID_IAUDIO_ENDPOINT_VOLUME_CALLBACK,
    IID_IMM_NOTIFICATION_CLIENT,
    IID_IUNKNOWN,
    PROPERTYKEY,
    activate,
    default_device,
    init_com,
    new_enumerator,
    release,
    vcall,
)


_QI_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
_ADDREF_FN = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_RELEASE_FN = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_VOL_NOTIFY_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
_DEV_STATE_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.DWORD)
_DEV_ID_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)
_DEV_DEFAULT_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR)
_DEV_PROP_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, PROPERTYKEY)


class _VolCallbackVtbl(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", _QI_FN),
        ("AddRef", _ADDREF_FN),
        ("Release", _RELEASE_FN),
        ("OnNotify", _VOL_NOTIFY_FN),
    ]


class _VolCallbackObj(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(_VolCallbackVtbl))]


class _NotifClientVtbl(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", _QI_FN),
        ("AddRef", _ADDREF_FN),
        ("Release", _RELEASE_FN),
        ("OnDeviceStateChanged", _DEV_STATE_FN),
        ("OnDeviceAdded", _DEV_ID_FN),
        ("OnDeviceRemoved", _DEV_ID_FN),
        ("OnDefaultDeviceChanged", _DEV_DEFAULT_FN),
        ("OnPropertyValueChanged", _DEV_PROP_FN),
    ]


class _NotifClientObj(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(_NotifClientVtbl))]


class AudioEventWatcher:
    """Listens for external Windows master volume, mute, and default output changes with 0% idle CPU."""

    def __init__(self, on_change: Callable[[str], None]) -> None:
        self._on_change = on_change
        self._stop_ev = threading.Event()
        self._rebind_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._ready_ev = threading.Event()
        self._ok = False

    def start(self) -> bool:
        self._thread = threading.Thread(target=self._run, name="wasapi-events", daemon=True)
        self._thread.start()
        self._ready_ev.wait(timeout=2.0)
        return self._ok

    def stop(self) -> None:
        self._stop_ev.set()
        self._rebind_ev.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.35)
        self._thread = None

    def _run(self) -> None:
        enum = new_enumerator() if init_com() else None
        if not enum:
            self._ready_ev.set()
            return

        unknown_bytes = bytes(IID_IUNKNOWN)
        agile_bytes = bytes(IID_IAGILE_OBJECT)
        vol_cb_bytes = bytes(IID_IAUDIO_ENDPOINT_VOLUME_CALLBACK)
        notif_bytes = bytes(IID_IMM_NOTIFICATION_CLIENT)

        def _vol_qi(this, riid, ppv):
            if bytes(riid.contents) in (unknown_bytes, agile_bytes, vol_cb_bytes):
                ppv[0] = this
                return 0
            ppv[0] = None
            return E_NOINTERFACE

        def _notif_qi(this, riid, ppv):
            if bytes(riid.contents) in (unknown_bytes, agile_bytes, notif_bytes):
                ppv[0] = this
                return 0
            ppv[0] = None
            return E_NOINTERFACE

        def _addref(_this):
            return 2

        def _release_cb(_this):
            return 1

        def _on_vol_notify(_this, _pnotify):
            if not self._stop_ev.is_set():
                try:
                    self._on_change("volume")
                except Exception:
                    pass
            return 0

        def _on_default_changed(_this, flow, role, _dev_id):
            if not self._stop_ev.is_set() and flow == E_RENDER and role == E_MULTIMEDIA:
                self._rebind_ev.set()
            return 0

        def _noop_state(_this, _dev_id, _state):
            return 0

        def _noop_id(_this, _dev_id):
            return 0

        def _noop_prop(_this, _dev_id, _key):
            return 0

        vol_vtbl = _VolCallbackVtbl(
            _QI_FN(_vol_qi),
            _ADDREF_FN(_addref),
            _RELEASE_FN(_release_cb),
            _VOL_NOTIFY_FN(_on_vol_notify),
        )
        vol_obj = _VolCallbackObj(ctypes.pointer(vol_vtbl))

        notif_vtbl = _NotifClientVtbl(
            _QI_FN(_notif_qi),
            _ADDREF_FN(_addref),
            _RELEASE_FN(_release_cb),
            _DEV_STATE_FN(_noop_state),
            _DEV_ID_FN(_noop_id),
            _DEV_ID_FN(_noop_id),
            _DEV_DEFAULT_FN(_on_default_changed),
            _DEV_PROP_FN(_noop_prop),
        )
        notif_obj = _NotifClientObj(ctypes.pointer(notif_vtbl))

        ep_ptr: int | None = None

        def _unbind_endpoint() -> None:
            nonlocal ep_ptr
            if ep_ptr:
                try:
                    vcall(ep_ptr, 4, ctypes.c_long, (ctypes.c_void_p, ctypes.addressof(vol_obj)))
                except Exception:
                    pass
                release(ep_ptr)
                ep_ptr = None

        def _bind_endpoint() -> None:
            nonlocal ep_ptr
            _unbind_endpoint()
            dev = default_device(enum, E_RENDER)
            if not dev:
                return
            try:
                ep = activate(dev, IID_IAUDIO_ENDPOINT_VOLUME)
                if ep:
                    if vcall(ep, 3, ctypes.c_long, (ctypes.c_void_p, ctypes.addressof(vol_obj))) == 0:
                        ep_ptr = ep
                    else:
                        release(ep)
            finally:
                release(dev)

        notif_registered = (
            vcall(enum, 6, ctypes.c_long, (ctypes.c_void_p, ctypes.addressof(notif_obj))) == 0
        )
        _bind_endpoint()
        self._ok = notif_registered or ep_ptr is not None
        self._ready_ev.set()

        try:
            while not self._stop_ev.is_set():
                self._rebind_ev.wait()
                if self._stop_ev.is_set():
                    break
                self._rebind_ev.clear()
                _bind_endpoint()
                try:
                    self._on_change("device")
                except Exception:
                    pass
        finally:
            _unbind_endpoint()
            if notif_registered:
                try:
                    vcall(enum, 7, ctypes.c_long, (ctypes.c_void_p, ctypes.addressof(notif_obj)))
                except Exception:
                    pass
            release(enum)
