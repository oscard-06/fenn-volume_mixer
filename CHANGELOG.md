# Changelog

All notable changes to Volume Mixer are listed here. Versions follow [Semantic Versioning](https://semver.org) as described in the README's *Versioning* section.

## [1.0.1] - 2026-11-29

### Fixed

- Audio played through an embedded helper process (Edge WebView2, CefSharp, Qt WebEngine, crashpad) now appears under the app that owns it. For example, Cider shows as **Cider** with its own name and icon instead of "Microsoft Edge WebView2". The volume and mute controls act on the helper's stream. Helpers started by Windows itself (Search, Widgets) keep their own card.

## [1.0.0] - 2026-11-26

### Added

- Initial public release: a per-app Windows audio mixer with real app icons, live VU peak meters, smart ducking, sticky taskbar pins, and taskbar quick controls.

[1.0.1]: https://github.com/oscard-06/fenn-volume_mixer/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/oscard-06/fenn-volume_mixer/releases/tag/v1.0.0
