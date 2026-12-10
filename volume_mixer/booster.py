"""Zero-dependency pure-stdlib WASAPI Process Loopback volume booster (>100% up to 600%).

Uses Windows 10 (2004+) / Windows 11 `ActivateAudioInterfaceAsync` with
`VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK` (`PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE`)
to capture an app's audio stream, apply the extra `+(gain - 1.0)x` amplification with a
transparent soft-clipping limiter, and render it alongside the unmuted native stream to the
active default playback device.

Because the app's native WASAPI session stays unmuted at 100%, audio never cuts out, muting
the app natively silences both paths immediately, and when no channel is above 100% zero
booster threads run (0% CPU, 0 ms latency).
"""

from __future__ import annotations

import array
import ctypes
from ctypes import wintypes
import math
import sys
import threading
import time
from typing import Protocol

from .wasapi import (
    CLSCTX_ALL,
    COINIT_MULTITHREADED,
    E_MULTIMEDIA,
    E_RENDER,
    GUID,
    _CLSID_MM_DEVICE_ENUMERATOR,
    _E_NOINTERFACE,
    _IID_IAGILE_OBJECT,
    _IID_IMM_DEVICE_ENUMERATOR,
    _IID_IUNKNOWN,
    _ole32,
    _release,
    _vcall,
    prune_child_pids,
)


_IID_IAUDIO_CLIENT = GUID.from_str("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}")
_IID_IAUDIO_RENDER_CLIENT = GUID.from_str("{F294ACFC-3146-4483-A7BF-ADDCA7C260E2}")
_IID_IAUDIO_CAPTURE_CLIENT = GUID.from_str("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
_IID_IACTIVATE_HANDLER = GUID.from_str("{41D949AB-9862-444A-80F6-C261334DA5EB}")

_AUDCLNT_SHAREMODE_SHARED = 0
_AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
_AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
_AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
_AUDCLNT_BUFFERFLAGS_SILENT = 0x2
_AUDCLNT_E_DEVICE_INVALIDATED = -2004287484  # 0x88890004

_WAVE_FORMAT_IEEE_FLOAT = 3
_VT_BLOB = 65
_VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
_AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
_PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE = 0

_SOFT_KNEE = 0.80
_SOFT_HEADROOM = 1.0 - _SOFT_KNEE

try:
    _mmdevapi = ctypes.windll.mmdevapi
    _mmdevapi.ActivateAudioInterfaceAsync.argtypes = [
        wintypes.LPCWSTR,
        ctypes.POINTER(GUID),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _mmdevapi.ActivateAudioInterfaceAsync.restype = ctypes.c_long
    _HAS_PROCESS_LOOPBACK = True
except (AttributeError, OSError):
    _mmdevapi = None
    _HAS_PROCESS_LOOPBACK = False


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", wintypes.WORD),
        ("nChannels", wintypes.WORD),
        ("nSamplesPerSec", wintypes.DWORD),
        ("nAvgBytesPerSec", wintypes.DWORD),
        ("nBlockAlign", wintypes.WORD),
        ("wBitsPerSample", wintypes.WORD),
        ("cbSize", wintypes.WORD),
    ]


class _AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(ctypes.Structure):
    _fields_ = [
        ("TargetProcessId", wintypes.DWORD),
        ("ProcessLoopbackMode", wintypes.DWORD),
    ]


class _AUDIOCLIENT_ACTIVATION_PARAMS(ctypes.Structure):
    _fields_ = [
        ("ActivationType", wintypes.DWORD),
        ("ProcessLoopbackParams", _AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS),
    ]


class _BLOB(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.ULONG),
        ("pBlobData", ctypes.c_void_p),
    ]


class _PROPVARIANT_BLOB(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("wReserved2", wintypes.WORD),
        ("wReserved3", wintypes.WORD),
        ("blob", _BLOB),
    ]


_QI_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
_ADDREF_FN = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_RELEASE_FN = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_COMPLETED_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)


class _CompletionVtbl(ctypes.Structure):
    _fields_ = [
        ("QueryInterface", _QI_FN),
        ("AddRef", _ADDREF_FN),
        ("Release", _RELEASE_FN),
        ("ActivateCompleted", _COMPLETED_FN),
    ]


