# Changelog

All notable changes to Volume Mixer are listed here. Versions follow [Semantic Versioning](https://semver.org) as described in the README's *Versioning* section.

## [1.1.0] - 2026-12-10

### Added

- **Volume Boost (>100% up to 600%) & Settings menu**: Open the new **Settings** panel from the gear button in the Taskbar Popup, Notch Page, or right-click menu to enable volumes above 100% and configure your maximum limit (`125%`–`600%`, with quick presets for `150%`, `200%`, `300%`, `400%`, and `600%`).
- **Zero-dependency built-in WASAPI loopback booster**: Uses Windows 10 (2004+) / Windows 11 Process Loopback (`ActivateAudioInterfaceAsync`) with transparent soft-clipping protection (`tanh` knee above `0.80`) to amplify boosted apps and Master volume cleanly with no external drivers, no virtual cables, and 0% extra CPU when no channel is above 100%.
- Boosted channels display orange/red percentage readouts, a `Boosted` status tag, and a `100%` unity tick marker on VU tracks across the Taskbar, Hover Preview, Popup, and Notch Tiles/Page. Native sessions stay unmuted at 100% while the booster adds the extra gain on top, so audio never cuts out and muting an app silences both paths immediately.

### Fixed

- **Instant external volume & device sync**: Registered native WASAPI COM callbacks (`IAudioEndpointVolumeCallback` and `IMMNotificationClient`) so external volume/mute changes (keyboard media keys, hardware dials, Windows flyout, or switching output devices) update the taskbar pill and notch tile immediately instead of waiting for the idle poll interval.
- Scrolling the mouse wheel over the taskbar pill now also updates the Notch tile immediately.

## [1.0.1] - 2026-11-29

### Fixed

- Audio played through an embedded helper process (Edge WebView2, CefSharp, Qt WebEngine, crashpad) now appears under the app that owns it. For example, Cider shows as **Cider** with its own name and icon instead of "Microsoft Edge WebView2". The volume and mute controls act on the helper's stream. Helpers started by Windows itself (Search, Widgets) keep their own card.

## [1.0.0] - 2026-11-26

### Added

- Initial public release: a per-app Windows audio mixer with real app icons, live VU peak meters, smart ducking, sticky taskbar pins, and taskbar quick controls.

[1.1.0]: https://github.com/oscard-06/fenn-volume_mixer/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/oscard-06/fenn-volume_mixer/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/oscard-06/fenn-volume_mixer/releases/tag/v1.0.0
