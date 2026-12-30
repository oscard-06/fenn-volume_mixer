"""Which app a sound belongs to: its process, executable, name and a key that survives updates."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
OWN_PID = os.getpid()

_kernel32 = ctypes.windll.kernel32
_shlwapi = ctypes.windll.shlwapi
_version = ctypes.windll.version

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


def resolve_indirect_string(raw: str) -> str:
    if not raw or not raw.startswith("@"):
        return raw.strip()
    buf = ctypes.create_unicode_buffer(512)
    if _shlwapi.SHLoadIndirectString(raw, buf, len(buf), None) == 0 and buf.value:
        return buf.value.strip()
    return ""


def process_exe_path(pid: int) -> str | None:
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
    "discord_media.exe",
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


def process_table() -> dict[int, tuple[int, str]]:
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


def owner_pid(pid: int, table: dict[int, tuple[int, str]]) -> int:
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
    unique = [int(p) for p in dict.fromkeys(pids) if p and int(p) > 0 and int(p) != OWN_PID]
    if len(unique) <= 1:
        return tuple(unique)
    table = process_table()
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


def owning_exe(pid: int, exe_path: str | None) -> str | None:
    """`exe_path`, or the owning app's exe when `pid` is a helper process (snapshot taken only then)."""
    if not exe_path or Path(exe_path).name.lower() not in _HELPER_EXES:
        return exe_path
    owner = owner_pid(pid, process_table())
    return (process_exe_path(owner) if owner != pid else None) or exe_path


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


def friendly_app_name(raw_display_name: str, exe_path: str | None, is_system_sounds: bool, pid: int) -> str:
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


def make_app_key(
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