class _CompletionObj(ctypes.Structure):
    _fields_ = [("lpVtbl", ctypes.POINTER(_CompletionVtbl))]


def soft_limit_sample(sample: float) -> float:
    """Linear below 0.80 full-scale, smooth `tanh` soft-knee compression up to ±1.0."""
    if sample > _SOFT_KNEE:
        return _SOFT_KNEE + _SOFT_HEADROOM * math.tanh((sample - _SOFT_KNEE) / _SOFT_HEADROOM)
    if sample < -_SOFT_KNEE:
        return -_SOFT_KNEE - _SOFT_HEADROOM * math.tanh((-sample - _SOFT_KNEE) / _SOFT_HEADROOM)
    return sample


def apply_boost_buffer(samples: array.array, gain: float) -> tuple[array.array, float]:
    """Scales a float32 PCM buffer by `gain` with soft limiting; returns `(out, peak)`."""
    tanh = math.tanh
    knee = _SOFT_KNEE
    inv_headroom = 1.0 / _SOFT_HEADROOM
    headroom = _SOFT_HEADROOM
    out = array.array("f")
    out_append = out.append
    peak = 0.0
    for s in samples:
        v = s * gain
        if v > knee:
            v = knee + headroom * tanh((v - knee) * inv_headroom)
        elif v < -knee:
            v = -knee - headroom * tanh((-v - knee) * inv_headroom)
        av = -v if v < 0.0 else v
        if av > peak:
            peak = av
        out_append(v)
    return out, min(1.0, peak)


def _activate_process_loopback(pid: int) -> int | None:
    if not _HAS_PROCESS_LOOPBACK or _mmdevapi is None or pid <= 0:
        return None

    done = threading.Event()
    result_client: list[int | None] = [None]

    unknown_b = bytes(_IID_IUNKNOWN)
    agile_b = bytes(_IID_IAGILE_OBJECT)
    handler_b = bytes(_IID_IACTIVATE_HANDLER)

    def _qi(this, riid, ppv):
        if bytes(riid.contents) in (unknown_b, agile_b, handler_b):
            ppv[0] = this
            return 0
        ppv[0] = None
        return _E_NOINTERFACE

    def _addref(_this):
        return 2

    def _release_cb(_this):
        return 1

    def _completed(_this, op_ptr):
        hr_act = ctypes.c_long()
        unk = ctypes.c_void_p()
        hr = _vcall(
            op_ptr,
            3,
            ctypes.c_long,
            (ctypes.POINTER(ctypes.c_long), ctypes.byref(hr_act)),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(unk)),
        )
        if hr == 0 and hr_act.value == 0 and unk.value:
            result_client[0] = unk.value
        done.set()
        return 0

    vtbl = _CompletionVtbl(
        _QI_FN(_qi),
        _ADDREF_FN(_addref),
        _RELEASE_FN(_release_cb),
        _COMPLETED_FN(_completed),
    )
    obj = _CompletionObj(ctypes.pointer(vtbl))

    act_params = _AUDIOCLIENT_ACTIVATION_PARAMS(
        _AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
        _AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(
            int(pid),
            _PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE,
        ),
    )
    pv = _PROPVARIANT_BLOB(
        _VT_BLOB,
        0,
        0,
        0,
        _BLOB(ctypes.sizeof(act_params), ctypes.addressof(act_params)),
    )

    op_out = ctypes.c_void_p()
    hr = _mmdevapi.ActivateAudioInterfaceAsync(
        _VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
        ctypes.byref(_IID_IAUDIO_CLIENT),
        ctypes.byref(pv),
        ctypes.byref(obj),
        ctypes.byref(op_out),
    )
    if hr != 0:
        return None
    done.wait(timeout=2.0)
    if op_out.value:
        _release(op_out.value)
    return result_client[0]


