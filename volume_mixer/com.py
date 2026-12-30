"""Core Audio COM through `ctypes`: interface ids, vtable calls and the device enumerator."""

from __future__ import annotations

import ctypes
from ctypes import wintypes


COINIT_MULTITHREADED = 0x0
CLSCTX_ALL = 23
STGM_READ = 0
E_RENDER = 0
E_CAPTURE = 1
E_CONSOLE = 0
E_MULTIMEDIA = 1
E_COMMUNICATIONS = 2
DEVICE_STATE_ACTIVE = 0x1
E_NOINTERFACE = -2147467262  # 0x80004002
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106: COM is already set up on this thread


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


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wintypes.WORD),
        ("wReserved1", wintypes.WORD),
        ("wReserved2", wintypes.WORD),
        ("wReserved3", wintypes.WORD),
        ("val", ctypes.c_void_p),
        ("extra", ctypes.c_void_p),
    ]


IID_IUNKNOWN = GUID.from_str("{00000000-0000-0000-C000-000000000046}")
IID_IAGILE_OBJECT = GUID.from_str("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
CLSID_MM_DEVICE_ENUMERATOR = GUID.from_str("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
IID_IMM_DEVICE_ENUMERATOR = GUID.from_str("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
IID_IMM_NOTIFICATION_CLIENT = GUID.from_str("{7991EEC9-7E89-4D85-8390-6C703CEC60C0}")
IID_IAUDIO_ENDPOINT_VOLUME = GUID.from_str("{5CDF2C82-841E-4546-9722-0CF74078229A}")
IID_IAUDIO_ENDPOINT_VOLUME_CALLBACK = GUID.from_str("{657804FA-D6AD-4496-8A60-352752AF4F89}")
IID_IAUDIO_METER_INFORMATION = GUID.from_str("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
IID_IAUDIO_SESSION_MANAGER2 = GUID.from_str("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
IID_IAUDIO_SESSION_CONTROL2 = GUID.from_str("{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}")
IID_ISIMPLE_AUDIO_VOLUME = GUID.from_str("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
# Undocumented, but the only way to change the default device: Windows' own Sound settings use it.
CLSID_POLICY_CONFIG = GUID.from_str("{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}")
IID_IPOLICY_CONFIG = GUID.from_str("{F8679F50-850A-41CF-9C72-430F290290C8}")
PKEY_DEVICE_FRIENDLY_NAME = PROPERTYKEY(
    GUID.from_str("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14
)

ole32 = ctypes.windll.ole32
ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
ole32.CoInitializeEx.restype = ctypes.c_long
ole32.CoCreateInstance.argtypes = [
    ctypes.POINTER(GUID),
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
ole32.CoCreateInstance.restype = ctypes.c_long
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
ole32.CoTaskMemFree.restype = None
ole32.PropVariantClear.argtypes = [ctypes.c_void_p]
ole32.PropVariantClear.restype = ctypes.c_long


def vcall(ptr: int, index: int, restype, *args):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p)).contents.value
    fn_addr = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))[index]
    argtypes = [ctypes.c_void_p] + [t for t, _ in args]
    values = [ptr] + [v for _, v in args]
    return ctypes.WINFUNCTYPE(restype, *argtypes)(fn_addr)(*values)


def release(ptr: int | None) -> None:
    if ptr:
        vcall(ptr, 2, wintypes.ULONG)


def query_interface(ptr: int, iid: GUID) -> int:
    out = ctypes.c_void_p()
    hr = vcall(
        ptr,
        0,
        ctypes.c_long,
        (ctypes.POINTER(GUID), ctypes.byref(iid)),
        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(out)),
    )
    if hr != 0 or not out.value:
        raise OSError(f"QueryInterface failed: 0x{hr & 0xFFFFFFFF:08X}")
    return out.value


def cotask_str(ptr_value: ctypes.c_wchar_p) -> str:
    try:
        return ptr_value.value or ""
    finally:
        if ptr_value:
            ole32.CoTaskMemFree(ptr_value)


def init_com() -> bool:
    """Prepares this thread for COM."""
    return ole32.CoInitializeEx(None, COINIT_MULTITHREADED) in (0, 1, _RPC_E_CHANGED_MODE)


def create_instance(clsid: GUID, iid: GUID) -> int | None:
    """A new COM object; the caller releases it."""
    out = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_ALL, ctypes.byref(iid), ctypes.byref(out))
    return out.value if hr == 0 else None


def new_enumerator() -> int | None:
    """A new `IMMDeviceEnumerator`; the caller releases it."""
    return create_instance(CLSID_MM_DEVICE_ENUMERATOR, IID_IMM_DEVICE_ENUMERATOR)


def default_device(enum: int, flow: int) -> int | None:
    """Windows' default output or input; the caller releases it."""
    dev = ctypes.c_void_p()
    hr = vcall(
        enum,
        4,
        ctypes.c_long,
        (ctypes.c_int, flow),
        (ctypes.c_int, E_MULTIMEDIA),
        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(dev)),
    )
    return dev.value if hr == 0 else None


def default_output() -> int | None:
    """The default output on its own; the caller releases it."""
    enum = new_enumerator()
    if not enum:
        return None
    try:
        return default_device(enum, E_RENDER)
    finally:
        release(enum)


def activate(dev: int, iid: GUID) -> int | None:
    """An interface of a device; the caller releases it."""
    out = ctypes.c_void_p()
    hr = vcall(
        dev,
        3,
        ctypes.c_long,
        (ctypes.POINTER(GUID), ctypes.byref(iid)),
        (wintypes.DWORD, CLSCTX_ALL),
        (ctypes.c_void_p, None),
        (ctypes.POINTER(ctypes.c_void_p), ctypes.byref(out)),
    )
    return out.value if hr == 0 else None
