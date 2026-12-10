"""Pure standard-library Windows Core Audio (WASAPI) COM interface for per-app audio control.

Uses `ctypes` vtable calls against `ole32`, `kernel32`, `shlwapi`, and `version` with zero
third-party dependencies so the plugin starts immediately under Fenn's bundled Python runtime.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import threading
from typing import Callable, Protocol
import xml.etree.ElementTree as ET


COINIT_MULTITHREADED = 0x0
CLSCTX_ALL = 23
STGM_READ = 0
E_RENDER = 0
E_MULTIMEDIA = 1
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

SESSION_STATE_INACTIVE = 0
SESSION_STATE_ACTIVE = 1
SESSION_STATE_EXPIRED = 2

_HR_NOT_FOUND = -2147023728  # 0x80070490


class GUID(ctypes.Structure):
    """Win32 COM GUID structure."""

    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, raw: str) -> "GUID":
        """Parses a brace-delimited GUID string into a ctypes `GUID`."""
        parts = raw.strip("{}").split("-")
        tail = bytes.fromhex(parts[3] + parts[4])
        return cls(
            int(parts[0], 16),
            int(parts[1], 16),
            int(parts[2], 16),
            (ctypes.c_ubyte * 8)(*tail),
        )

    def as_hex(self) -> str:
        """Returns a normalised lowercase hexadecimal string."""
        tail = bytes(self.Data4).hex()
        return f"{self.Data1:08x}{self.Data2:04x}{self.Data3:04x}{tail}"


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class _PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("wReserved2", wintypes.WORD),
        ("wReserved3", wintypes.WORD),
        ("val", ctypes.c_void_p),
        ("extra", ctypes.c_void_p),
    ]


_IID_IUNKNOWN = GUID.from_str("{00000000-0000-0000-C000-000000000046}")
_IID_IAGILE_OBJECT = GUID.from_str("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
_CLSID_MM_DEVICE_ENUMERATOR = GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
_IID_IMM_DEVICE_ENUMERATOR = GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
_IID_IMM_NOTIFICATION_CLIENT = GUID.from_str("{7991EEC9-7E89-4D85-8390-6C703CEC60C0}")
_IID_IAUDIO_ENDPOINT_VOLUME = GUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")
_IID_IAUDIO_ENDPOINT_VOLUME_CALLBACK = GUID.from_str("{657804FA-D6AD-4496-8A60-352752AF4F89}")
_IID_IAUDIO_METER_INFORMATION = GUID.from_str("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
_IID_IAUDIO_SESSION_MANAGER2 = GUID.from_str("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
_IID_IAUDIO_SESSION_CONTROL2 = GUID.from_str("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
_IID_ISIMPLE_AUDIO_VOLUME = GUID.from_str("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
_PKEY_DEVICE_FRIENDLY_NAME = _PROPERTYKEY(
    GUID.from_str("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14
)
_OWN_PID = os.getpid()
_E_NOINTERFACE = -2147467262  # 0x80004002

_ole32 = ctypes.windll.ole32
_kernel32 = ctypes.windll.kernel32
_shlwapi = ctypes.windll.shlwapi
_version = ctypes.windll.version

_ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_ole32.CoInitializeEx.restype = ctypes.c_long
_ole32.CoCreateInstance.argtypes = [
    ctypes.POINTER(GUID),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
_ole32.CoCreateInstance.restype = ctypes.c_long
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_ole32.CoTaskMemFree.restype = None
_ole32.PropVariantClear.argtypes = [ctypes.c_void_p]
_ole32.PropVariantClear.restype = ctypes.c_long

_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_shlwapi.SHLoadIndirectString.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    wintypes.UINT,
    ctypes.c_void_p,
]
_shlwapi.SHLoadIndirectString.restype = ctypes.c_long

_version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
_version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
_version.GetFileVersionInfoW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
]
_version.GetFileVersionInfoW.restype = wintypes.BOOL
_version.VerQueryValueW.argtypes = [
    ctypes.c_void_p,
    wintypes.LPCWSTR,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.UINT),
]
_version.VerQueryValueW.restype = wintypes.BOOL


_KNOWN_EXE_NAMES = {
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "firefox": "Firefox",
    "brave": "Brave",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "discord": "Discord",
    "spotify": "Spotify",
    "code": "VS Code",
    "fenn": "Fenn",
    "vlc": "VLC Media Player",
    "steam": "Steam",
    "obs64": "OBS Studio",
    "teams": "Microsoft Teams",
    "ms-teams": "Microsoft Teams",
    "slack": "Slack",
    "zoom": "Zoom",
    "whatsapp": "WhatsApp",
    "windowsterminal": "Terminal",
}

_VERSION_INFO_CACHE: dict[str, str | None] = {}


@dataclass(frozen=True)
class RawSession:
    """Snapshot of a grouped application audio stream from WASAPI."""

    app_key: str
    display_name: str
    exe_path: str | None
    icon_resource: str | None
    state: int
    volume: float
    muted: bool
    peak: float
    is_system_sounds: bool
    pids: tuple[int, ...] = ()
    session_count: int = 1


@dataclass(frozen=True)
class RawEndpoint:
    """Snapshot of the active Windows default playback device and its app streams."""

    device_id: str | None
    device_name: str
    master_volume: float
    master_muted: bool
    master_peak: float
    sessions: list[RawSession]


class AudioBackend(Protocol):
    """Protocol implemented by `WasapiMixer` and fake backends in unit tests."""

    def read_snapshot(self) -> RawEndpoint: ...
    def set_master_volume(self, level: float) -> bool: ...
    def set_master_muted(self, muted: bool) -> bool: ...
    def set_app_volume(self, app_key: str, level: float) -> bool: ...
    def set_app_muted(self, app_key: str, muted: bool) -> bool: ...


def _vcall(ptr: int, index: int, restype, *args):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p)).contents.value
    fn_addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
    argtypes = [ctypes.c_void_p] + [t for t, _ in args]
    values = [ptr] + [v for _, v in args]
    return ctypes.WINFUNCTYPE(restype, *argtypes)(fn_addr)(*values)


def _release(ptr: int | None) -> None:
    if ptr:
        _vcall(ptr, 2, wintypes.ULONG)


def _qi(ptr: int, iid: GUID) -> int:
    out = ctypes.c_void_p()
    hr = _vcall(
        ptr,
        0,
        ctypes.c_long,
        (ctypes.POINTER(GUID), ctypes.byref(iid)),
        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(out)),
    )
    if hr != 0 or not out.value:
        raise OSError(f"QueryInterface failed: 0x{hr & 0xFFFFFFFF:08X}")
    return out.value


def _cotask_str(ptr_value: ctypes.c_wchar_p) -> str:
    try:
        return ptr_value.value or ""
    finally:
        if ptr_value:
            _ole32.CoTaskMemFree(ptr_value)


def _resolve_indirect_string(raw: str) -> str:
    if not raw or not raw.startswith("@"):
        return raw.strip()
    buf = ctypes.create_unicode_buffer(512)
    if _shlwapi.SHLoadIndirectString(raw, buf, len(buf), None) == 0 and buf.value:
        return buf.value.strip()
    return ""


def _process_exe_path(pid: int) -> str | None:
    if pid <= 0:
        return None
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        _kernel32.CloseHandle(handle)
    return None


# Embedded browser and helper processes that play audio on behalf of another app.
_HELPER_EXES = frozenset({
    "msedgewebview2.exe", "cefsharp.browsersubprocess.exe", "crashpad_handler.exe",
    "chrome_crashpad_handler.exe", "qtwebengineprocess.exe", "webview2.exe",
})
# System processes that start apps; an app is never grouped under these.
_LAUNCHER_EXES = frozenset({
    "explorer.exe", "svchost.exe", "services.exe", "sihost.exe", "runtimebroker.exe", "wininit.exe", "dllhost.exe",
})

TH32CS_SNAPPROCESS = 0x2


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


_kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32FirstW.restype = wintypes.BOOL
_kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
_kernel32.Process32NextW.restype = wintypes.BOOL


def _process_table() -> dict[int, tuple[int, str]]:
    """Maps every running pid to (parent pid, lower-case exe name)."""
    table: dict[int, tuple[int, str]] = {}
    snap = _kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == wintypes.HANDLE(-1).value:
        return table
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = _kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
            ok = _kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snap)
    return table


def _owner_pid(pid: int, table: dict[int, tuple[int, str]]) -> int:
    """The app a session really belongs to: walks up from `pid` past helper processes
    (Cider's WebView2 audio service maps to Cider.exe), stopping at system launchers."""
    current = pid
    for _ in range(32):
        entry = table.get(current)
        if entry is None or entry[1] not in _HELPER_EXES or entry[0] == current:
            break
        parent = table.get(entry[0])
        if parent is None or parent[1] in _LAUNCHER_EXES:
            break
        current = entry[0]
    return current


def prune_child_pids(pids: tuple[int, ...] | list[int]) -> tuple[int, ...]:
    """Removes PIDs whose ancestor is already present in `pids` so process-tree loopback never double-captures."""
    unique = [int(p) for p in dict.fromkeys(pids) if p and int(p) > 0 and int(p) != _OWN_PID]
    if len(unique) <= 1:
        return tuple(unique)
    table = _process_table()
    pid_set = set(unique)
    roots: list[int] = []
    for pid in unique:
        cur = pid
        has_ancestor = False
        for _ in range(32):
            entry = table.get(cur)
            if entry is None or entry[0] == cur or entry[0] <= 0:
                break
            cur = entry[0]
            if cur in pid_set:
                has_ancestor = True
                break
        if not has_ancestor:
            roots.append(pid)
    return tuple(roots or unique[:1])


def _owning_exe(pid: int, exe_path: str | None) -> str | None:
    """`exe_path`, or the owning app's exe when `pid` is a helper process (snapshot taken only then)."""
    if not exe_path or Path(exe_path).name.lower() not in _HELPER_EXES:
        return exe_path
    owner = _owner_pid(pid, _process_table())
    return (_process_exe_path(owner) if owner != pid else None) or exe_path


def _pe_friendly_name(exe_path: str) -> str | None:
    if exe_path in _VERSION_INFO_CACHE:
        return _VERSION_INFO_CACHE[exe_path]

    result: str | None = None
    dummy = wintypes.DWORD()
    size = _version.GetFileVersionInfoSizeW(exe_path, ctypes.byref(dummy))
    if size:
        buf = ctypes.create_string_buffer(size)
        if _version.GetFileVersionInfoW(exe_path, 0, size, buf):
            codepages: list[str] = []
            trans_ptr = ctypes.c_void_p()
            trans_len = wintypes.UINT()
            if (
                _version.VerQueryValueW(
                    buf,
                    r"\VarFileInfo\Translation",
                    ctypes.byref(trans_ptr),
                    ctypes.byref(trans_len),
                )
                and trans_ptr.value
                and trans_len.value >= 4
            ):
                count = trans_len.value // 4
                pairs = ctypes.cast(trans_ptr.value, ctypes.POINTER(wintypes.WORD * (count * 2))).contents
                for i in range(count):
                    lang = pairs[i * 2]
                    cp = pairs[i * 2 + 1]
                    codepages.append(f"{lang:04x}{cp:04x}")
            for fallback in ("040904b0", "080904b0", "040904e4", "000004b0"):
                if fallback not in codepages:
                    codepages.append(fallback)

            for cp_str in codepages:
                for field in ("FileDescription", "ProductName"):
                    val_ptr = ctypes.c_void_p()
                    val_len = wintypes.UINT()
                    sub = rf"\StringFileInfo\{cp_str}\{field}"
                    if (
                        _version.VerQueryValueW(buf, sub, ctypes.byref(val_ptr), ctypes.byref(val_len))
                        and val_ptr.value
                        and val_len.value > 1
                    ):
                        candidate = ctypes.wstring_at(val_ptr.value).strip()
                        if candidate and not candidate.lower().endswith(".exe"):
                            result = candidate
                            break
                if result:
                    break

    _VERSION_INFO_CACHE[exe_path] = result
    return result


def _appx_display_name(exe_path: str) -> str | None:
    if "\\windowsapps\\" not in exe_path.lower():
        return None
    folder = Path(exe_path).parent
    for candidate_dir in (folder, folder.parent):
        manifest = candidate_dir / "AppxManifest.xml"
        if manifest.is_file():
            try:
                root = ET.fromstring(manifest.read_text(encoding="utf-8", errors="ignore"))
                for elem in root.iter():
                    if elem.tag.endswith("DisplayName") and elem.text:
                        text = elem.text.strip()
                        if text and not text.lower().startswith("ms-resource:"):
                            return text
            except ET.ParseError:
                return None
            break
    return None


def _friendly_app_name(raw_display_name: str, exe_path: str | None, is_system_sounds: bool, pid: int) -> str:
    if is_system_sounds:
        return raw_display_name or "System Sounds"

    if raw_display_name:
        clean = raw_display_name.strip()
        if clean and not clean.lower().endswith(".exe"):
            return clean

    if exe_path:
        stem = Path(exe_path).stem
        if stem.lower() in _KNOWN_EXE_NAMES:
            return _KNOWN_EXE_NAMES[stem.lower()]
        appx_name = _appx_display_name(exe_path)
        if appx_name:
            return appx_name
        pe_name = _pe_friendly_name(exe_path)
        if pe_name:
            return pe_name
        cleaned = re.sub(r"[_-]+", " ", stem).strip()
        return cleaned.title() if cleaned else stem

    return f"Audio Stream ({pid})" if pid else "System Audio"


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return cleaned[:24] or "app"


_VERSION_SEGMENT_RE = re.compile(r"^(?:app[-_]?|v)?\d+(?:\.\d+)+$", re.IGNORECASE)
_APPX_PKG_RE = re.compile(r"^([^_]+)_[\d.]+_[^_]+(__[a-z0-9]+)$", re.IGNORECASE)


def _canonical_exe_token(exe_path: str) -> str:
    """Normalises updater/Store version segments out of `exe_path` so pins survive app updates."""
    norm = os.path.normcase(os.path.normpath(exe_path))
    parts = list(Path(norm).parts)
    cleaned: list[str] = []
    for part in parts:
        if _VERSION_SEGMENT_RE.match(part):
            continue
        m = _APPX_PKG_RE.match(part)
        if m:
            cleaned.append(f"{m.group(1)}{m.group(2)}")
            continue
        cleaned.append(part)
    return "/".join(cleaned)


def _make_app_key(
    is_system_sounds: bool,
    exe_path: str | None,
    group_guid_hex: str,
    raw_name: str,
    session_id: str,
) -> str:
    if is_system_sounds:
        return "system-sounds"
    if exe_path:
        stem = Path(exe_path).stem
        canon = _canonical_exe_token(exe_path)
        digest = hashlib.sha1(canon.encode("utf-8")).hexdigest()[:8]
        return f"app:{_slug(stem)}:{digest}"
    token = session_id or raw_name or group_guid_hex or "unknown"
    digest = hashlib.sha1(token.encode("utf-8")).hexdigest()[:10]
    return f"stream:{_slug(raw_name or 'audio')}:{digest}"


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


class WasapiMixer:
    """Thread-safe Core Audio WASAPI controller scoped to the active COM apartment."""

    def __init__(self) -> None:
        self._com_ready = False

    def _ensure_com(self) -> None:
        if self._com_ready:
            return
        hr = _ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        # S_OK (0), S_FALSE (1), or RPC_E_CHANGED_MODE (0x80010106 as signed int32 -2147417850)
        if hr in (0, 1, -2147417850):
            self._com_ready = True
            return
        raise OSError(f"CoInitializeEx failed: 0x{hr & 0xFFFFFFFF:08X}")

    def _default_render_device(self) -> int | None:
        self._ensure_com()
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
        try:
            dev_ptr = ctypes.c_void_p()
            hr = _vcall(
                enum_ptr.value,
                4,
                ctypes.c_long,
                (ctypes.c_int, E_RENDER),
                (ctypes.c_int, E_MULTIMEDIA),
                (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(dev_ptr)),
            )
            if hr == _HR_NOT_FOUND or hr != 0 or not dev_ptr.value:
                return None
            return dev_ptr.value
        finally:
            _release(enum_ptr.value)

    @staticmethod
    def _device_metadata(dev: int) -> tuple[str | None, str]:
        dev_id: str | None = None
        id_ptr = ctypes.c_wchar_p()
        if _vcall(dev, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(id_ptr))) == 0:
            dev_id = _cotask_str(id_ptr) or None

        dev_name = "Default Output"
        ps_ptr = ctypes.c_void_p()
        if (
            _vcall(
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
                pv = _PROPVARIANT()
                hr = _vcall(
                    ps_ptr.value,
                    5,
                    ctypes.c_long,
                    (ctypes.POINTER(_PROPERTYKEY), ctypes.byref(_PKEY_DEVICE_FRIENDLY_NAME)),
                    (ctypes.POINTER(_PROPVARIANT), ctypes.byref(pv)),
                )
                if hr == 0 and pv.vt == 31 and pv.val:
                    dev_name = ctypes.wstring_at(pv.val)
                _ole32.PropVariantClear(ctypes.byref(pv))
            finally:
                _release(ps_ptr.value)
        return dev_id, dev_name

    @staticmethod
    def _activate(dev: int, iid: GUID) -> int | None:
        out = ctypes.c_void_p()
        hr = _vcall(
            dev,
            3,
            ctypes.c_long,
            (ctypes.POINTER(GUID), ctypes.byref(iid)),
            (wintypes.DWORD, CLSCTX_ALL),
            (ctypes.c_void_p, None),
            (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(out)),
        )
        return out.value if hr == 0 and out.value else None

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
            _release(dev)

    def _read_master_volume(self, dev: int) -> tuple[float, bool]:
        ep = self._activate(dev, _IID_IAUDIO_ENDPOINT_VOLUME)
        if not ep:
            return 0.0, False
        try:
            vol = ctypes.c_float()
            muted = ctypes.c_int()
            _vcall(ep, 9, ctypes.c_long, (ctypes.POINTER(ctypes.c_float), ctypes.byref(vol)))
            _vcall(ep, 15, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(muted)))
            return _clamp01(vol.value), bool(muted.value)
        finally:
            _release(ep)

    def _read_master_peak(self, dev: int) -> float:
        meter = self._activate(dev, _IID_IAUDIO_METER_INFORMATION)
        if not meter:
            return 0.0
        try:
            peak = ctypes.c_float()
            _vcall(meter, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_float), ctypes.byref(peak)))
            return _clamp01(peak.value)
        finally:
            _release(meter)

    def _iter_device_sessions(self, dev: int):
        mgr = self._activate(dev, _IID_IAUDIO_SESSION_MANAGER2)
        if not mgr:
            return
        try:
            se = ctypes.c_void_p()
            if _vcall(mgr, 5, ctypes.c_long, (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(se))) != 0 or not se.value:
                return
            try:
                count = ctypes.c_int()
                if _vcall(se.value, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(count))) != 0:
                    return
                for idx in range(count.value):
                    sc = ctypes.c_void_p()
                    if (
                        _vcall(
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
                _release(se.value)
        finally:
            _release(mgr)

    def _inspect_session(self, sc: int):
        sc2 = sav = meter = None
        try:
            sc2 = _qi(sc, _IID_IAUDIO_SESSION_CONTROL2)
            sav = _qi(sc, _IID_ISIMPLE_AUDIO_VOLUME)
            meter = _qi(sc, _IID_IAUDIO_METER_INFORMATION)

            state = ctypes.c_int()
            _vcall(sc, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(state)))
            if state.value == SESSION_STATE_EXPIRED:
                return None

            dn_p = ctypes.c_wchar_p()
            _vcall(sc, 4, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(dn_p)))
            raw_dn = _cotask_str(dn_p)
            resolved_dn = _resolve_indirect_string(raw_dn) if raw_dn.startswith("@") else raw_dn.strip()

            ip_p = ctypes.c_wchar_p()
            _vcall(sc, 6, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(ip_p)))
            icon_res = _cotask_str(ip_p) or None

            grp = GUID()
            _vcall(sc, 8, ctypes.c_long, (ctypes.POINTER(GUID), ctypes.byref(grp)))

            sid_p = ctypes.c_wchar_p()
            _vcall(sc2, 12, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(sid_p)))
            sid = _cotask_str(sid_p)

            pid = ctypes.c_uint32()
            _vcall(sc2, 14, ctypes.c_long, (ctypes.POINTER(ctypes.c_uint32), ctypes.byref(pid)))
            if pid.value == _OWN_PID:
                return None
            is_sys = _vcall(sc2, 15, ctypes.c_long) == 0

            vol = ctypes.c_float()
            muted = ctypes.c_int()
            peak = ctypes.c_float()
            _vcall(sav, 4, ctypes.c_long, (ctypes.POINTER(ctypes.c_float), ctypes.byref(vol)))
            _vcall(sav, 6, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(muted)))
            _vcall(meter, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_float), ctypes.byref(peak)))

            exe_path = None if is_sys else _process_exe_path(pid.value)
            owner_exe = _owning_exe(pid.value, exe_path)
            if owner_exe != exe_path:
                # The helper's own name and icon ("Microsoft Edge WebView2") would hide the real app.
                exe_path, resolved_dn, icon_res = owner_exe, "", None
            display_name = _friendly_app_name(resolved_dn, exe_path, is_sys, pid.value)
            app_key = _make_app_key(is_sys, exe_path, grp.as_hex(), resolved_dn, sid)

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
            _release(meter)
            _release(sav)
            _release(sc2)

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
                _release(sc)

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
                    session_count=len(items),
                )
            )
        return sessions

    def set_master_volume(self, level: float) -> bool:
        """Sets master playback endpoint scalar volume in `[0.0, 1.0]`."""
        dev = self._default_render_device()
        if not dev:
            return False
        try:
            ep = self._activate(dev, _IID_IAUDIO_ENDPOINT_VOLUME)
            if not ep:
                return False
            try:
                hr = _vcall(
                    ep,
                    7,
                    ctypes.c_long,
                    (ctypes.c_float, _clamp01(level)),
                    (ctypes.c_void_p, None),
                )
                return hr == 0
            finally:
                _release(ep)
        finally:
            _release(dev)

    def set_master_muted(self, muted: bool) -> bool:
        """Sets master playback endpoint mute flag."""
        dev = self._default_render_device()
        if not dev:
            return False
        try:
            ep = self._activate(dev, _IID_IAUDIO_ENDPOINT_VOLUME)
            if not ep:
                return False
            try:
                hr = _vcall(
                    ep,
                    14,
                    ctypes.c_long,
                    (ctypes.c_int, 1 if muted else 0),
                    (ctypes.c_void_p, None),
                )
                return hr == 0
            finally:
                _release(ep)
        finally:
            _release(dev)

    @staticmethod
    def _quick_session_key(sc: int) -> str | None:
        """Resolves a session's `app_key` with minimal COM/Win32 work for fast drag updates."""
        sc2 = None
        try:
            sc2 = _qi(sc, _IID_IAUDIO_SESSION_CONTROL2)
            state = ctypes.c_int()
            _vcall(sc, 3, ctypes.c_long, (ctypes.POINTER(ctypes.c_int), ctypes.byref(state)))
            if state.value == SESSION_STATE_EXPIRED:
                return None

            is_sys = _vcall(sc2, 15, ctypes.c_long) == 0
            if is_sys:
                return "system-sounds"

            pid = ctypes.c_uint32()
            _vcall(sc2, 14, ctypes.c_long, (ctypes.POINTER(ctypes.c_uint32), ctypes.byref(pid)))
            if pid.value == _OWN_PID:
                return None
            exe_path = _owning_exe(pid.value, _process_exe_path(pid.value))
            if exe_path:
                return _make_app_key(False, exe_path, "", "", "")

            dn_p = ctypes.c_wchar_p()
            _vcall(sc, 4, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(dn_p)))
            raw_dn = _cotask_str(dn_p)
            resolved_dn = _resolve_indirect_string(raw_dn) if raw_dn.startswith("@") else raw_dn.strip()

            grp = GUID()
            _vcall(sc, 8, ctypes.c_long, (ctypes.POINTER(GUID), ctypes.byref(grp)))

            sid_p = ctypes.c_wchar_p()
            _vcall(sc2, 12, ctypes.c_long, (ctypes.POINTER(ctypes.c_wchar_p), ctypes.byref(sid_p)))
            sid = _cotask_str(sid_p)
            return _make_app_key(False, None, grp.as_hex(), resolved_dn, sid)
        except OSError:
            return None
        finally:
            _release(sc2)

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
                    sav = _qi(sc, _IID_ISIMPLE_AUDIO_VOLUME)
                    try:
                        if _vcall(sav, method_index, ctypes.c_long, (arg_type, arg_val), (ctypes.c_void_p, None)) == 0:
                            changed = True
                    finally:
                        _release(sav)
                except OSError:
                    continue
                finally:
                    _release(sc)
        finally:
            _release(dev)
        return changed

    def set_app_volume(self, app_key: str, level: float) -> bool:
        """Sets volume across all active WASAPI sessions belonging to `app_key`."""
        return self._mutate_app_sessions(app_key, 3, ctypes.c_float, _clamp01(level))

    def set_app_muted(self, app_key: str, muted: bool) -> bool:
        """Sets mute across all active WASAPI sessions belonging to `app_key`."""
        return self._mutate_app_sessions(app_key, 5, ctypes.c_int, 1 if muted else 0)

    def start_watcher(self, on_change: Callable[[str], None]) -> None:
        """Registers native WASAPI COM callbacks for instant external volume & device change notifications."""
        if getattr(self, "_watcher", None) is not None:
            return
        watcher = _WasapiEventWatcher(on_change)
        if watcher.start():
            self._watcher = watcher

    def stop_watcher(self) -> None:
        """Unregisters WASAPI COM callbacks and releases notification resources."""
        watcher = getattr(self, "_watcher", None)
        if watcher is not None:
            self._watcher = None
            watcher.stop()