def _open_default_render_client() -> tuple[int, int, int] | None:
    """Opens a stereo float32 shared-mode `IAudioClient` + `IAudioRenderClient` on the default output."""
    enum_ptr = ctypes.c_void_p()
    hr = _ole32.CoCreateInstance(
        ctypes.byref(_CLSID_MM_DEVICE_ENUMERATOR),
        None,
        CLSCTX_ALL,
        ctypes.byref(_IID_IMM_DEVICE_ENUMERATOR),
        ctypes.byref(enum_ptr),
    )
    if hr != 0 or not enum_ptr.value:
        return None
    dev_ptr = ctypes.c_void_p()
    try:
        hr = _vcall(
            enum_ptr.value,
            4,
            ctypes.c_long,
            (ctypes.c_int, E_RENDER),
            (ctypes.c_int, E_MULTIMEDIA),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(dev_ptr)),
        )
        if hr != 0 or not dev_ptr.value:
            return None
    finally:
        _release(enum_ptr.value)

    client_ptr = ctypes.c_void_p()
    try:
        hr = _vcall(
            dev_ptr.value,
            3,
            ctypes.c_long,
            (ctypes.POINTER(GUID), ctypes.byref(_IID_IAUDIO_CLIENT)),
            (wintypes.DWORD, CLSCTX_ALL),
            (ctypes.c_void_p, None),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(client_ptr)),
        )
        if hr != 0 or not client_ptr.value:
            return None
    finally:
        _release(dev_ptr.value)

    mix_ptr = ctypes.c_void_p()
    sample_rate = 48000
    if _vcall(client_ptr.value, 8, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(mix_ptr))) == 0 and mix_ptr.value:
        try:
            mix_fmt = ctypes.cast(mix_ptr.value, ctypes.POINTER(_WAVEFORMATEX)).contents
            if mix_fmt.nSamplesPerSec:
                sample_rate = int(mix_fmt.nSamplesPerSec)
        finally:
            _ole32.CoTaskMemFree(mix_ptr.value)

    fmt = _WAVEFORMATEX(
        _WAVE_FORMAT_IEEE_FLOAT,
        2,
        sample_rate,
        sample_rate * 8,
        8,
        32,
        0,
    )
    flags = _AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | _AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY
    # 20 ms shared buffer (200,000 * 100 ns) keeps additive boost tight and responsive.
    hr = _vcall(
        client_ptr.value,
        3,
        ctypes.c_long,
        (ctypes.c_int, _AUDCLNT_SHAREMODE_SHARED),
        (wintypes.DWORD, flags),
        (ctypes.c_longlong, 200000),
        (ctypes.c_longlong, 0),
        (ctypes.c_void_p, ctypes.byref(fmt)),
        (ctypes.c_void_p, None),
    )
    if hr != 0:
        _release(client_ptr.value)
        return None

    render_svc = ctypes.c_void_p()
    hr = _vcall(
        client_ptr.value,
        14,
        ctypes.c_long,
        (ctypes.POINTER(GUID), ctypes.byref(_IID_IAUDIO_RENDER_CLIENT)),
        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(render_svc)),
    )
    if hr != 0 or not render_svc.value:
        _release(client_ptr.value)
        return None

    return client_ptr.value, render_svc.value, sample_rate


