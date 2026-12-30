# Changelog

All notable changes to Volume Mixer are listed here. Versions follow [Semantic Versioning](https://semver.org) as described in the README's *Versioning* section.

## [1.3.1] - 2026-12-30

### Security

- A malformed app icon can no longer make the plugin use a huge amount of memory. Icon files are now checked for size and dimensions before they are read for an app's colour.

### Fixed

- Pinned apps that are closed are always listed, last and dimmed, so they can be unpinned. In 1.3.0 they were out of reach with four apps or fewer.
- The mute button on the output card and the lines in the hover preview no longer run slightly past their edge.
- Status icons no longer crowd the percentage, and closed apps have more room for their name.

### Documentation

- The README is corrected throughout, and its pictures show the new design.

## [1.3.0] - 2026-12-30

### Added

- **Switch output and microphone from the taskbar**: Click your output or microphone at the top of the popup or notch page to list the connected devices, then click one to make it Windows' default, including for calls. **Change output** and **Change microphone** in the taskbar right-click menu open the lists directly.
- Switching output while Duck others is on restores app volumes on the old output first, then ducks the apps on the new one. A Master level above 100% drops back to the new output's own level, so a boost never carries over to headphones.

### Changed

- **New look everywhere**: The taskbar item, hover preview, popup, notch tiles and notch page are redrawn with coloured icon badges, clear switches and far less text. Each app is shown in its own icon's main colour. Colours no longer depend on Fenn's accent, except on the sliders, which Fenn draws itself.
- **One place for everything**: The Settings panel is gone. Your output, microphone, **Duck others** and **Boost** are at the top of the popup and page, and the amounts to choose from appear once a switch is on.
- The boost limit is picked from `150%`, `200%`, `300%`, `400%` and `600%` instead of a slider. A limit you set earlier is kept until you pick another.
- Filters and search appear only when there are more than four apps, or while one is in use.
- The notch page's *Unmute all* button is gone: *Reset* also unmutes, and *Unmute all apps* is still in the right-click menu.

### Fixed

- Discord's separate media process is now shown as **Discord**, with its name and icon.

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

[1.3.1]: https://github.com/oscard-06/fenn-volume_mixer/compare/v1.3.0...v1.3.1
[1.3.0]: https://github.com/oscard-06/fenn-volume_mixer/compare/v1.1.0...v1.3.0
[1.1.0]: https://github.com/oscard-06/fenn-volume_mixer/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/oscard-06/fenn-volume_mixer/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/oscard-06/fenn-volume_mixer/releases/tag/v1.0.0
