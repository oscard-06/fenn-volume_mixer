"""Pure standard-library Windows app icon extraction and disk caching (`FENN_DATA_DIR/icons`).

Extracts real 32-bit ARGB PNG icons from:
1. Application executables (`PrivateExtractIconsW` / `SHGetFileInfoW`).
2. MSIX / Store `AppxManifest.xml` logo assets (`WindowsApps` packages).
3. Indirect WASAPI icon resources such as `@%SystemRoot%\\System32\\AudioSrv.Dll,-203`.

Falls back to curated Phosphor icons only when no image resource exists on disk.
"""

from __future__ import annotations

import colorsys
import ctypes
from ctypes import wintypes
import hashlib
import os
from pathlib import Path
import shutil
import struct
import xml.etree.ElementTree as ET
import zlib


_user32 = ctypes.windll.user32
_gdi32 = ctypes.windll.gdi32
_shell32 = ctypes.windll.shell32

_SHGFI_ICON = 0x000000100
_SHGFI_LARGEICON = 0x000000000
_BI_RGB = 0
_DIB_RGB_COLORS = 0

_user32.PrivateExtractIconsW.argtypes = [
    wintypes.LPCWSTR,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(wintypes.UINT),
    wintypes.UINT,
    wintypes.UINT,
]
_user32.PrivateExtractIconsW.restype = wintypes.UINT
_user32.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_user32.GetIconInfo.restype = wintypes.BOOL
_user32.DestroyIcon.argtypes = [ctypes.c_void_p]
_user32.DestroyIcon.restype = wintypes.BOOL
_user32.GetDC.argtypes = [ctypes.c_void_p]
_user32.GetDC.restype = ctypes.c_void_p
_user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_user32.ReleaseDC.restype = ctypes.c_int

_gdi32.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
_gdi32.GetObjectW.restype = ctypes.c_int
_gdi32.GetDIBits.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.UINT,
]
_gdi32.GetDIBits.restype = ctypes.c_int
_gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
_gdi32.DeleteObject.restype = wintypes.BOOL

_shell32.SHGetFileInfoW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.UINT,
    wintypes.UINT,
]
_shell32.SHGetFileInfoW.restype = ctypes.c_size_t


class _SHFILEINFOW(ctypes.Structure):
    _fields_ = [
        ("hIcon", ctypes.c_void_p),
        ("iIcon", ctypes.c_int),
        ("dwAttributes", wintypes.DWORD),
        ("szDisplayName", wintypes.WCHAR * 260),
        ("szTypeName", wintypes.WCHAR * 80),
    ]


class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", ctypes.c_void_p),
        ("hbmColor", ctypes.c_void_p),
    ]