class _PidBoostWorker:
    """Streams process-loopback audio for one root PID through soft-limited gain to default speakers."""

    def __init__(self, pid: int, gain: float) -> None:
        self.pid = int(pid)
        self.gain = float(gain)
        self.peak = 0.0
        self._stop = threading.Event()
        self._reopen = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"wasapi-boost-{self.pid}",
            daemon=True,
        )
        self._thread.start()

    def set_gain(self, gain: float) -> None:
        self.gain = max(0.0, float(gain))

    def request_reopen(self) -> None:
        self._reopen.set()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=0.30)

    def _run(self) -> None:
        hr = _ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        if hr not in (0, 1, -2147417850):
            return

        while not self._stop.is_set():
            self._reopen.clear()
            if not self._pump_session():
                # Back off briefly if the device or process is transitioning.
                self._stop.wait(0.25)

    def _pump_session(self) -> bool:
        render_bundle = _open_default_render_client()
        if not render_bundle:
            return False
        render_client, render_svc, sample_rate = render_bundle

        cap_client = _activate_process_loopback(self.pid)
        if not cap_client:
            _release(render_svc)
            _release(render_client)
            return False

        cap_svc = ctypes.c_void_p()
        started = False
        try:
            cap_fmt = _WAVEFORMATEX(
                _WAVE_FORMAT_IEEE_FLOAT,
                2,
                sample_rate,
                sample_rate * 8,
                8,
                32,
                0,
            )
            hr = _vcall(
                cap_client,
                3,
                ctypes.c_long,
                (ctypes.c_int, _AUDCLNT_SHAREMODE_SHARED),
                (wintypes.DWORD, _AUDCLNT_STREAMFLAGS_LOOPBACK),
                (ctypes.c_longlong, 200000),
                (ctypes.c_longlong, 0),
                (ctypes.c_void_p, ctypes.byref(cap_fmt)),
                (ctypes.c_void_p, None),
            )
            if hr != 0:
                return False

            hr = _vcall(
                cap_client,
                14,
                ctypes.c_long,
                (ctypes.POINTER(GUID), ctypes.byref(_IID_IAUDIO_CAPTURE_CLIENT)),
                (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(cap_svc)),
            )
            if hr != 0 or not cap_svc.value:
                return False

            buf_frames = wintypes.UINT()
            if _vcall(render_client, 4, ctypes.c_long, (ctypes.POINTER(wintypes.UINT), ctypes.byref(buf_frames))) != 0:
                return False
            max_frames = int(buf_frames.value)

            if _vcall(cap_client, 10, ctypes.c_long) != 0:
                return False
            if _vcall(render_client, 10, ctypes.c_long) != 0:
                _vcall(cap_client, 11, ctypes.c_long)
                return False
            started = True

            pkt = wintypes.UINT()
            pad = wintypes.UINT()
            cdata = ctypes.c_void_p()
            rdata = ctypes.c_void_p()
            nframes = wintypes.UINT()
            flags = wintypes.DWORD()

            while not self._stop.is_set() and not self._reopen.is_set():
                hr = _vcall(cap_svc.value, 5, ctypes.c_long, (ctypes.POINTER(wintypes.UINT), ctypes.byref(pkt)))
                if hr != 0:
                    return False

                had_audio = False
                while pkt.value > 0 and not self._stop.is_set():
                    hr = _vcall(
                        cap_svc.value,
                        3,
                        ctypes.c_long,
                        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(cdata)),
                        (ctypes.POINTER(wintypes.UINT), ctypes.byref(nframes)),
                        (ctypes.POINTER(wintypes.DWORD), ctypes.byref(flags)),
                        (ctypes.c_void_p, None),
                        (ctypes.c_void_p, None),
                    )
                    if hr != 0:
                        return False
                    frames = int(nframes.value)
                    try:
                        if frames > 0:
                            is_silent = bool(flags.value & _AUDCLNT_BUFFERFLAGS_SILENT)
                            # Native session already plays 1.0x; render the extra (gain - 1.0)x boost.
                            extra_gain = max(0.0, self.gain - 1.0)
                            if is_silent or extra_gain <= 0.005 or not cdata.value:
                                self.peak *= 0.6
                            else:
                                n_floats = frames * 2
                                raw_bytes = ctypes.string_at(cdata.value, n_floats * 4)
                                in_arr = array.array("f")
                                in_arr.frombytes(raw_bytes)
                                out_arr, pkt_peak = apply_boost_buffer(in_arr, extra_gain)
                                self.peak = pkt_peak
                                had_audio = True

                                hr_pad = _vcall(
                                    render_client,
                                    6,
                                    ctypes.c_long,
                                    (ctypes.POINTER(wintypes.UINT), ctypes.byref(pad)),
                                )
                                if hr_pad == _AUDCLNT_E_DEVICE_INVALIDATED or hr_pad != 0:
                                    return False
                                avail = max_frames - int(pad.value)
                                write_frames = min(frames, avail)
                                if write_frames > 0:
                                    hr_gb = _vcall(
                                        render_svc,
                                        3,
                                        ctypes.c_long,
                                        (wintypes.UINT, write_frames),
                                        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(rdata)),
                                    )
                                    if hr_gb == 0 and rdata.value:
                                        out_bytes = out_arr[: write_frames * 2].tobytes()
                                        ctypes.memmove(rdata.value, out_bytes, len(out_bytes))
                                        _vcall(
                                            render_svc,
                                            4,
                                            ctypes.c_long,
                                            (wintypes.UINT, write_frames),
                                            (wintypes.DWORD, 0),
                                        )
                                    elif hr_gb == _AUDCLNT_E_DEVICE_INVALIDATED:
                                        return False
                    finally:
                        _vcall(cap_svc.value, 4, ctypes.c_long, (wintypes.UINT, frames))

                    if _vcall(cap_svc.value, 5, ctypes.c_long, (ctypes.POINTER(wintypes.UINT), ctypes.byref(pkt))) != 0:
                        return False

                if not had_audio:
                    self.peak *= 0.75
                    if self.peak < 0.01:
                        self.peak = 0.0
                    time.sleep(0.006)
                else:
                    time.sleep(0.003)

            return True
        except Exception as exc:
            print(f"[volume-mixer] booster worker error (pid={self.pid}): {exc}", file=sys.stderr)
            return False
        finally:
            if started:
                try:
                    _vcall(render_client, 11, ctypes.c_long)
                except Exception:
                    pass
                try:
                    _vcall(cap_client, 11, ctypes.c_long)
                except Exception:
                    pass
            _release(cap_svc.value)
            _release(cap_client)
            _release(render_svc)
            _release(render_client)