# Native COM event callbacks (IAudioEndpointVolumeCallback + IMMNotificationClient)

_QI_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
_ADDREF_FN = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_RELEASE_FN = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)
_VOL_NOTIFY_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
_DEV_STATE_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.DWORD)
_DEV_ID_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR)
_DEV_DEFAULT_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR)
_DEV_PROP_FN = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.LPCWSTR, _PROPERTYKEY)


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


class _WasapiEventWatcher:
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
        hr = _ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        if hr not in (0, 1, -2147417850):
            self._ready_ev.set()
            return

        enum_ptr = ctypes.c_void_p()
        hr = _ole32.CoCreateInstance(
            ctypes.byref(_CLSID_MM_DEVICE_ENUMERATOR),
            None,
            CLSCTX_ALL,
            ctypes.byref(_IID_IMM_DEVICE_ENUMERATOR),
            ctypes.byref(enum_ptr),
        )
        if hr != 0 or not enum_ptr.value:
            self._ready_ev.set()
            return

        unknown_bytes = bytes(_IID_IUNKNOWN)
        agile_bytes = bytes(_IID_IAGILE_OBJECT)
        vol_cb_bytes = bytes(_IID_IAUDIO_ENDPOINT_VOLUME_CALLBACK)
        notif_bytes = bytes(_IID_IMM_NOTIFICATION_CLIENT)

        def _vol_qi(this, riid, ppv):
            if bytes(riid.contents) in (unknown_bytes, agile_bytes, vol_cb_bytes):
                ppv[0] = this
                return 0
            ppv[0] = None
            return _E_NOINTERFACE

        def _notif_qi(this, riid, ppv):
            if bytes(riid.contents) in (unknown_bytes, agile_bytes, notif_bytes):
                ppv[0] = this
                return 0
            ppv[0] = None
            return _E_NOINTERFACE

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
                    _vcall(ep_ptr, 4, ctypes.c_long, (ctypes.c_void_p, ctypes.addressof(vol_obj)))
                except Exception:
                    pass
                _release(ep_ptr)
                ep_ptr = None

        def _bind_endpoint() -> None:
            nonlocal ep_ptr
            _unbind_endpoint()
            dev_ptr = ctypes.c_void_p()
            if (
                _vcall(
                    enum_ptr.value,
                    4,
                    ctypes.c_long,
                    (ctypes.c_int, E_RENDER),
                    (ctypes.c_int, E_MULTIMEDIA),
                    (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(dev_ptr)),
                )
                != 0
                or not dev_ptr.value
            ):
                return
            try:
                ep = WasapiMixer._activate(dev_ptr.value, _IID_IAUDIO_ENDPOINT_VOLUME)
                if ep:
                    if _vcall(ep, 3, ctypes.c_long, (ctypes.c_void_p, ctypes.addressof(vol_obj))) == 0:
                        ep_ptr = ep
                    else:
                        _release(ep)
            finally:
                _release(dev_ptr.value)

        notif_registered = (
            _vcall(enum_ptr.value, 6, ctypes.c_long, (ctypes.c_void_p, ctypes.addressof(notif_obj))) == 0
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
                    _vcall(enum_ptr.value, 7, ctypes.c_long, (ctypes.c_void_p, ctypes.addressof(notif_obj)))
                except Exception:
                    pass
            _release(enum_ptr.value)
