"""What the audio layer reports to the rest of the plugin."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


SESSION_STATE_INACTIVE = 0
SESSION_STATE_ACTIVE = 1
SESSION_STATE_EXPIRED = 2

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


@dataclass(frozen=True)
class RawEndpoint:
    """Snapshot of the active Windows default playback device and its app streams."""

    device_id: str | None
    device_name: str
    master_volume: float
    master_muted: bool
    master_peak: float
    sessions: list[RawSession]


@dataclass(frozen=True)
class RawDevice:
    """A connected playback or recording device."""

    device_id: str
    name: str
    is_input: bool
    is_default: bool


class AudioBackend(Protocol):
    """Protocol implemented by `WasapiMixer` and fake backends in unit tests."""

    def read_snapshot(self) -> RawEndpoint: ...
    def set_master_volume(self, level: float) -> bool: ...
    def set_master_muted(self, muted: bool) -> bool: ...
    def set_app_volume(self, app_key: str, level: float) -> bool: ...
    def set_app_muted(self, app_key: str, muted: bool) -> bool: ...
    def read_devices(self) -> list[RawDevice]: ...
    def set_default_device(self, device_id: str) -> bool: ...