class AudioBooster(Protocol):
    """Protocol implemented by `WasapiBooster` and fake boosters in unit tests."""

    @property
    def supported(self) -> bool: ...
    def sync(self, targets: dict[str, tuple[tuple[int, ...], float]], device_id: str | None) -> None: ...
    def get_peak(self, app_key: str) -> float: ...
    def stop_all(self) -> None: ...


class WasapiBooster:
    """Manages per-app WASAPI process-loopback boost workers with automatic device-switch recovery."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Maps app_key -> {pid: _PidBoostWorker}
        self._workers: dict[str, dict[int, _PidBoostWorker]] = {}
        self._last_device_id: str | None = None

    @property
    def supported(self) -> bool:
        return _HAS_PROCESS_LOOPBACK

    def sync(self, targets: dict[str, tuple[tuple[int, ...], float]], device_id: str | None) -> None:
        """Reconciles running boost workers against the desired `{app_key: (pids, gain)}` map."""
        if not _HAS_PROCESS_LOOPBACK:
            return
        to_stop: list[_PidBoostWorker] = []
        with self._lock:
            device_changed = (
                self._last_device_id is not None
                and device_id is not None
                and device_id != self._last_device_id
            )
            if device_id is not None:
                self._last_device_id = device_id

            # Stop workers for apps no longer boosted.
            for app_key in list(self._workers):
                if app_key not in targets:
                    to_stop.extend(self._workers.pop(app_key).values())

            # Update or spawn workers for boosted apps.
            for app_key, (raw_pids, gain) in targets.items():
                root_pids = prune_child_pids(raw_pids)
                if not root_pids or gain <= 1.001:
                    if app_key in self._workers:
                        to_stop.extend(self._workers.pop(app_key).values())
                    continue
                bucket = self._workers.setdefault(app_key, {})
                desired = set(root_pids)
                for pid in list(bucket):
                    if pid not in desired:
                        to_stop.append(bucket.pop(pid))
                for pid in root_pids:
                    worker = bucket.get(pid)
                    if worker is None:
                        bucket[pid] = _PidBoostWorker(pid, gain)
                    else:
                        worker.set_gain(gain)
                        if device_changed:
                            worker.request_reopen()

        for worker in to_stop:
            worker.stop()

    def get_peak(self, app_key: str) -> float:
        with self._lock:
            bucket = self._workers.get(app_key)
            if not bucket:
                return 0.0
            return max((w.peak for w in bucket.values()), default=0.0)

    def stop_all(self) -> None:
        with self._lock:
            workers = [w for bucket in self._workers.values() for w in bucket.values()]
            self._workers.clear()
        for worker in workers:
            worker.stop()