class _BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", ctypes.c_long),
        ("bmWidth", ctypes.c_long),
        ("bmHeight", ctypes.c_long),
        ("bmWidthBytes", ctypes.c_long),
        ("bmPlanes", wintypes.WORD),
        ("bmBitsPixel", wintypes.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def _encode_rgba_png(width: int, height: int, rgba_rows: bytes) -> bytes:
    """Encodes raw RGBA scanlines (each prefixed with filter byte 0) into a PNG byte stream."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(rgba_rows, 6)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _decode_png(data: bytes) -> list[tuple[int, int, int, int]] | None:
    """Pixels of an 8-bit RGB or RGBA PNG; `None` for the rarer kinds."""
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    width, height, depth, kind, _, _, interlaced = struct.unpack(">IIBBBBB", data[16:29])
    if depth != 8 or kind not in (2, 6) or interlaced:
        return None
    if not (0 < width <= 512 and 0 < height <= 512):
        return None
    packed, pos = b"", 8
    while pos + 8 <= len(data):
        size = struct.unpack(">I", data[pos : pos + 4])[0]
        if data[pos + 4 : pos + 8] == b"IDAT":
            packed += data[pos + 8 : pos + 8 + size]
        pos += size + 12
    bpp = 4 if kind == 6 else 3
    stride = width * bpp
    expected = (stride + 1) * height
    # Never unpack more than the picture's size calls for: app icons are not ours to trust.
    raw = zlib.decompressobj().decompress(packed, expected)
    if len(raw) < expected:
        return None
    pixels: list[tuple[int, int, int, int]] = []
    above = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        method, line = raw[start], bytearray(raw[start + 1 : start + 1 + stride])
        for i in range(stride if method else 0):
            left = line[i - bpp] if i >= bpp else 0
            up = above[i]
            corner = above[i - bpp] if i >= bpp else 0
            if method == 1:
                guess = left
            elif method == 2:
                guess = up
            elif method == 3:
                guess = (left + up) // 2
            else:
                p = left + up - corner
                guess = min((left, up, corner), key=lambda v: abs(p - v))
            line[i] = (line[i] + guess) & 0xFF
        above = line
        for x in range(0, stride, bpp):
            pixels.append((line[x], line[x + 1], line[x + 2], line[x + 3] if bpp == 4 else 255))
    return pixels


_MAX_ICON_BYTES = 4 * 1024 * 1024
# For icons without a colour of their own.
_TINTS = ("#FF5CA8", "#FF7A59", "#F5B83D", "#34C77B", "#2BC4C4", "#4DA3FF", "#7C6BFF", "#A66BFF")


def icon_tint(icon_path: str | None, app_key: str) -> str:
    """The icon's main colour, evened out so it reads on dark and light glass, as `#RRGGBB`."""
    pixels = None
    if icon_path:
        try:
            with open(icon_path, "rb") as f:
                data = f.read(_MAX_ICON_BYTES + 1)
            pixels = _decode_png(data) if len(data) <= _MAX_ICON_BYTES else None
        except (OSError, zlib.error, struct.error):
            pass
    weights = [0.0] * 24
    colourful = 0
    for r, g, b, a in pixels or ():
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if a > 128 and s > 0.3 and v > 0.25:
            weights[int(h * 24) % 24] += s * v
            colourful += 1
    if colourful < 40:
        return _TINTS[hashlib.sha1(app_key.encode("utf-8")).digest()[0] % len(_TINTS)]
    hue = (weights.index(max(weights)) + 0.5) / 24
    lightness = 0.6
    r, g, b = colorsys.hls_to_rgb(hue, lightness, 0.85)
    # Blues and purples look darker than other hues at the same lightness.
    while 0.21 * r + 0.72 * g + 0.07 * b < 0.5 and lightness < 0.72:
        lightness += 0.02
        r, g, b = colorsys.hls_to_rgb(hue, lightness, 0.85)
    return f"#{round(r * 255):02X}{round(g * 255):02X}{round(b * 255):02X}"


def _extract_icon_handle(path: str, index: int = 0, size: int = 48) -> int | None:
    hicon = ctypes.c_void_p()
    icon_id = wintypes.UINT()
    count = _user32.PrivateExtractIconsW(
        path, index, size, size, ctypes.byref(hicon), ctypes.byref(icon_id), 1, 0
    )
    if count > 0 and hicon.value:
        return int(hicon.value)

    if index == 0:
        sfi = _SHFILEINFOW()
        ok = _shell32.SHGetFileInfoW(
            path, 0, ctypes.byref(sfi), ctypes.sizeof(sfi), _SHGFI_ICON | _SHGFI_LARGEICON
        )
        if ok and sfi.hIcon:
            return int(sfi.hIcon)
    return None


def extract_resource_png(path: str, index: int = 0, size: int = 48) -> bytes | None:
    """Extracts a 32-bit ARGB PNG from a Win32 executable or DLL icon resource."""
    hicon = _extract_icon_handle(path, index=index, size=size)
    if not hicon:
        return None

    info = _ICONINFO()
    if not _user32.GetIconInfo(hicon, ctypes.byref(info)):
        _user32.DestroyIcon(hicon)
        return None

    try:
        hbmp = info.hbmColor or info.hbmMask
        if not hbmp:
            return None
        bmp = _BITMAP()
        if not _gdi32.GetObjectW(hbmp, ctypes.sizeof(bmp), ctypes.byref(bmp)):
            return None
        width = bmp.bmWidth
        height = bmp.bmHeight if info.hbmColor else bmp.bmHeight // 2
        if width <= 0 or height <= 0:
            return None

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height  # top-down scanlines
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = _BI_RGB

        hdc = _user32.GetDC(None)
        if not hdc:
            return None
        try:
            buf = (ctypes.c_ubyte * (width * height * 4))()
            if info.hbmColor:
                _gdi32.GetDIBits(hdc, info.hbmColor, 0, height, buf, ctypes.byref(bmi), _DIB_RGB_COLORS)
            raw = bytearray(buf)

            # Older icons omit the per-pixel alpha channel; synthesise transparency from the AND mask.
            has_alpha = any(raw[i] != 0 for i in range(3, len(raw), 4))
            if not has_alpha and info.hbmMask:
                mask_buf = (ctypes.c_ubyte * (width * height * 4))()
                _gdi32.GetDIBits(hdc, info.hbmMask, 0, height, mask_buf, ctypes.byref(bmi), _DIB_RGB_COLORS)
                for px in range(width * height):
                    raw[px * 4 + 3] = 0 if mask_buf[px * 4] != 0 else 255
        finally:
            _user32.ReleaseDC(None, hdc)

        if not any(raw[i] != 0 for i in range(3, len(raw), 4)):
            return None

        stride = width * 4
        scanlines = bytearray((stride + 1) * height)
        for y in range(height):
            src_row = y * stride
            dst_row = y * (stride + 1)
            scanlines[dst_row] = 0
            for x in range(width):
                si = src_row + x * 4
                di = dst_row + 1 + x * 4
                scanlines[di] = raw[si + 2]
                scanlines[di + 1] = raw[si + 1]
                scanlines[di + 2] = raw[si]
                scanlines[di + 3] = raw[si + 3]
        return _encode_rgba_png(width, height, bytes(scanlines))
    finally:
        if info.hbmColor:
            _gdi32.DeleteObject(info.hbmColor)
        if info.hbmMask:
            _gdi32.DeleteObject(info.hbmMask)
        _user32.DestroyIcon(hicon)


def _find_appx_logo(exe_path: str) -> Path | None:
    if "\\windowsapps\\" not in exe_path.lower():
        return None
    folder = Path(exe_path).parent
    for pkg_dir in (folder, folder.parent):
        manifest = pkg_dir / "AppxManifest.xml"
        if not manifest.is_file():
            continue
        try:
            root = ET.fromstring(manifest.read_text(encoding="utf-8", errors="ignore"))
        except ET.ParseError:
            return None

        rel_candidates: list[str] = []
        for elem in root.iter():
            for attr in ("Square44x44Logo", "Square150x150Logo"):
                if elem.attrib.get(attr):
                    rel_candidates.append(elem.attrib[attr])
            if elem.tag.endswith("Logo") and elem.text:
                rel_candidates.append(elem.text.strip())

        for rel in rel_candidates:
            base = pkg_dir / Path(rel.replace("\\", os.sep))
            for suffix in (
                ".targetsize-48_altform-unplated.png",
                ".targetsize-64_altform-unplated.png",
                ".targetsize-48.png",
                ".targetsize-64.png",
                ".scale-200.png",
                ".scale-150.png",
                ".scale-100.png",
                ".png",
            ):
                cand = base.with_name(base.stem + suffix)
                if cand.is_file():
                    return cand
                if base.parent.is_dir():
                    globbed = sorted(base.parent.glob(f"{base.stem}*{suffix}"))
                    if globbed:
                        return globbed[0]
            if base.is_file():
                return base
        return None
    return None


def _parse_icon_resource(raw_path: str) -> tuple[str, int] | None:
    expanded = os.path.expandvars(raw_path.strip().lstrip("@"))
    path_part, sep, idx_part = expanded.rpartition(",")
    if not sep:
        path_part, idx = expanded, 0
    else:
        try:
            idx = int(idx_part)
        except ValueError:
            return None
    path_part = path_part.strip('" ')
    return (path_part, idx) if path_part and os.path.isfile(path_part) else None


def resolve_fallback_icon(app_key: str, exe_path: str | None, display_name: str, is_system: bool) -> str:
    """Returns a valid Phosphor icon name (checked against Fenn's icon set) for apps without bitmaps."""
    if is_system or app_key == "system-sounds":
        return "speaker-hifi"
    haystack = f"{exe_path or ''} {display_name}".lower()
    if "discord" in haystack:
        return "discord-logo"
    if any(k in haystack for k in ("spotify", "music", "tidal", "foobar", "vlc", "aimp", "plex", "youtube")):
        return "music-notes"
    if any(k in haystack for k in ("obs", "twitch", "streamlabs", "zoom", "teams")):
        return "broadcast"
    if any(
        k in haystack
        for k in ("chrome", "edge", "firefox", "brave", "opera", "vivaldi", "zen", "arc", "waterfox", "librewolf", "floorp")
    ):
        return "globe"
    if any(k in haystack for k in ("steam", "game", "riot", "epic", "valorant", "minecraft")):
        return "game-controller"
    if any(k in haystack for k in ("terminal", "powershell", "cmd", "code", "python")):
        return "terminal-window"
    return "app-window"


class IconCache:
    """Extracts and caches app `.exe` / package icons as PNG files under `FENN_DATA_DIR/icons`."""

    def __init__(self, data_dir: str | Path) -> None:
        self.icon_dir = Path(data_dir) / "icons"
        self.icon_dir.mkdir(parents=True, exist_ok=True)
        self._mem: dict[tuple[str, str, str], str | None] = {}
        self._tints: dict[tuple[str, str | None], str] = {}

    def get_tint(self, app_key: str, icon_path: str | None) -> str:
        """The colour an app is shown in."""
        key = (app_key, icon_path)
        if key not in self._tints:
            self._tints[key] = icon_tint(icon_path, app_key)
        return self._tints[key]

    def get_icon_path(
        self,
        app_key: str,
        exe_path: str | None,
        icon_resource: str | None,
    ) -> str | None:
        """Returns a cached PNG file path on disk for the app's real icon, or `None`."""
        sig = self._source_signature(exe_path, icon_resource)
        mem_key = (app_key, exe_path or "", icon_resource or "")
        if mem_key in self._mem and sig[0] != "live":
            cached = self._mem[mem_key]
            if cached is None or os.path.isfile(cached):
                return cached

        digest = hashlib.sha1(f"{app_key}|{sig[1]}".encode("utf-8")).hexdigest()[:12]
        out_path = self.icon_dir / f"{digest}.png"
        if out_path.is_file() and out_path.stat().st_size >= 32:
            res = str(out_path)
            self._mem[mem_key] = res
            return res

        if self._materialize_icon(exe_path, icon_resource, out_path):
            res = str(out_path)
            self._mem[mem_key] = res
            return res

        self._mem[mem_key] = None
        return None

    @staticmethod
    def _source_signature(exe_path: str | None, icon_resource: str | None) -> tuple[str, str]:
        if exe_path and os.path.isfile(exe_path):
            try:
                st = os.stat(exe_path)
                return ("stat", f"{os.path.normcase(exe_path)}:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                return ("live", exe_path)
        if icon_resource:
            return ("res", icon_resource)
        return ("none", "")

    @staticmethod
    def _materialize_icon(exe_path: str | None, icon_resource: str | None, out_path: Path) -> bool:
        png_bytes: bytes | None = None

        if exe_path and os.path.isfile(exe_path):
            png_bytes = extract_resource_png(exe_path, index=0, size=48)
            if png_bytes is None:
                logo = _find_appx_logo(exe_path)
                if logo is not None:
                    tmp = out_path.with_suffix(".tmp")
                    shutil.copyfile(logo, tmp)
                    os.replace(tmp, out_path)
                    return True

        if png_bytes is None and icon_resource:
            parsed = _parse_icon_resource(icon_resource)
            if parsed is not None:
                res_path, idx = parsed
                png_bytes = extract_resource_png(res_path, index=idx, size=48)

        if not png_bytes:
            return False

        tmp = out_path.with_suffix(".tmp")
        tmp.write_bytes(png_bytes)
        os.replace(tmp, out_path)
        return True
