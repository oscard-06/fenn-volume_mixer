"""Volume Mixer package for Fenn: Core Audio WASAPI control, app icon extraction, and UI views."""

from .app_icons import IconCache, resolve_fallback_icon
from .booster import AudioBooster, WasapiBooster
from .state import AppChannel, MixerController, MixerSnapshot
from .wasapi import AudioBackend, RawEndpoint, RawSession, WasapiMixer

__all__ = [
    "AppChannel",
    "AudioBackend",
    "AudioBooster",
    "IconCache",
    "MixerController",
    "MixerSnapshot",
    "RawEndpoint",
    "RawSession",
    "WasapiBooster",
    "WasapiMixer",
    "resolve_fallback_icon",
]
