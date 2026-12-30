<div align="center">

# Volume Mixer for Fenn

**Full Windows per-app audio control without leaving your workflow.**  
Real application icons in their own colours, live levels, taskbar pins, scroll-wheel volume, output and microphone switching, and one-click ducking — built in pure Python stdlib.

[![Version](https://img.shields.io/badge/Version-1.3.1-7C5CFF?style=flat-square)](#versioning)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=flat-square)](https://www.microsoft.com/windows)
[![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(stdlib%20only)-2EA043?style=flat-square)](#quick-start)
[![Fenn](https://img.shields.io/badge/Fenn-0.6.1%2B%20Taskbar%20%2B%20Notch-7C5CFF?style=flat-square)](https://fenn.click)
[![Licence](https://img.shields.io/badge/Licence-MIT-lightgrey?style=flat-square)](LICENSE)

[![Watch a one-minute video tour of fenn-volume_mixer](https://gitdiagram.com/video-badge.svg)](https://gitdiagram.com/oscard-06/fenn-volume_mixer/video)

<br/>

![The notch page, the taskbar popup with its list of outputs, the hover preview and the taskbar item](assets/showcase.svg)

<sub>Sliders follow your Fenn accent colour, purple here. Every other colour is Volume Mixer's own.</sub>

</div>

---

## Why install Volume Mixer?

Windows hides per-app volume sliders behind Settings menus or multi-click system flyouts. **Volume Mixer** places your active playback device and every running app stream directly on your Fenn taskbar and floating notch, with nothing extra to install.

> [!NOTE]
> **Platform scope:** Built exclusively for **Windows 10 / 11** Core Audio (`WASAPI`). Audio device and session control runs completely offline using standard Win32 COM and GDI/Shell APIs through `ctypes`.

### What makes it click

- **Actual application icons**: Extracts crisp 32-bit ARGB PNG icons straight from running `.exe` binaries, unplated MSIX / Microsoft Store `AppxManifest.xml` logos, and Windows audio DLL resources (`System Sounds`).
- **Colour that means something**: Every app takes its icon's main colour for its level and sound bars; blue is your output, pink your microphone, teal ducking, orange boost, yellow pins and red mute. The colours are fixed, so they stay readable whatever your Fenn accent is (only the sliders follow it).
- **Output & microphone switching**: Click your output or microphone in the taskbar popup or notch page to list every connected device, then click one to make it Windows' default, including for calls. Newly plugged-in devices appear within about a second.
- **Smooth live percentage readouts**: Anchors slider thumbs properly during pointer drags while streaming `%` updates in real time without COM stalling or thumb snap-back — plus automatic unmuting when dragging or scrolling up from mute.
- **Taskbar pins (up to 3 apps)**: Pin the apps you use most to keep them beside Master on the taskbar. A pinned app keeps its place, dimmed, while it is closed, and its pin survives app updates (`Discord`, `Spotify`, `Chrome`, Store apps). You can pin more than three: the first three show on the taskbar and all of them are safe from ducking.
- **Cards that stay put**: While the popup or page is open, apps keep their order even when others start or stop playing, so buttons never move under your pointer.
- **Duck others**: Lowers every app except the pinned ones and System Sounds by `30%`, `50%` or `70%`, and puts their volumes back when you turn it off or Fenn closes.
- **Instant external volume & device sync**: Native WASAPI COM callbacks (`IAudioEndpointVolumeCallback` + `IMMNotificationClient`) keep the taskbar pill and notch tile in instant lockstep with keyboard media keys, hardware volume dials, the Windows volume flyout, and output device switches at 0% extra idle CPU.
- **Built-in Volume Boost (>100% up to 600%)**: Turn on **Boost** in the popup, page or right-click menu to take Master and app sliders above 100%, up to a limit you pick (`150%`–`600%`). Powered by Windows 10 (2004+) / Windows 11 WASAPI Process Loopback with transparent soft-clipping protection — zero external apps, drivers, or `pip` packages required.

<div align="center">

![The small, wide and large notch tiles, and the taskbar item with three pinned apps](assets/tiles.svg)

</div>

---

## Capabilities & surface breakdown

| Surface | What it shows | How it works |
| :--- | :--- | :--- |
| **Taskbar Pill** | Master icon, `%` and level + up to `3` pinned apps with their real icons and coloured levels | **Wheel scroll** adjusts Master (`±4%` per notch + touchpad fraction accumulation, up to your boost limit if enabled); **middle-click** toggles Master mute; **right-click menu** has mute, output, microphone, ducking, boost, unmute all, reset, the full mixer and Windows sound settings |
| **Taskbar Hover Preview** | Output name and Master, then the first `6` apps | One line each: icon, name, level bar and `%` in the app's colour, with dancing bars while it plays (`300 pt`) |
| **Taskbar Click Popup** | Output card with Master slider, microphone, **Duck others**, **Boost**, and a card per app | Click the output or microphone to list devices; ducking (`30%` / `50%` / `70%`) and boost amounts appear while they are on; each app has its slider, mute and pin (`420 pt`) |
| **Notch Tiles** | Responsive `small`, `wide`, and `large` layouts | **Small**: dial with the Master level · **Wide**: Master badge, `%` and level bar · **Large**: Master + a coloured fader for each of the first `4` apps |
| **Notch Page (`Ctrl+Alt+V`)** | The popup's controls in `2` columns (`>= 480 pt`) or `1` | With more than `4` apps, filters (`All`, `Playing`, `Pinned`, `Muted`) and search appear; header buttons reset all apps to 100% (also unmuting them and turning ducking off) and open Windows sound settings (`620×420`) |
| **Pure Stdlib WASAPI** | `IMMDeviceEnumerator`, `IAudioEndpointVolume`, `IAudioEndpointVolumeCallback`, `IMMNotificationClient`, `IAudioSessionManager2`, `IAudioMeterInformation`, `IPolicyConfig`, `VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK` | Instant external volume/device notifications, grouped multi-process browser/Electron streams, and zero-dependency per-app/Master loopback amplification when boosted above 100% |

<details>
<summary><strong>WASAPI engine & icon extraction notes</strong></summary>

1. **Grouped browser & Electron audio**: Chrome, Edge, Discord, Steam, and Electron apps routinely spawn multiple WASAPI audio sessions per app. Volume Mixer groups sessions sharing a canonical executable path so moving one slider controls all subprocess streams together and displays their combined peak level. Audio played by an embedded helper (Edge WebView2, CefSharp, Qt WebEngine, crashpad) is grouped under the app that started it, so Cider's WebView2 stream shows as **Cider** with Cider's name and icon; a helper started by Windows itself (Search, Widgets) keeps its own card.
2. **Version-proof persistent pins**: Paths under Electron/Squirrel folders (such as `\app-1.0.9270\Discord.exe`) or Microsoft Store `WindowsApps` package folders have version segments normalised before generating `app_key`, keeping pins intact across updates.
3. **Real icon fallback chain**: Extracts `48×48` 32-bit ARGB bitmaps via `PrivateExtractIconsW` / `SHGetFileInfoW` (synthesising transparency from `hbmMask` on legacy icons), resolves unplated `AppxManifest.xml` logo assets for Store packages, parses `@%SystemRoot%\System32\AudioSrv.Dll,-203` for `System Sounds`, and falls back to Phosphor icons only when no image can be read.
4. **Default device switching**: Windows has no documented API for changing the default device, so the pickers use `IPolicyConfig`, the interface behind Windows' own Sound settings, and set the console, multimedia and communications roles together. If a future Windows build refuses the change, the popup says so and nothing else is affected; **Windows sound settings** in the header or taskbar context menu still opens `ms-settings:sound`. Apps set to a specific device in their own settings keep using it.
5. **Zero-dependency Volume Boost (>100% up to 600%)**: When **Boost** is on, dragging a channel above `100%` activates a lightweight pure-stdlib WASAPI Process Loopback worker (`ActivateAudioInterfaceAsync` with `PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE`) that renders the extra `+(gain - 1.0)x` amplification through a soft-clipping limiter (`tanh` knee above `0.80`) alongside the unmuted native 100% stream. Because native sessions stay unmuted, audio never cuts out and muting an app silences both paths immediately.

</details>

---

## Pins, dragging & ducking

<div align="center">

![Changing the microphone, pinning apps, and the duck and boost switches](assets/controls.svg)

</div>

Preferences are saved in `%APPDATA%\Fenn\plugin-data\volume-mixer\settings.json`:

- **Pins**: Each pin is saved with the app's name and icon, so its place on the taskbar (`1–3`) is kept while the app is closed. Closed pinned apps are listed last in the popup and page, where you can unpin them.
- **Ducking**: Each lowered app's own volume is saved first (`pre_duck_volumes`). Pinning a ducked app restores it, and moving its slider takes it out of ducking so nothing fights your change. Turning ducking off or closing Fenn restores the rest.
- **Fast local drag path**: Slider drags (`change` events) update snapshots in memory while throttling hardware COM writes cleanly (~`40 Hz`), syncing committed positions on release (`commit`).

### Controls & shortcuts

- **`Ctrl+Alt+V`**: Open the expanded Volume Mixer **Notch Page** directly (`hotkey = "ctrl+alt+KeyV"`).
- **Taskbar scroll wheel**: Step Master volume smoothly (`±4%` per notch, accumulating fractional precision touchpad deltas; scrolling up from mute unmutes automatically).
- **Taskbar middle-click**: Toggle Master output mute without opening the popup.
- **Taskbar right-click menu**: **Mute**, **Change output**, **Change microphone**, **Duck others**, **Turn boost on**, **Unmute all apps**, **Reset all apps to 100%**, **Open full mixer** and **Windows sound settings**.

---

## Quick start

Requires **Windows 10/11**, [**Fenn 0.6.1+**](https://fenn.click) (Taskbar + Notch support), and **Python 3.8+** (`python` on `PATH` or Fenn's bundled Python runtime). Zero `pip install` needed.

### Install into Fenn

```powershell
git clone https://github.com/oscard-06/fenn-volume_mixer.git "$env:APPDATA\Fenn\plugins\volume-mixer"
```

Or install directly from the [GitHub Releases](https://github.com/oscard-06/fenn-volume_mixer/releases) page (download the latest `vX.Y.Z` source archive and drop it onto Fenn's Notch or Plugins page). Restart Fenn (or reload plugins in Fenn Settings) — **Volume Mixer** appears in the notch, and on Fenn's taskbar if you have it turned on.

### Live development workflow

Point Fenn directly to your working checkout via a directory junction and enable **Plugin dev mode** in Fenn so edits reload within a second:

```powershell
New-Item -ItemType Junction -Path "$env:APPDATA\Fenn\plugins\volume-mixer" -Target "<path-to-this-repo>"
```

Check the manifest, icons and every message with the `fenn-plugin` skill's checker. It also sends taskbar scroll events, which change your real Master volume:

```powershell
python "<path-to-fenn-plugin-skill>\scripts\check_plugin.py" . --event "pin:system-sounds:click"
```

---

## Privacy, safety & performance

- **100% local & offline**: Zero network requests, zero telemetry, and zero external APIs.
- **Zero third-party packages**: Pure Python standard library calling Windows Core Audio (`ole32`; documented apart from `IPolicyConfig`, used only to switch devices), process/version info (`kernel32`, `version`, `shlwapi`), process loopback for boost (`mmdevapi`), and GDI/Shell icon APIs (`user32`, `gdi32`, `shell32`) via `ctypes`.
- **Local-only state**: Extracted PNG icons and saved preferences (`settings.json`) are stored exclusively inside `%APPDATA%\Fenn\plugin-data\volume-mixer\`.
- **Near-zero idle footprint**: Polls at ~`7 Hz` (`0.14 s`) only while the Notch Page, Taskbar Popup, or Hover Preview is open, automatically slowing to `2.5 s` at rest while native WASAPI COM callbacks push external volume and output-device changes immediately with 0% extra idle CPU. Loopback boost threads run only for channels actively boosted above `100%`.

---

## Versioning

`1.0.0` marked the **initial public GitHub release**; changes per release are listed in [`CHANGELOG.md`](CHANGELOG.md). Releases follow `MAJOR.MINOR.PATCH` Semantic Versioning:

| Digit | Release type | When it increments |
| :--- | :--- | :--- |
| **`MAJOR`** (`X.0.0`) | **Breaking release** | Incompatible changes to saved `settings.json` schemas, Fenn manifest requirements, or COM/audio architecture requiring reset. |
| **`MINOR`** (`1.X.0`) | **Feature release** | Backwards-compatible new mixer controls, ducking/pinning options, icon resolvers, or adaptive UI enhancements. |
| **`PATCH`** (`1.0.X`) | **Maintenance / fix release** | Backwards-compatible bug fixes, WASAPI compatibility refinements, visual adjustments, and documentation updates. |

---

## Architecture & tests

The codebase stays cleanly modular across focused pure-stdlib components:

```text
volume-mixer/
├── plugin.toml              # Fenn manifest, page size (620x420), hotkey & [taskbar] config
├── fenn.py                  # Official zero-dependency Fenn Python SDK
├── main.py                  # Entry point, dynamic retime cadence, wheel scroll & event router
├── assets/                  # README pictures and social preview
├── volume_mixer/
│   ├── com.py               # ctypes COM calls, interface ids and default-device lookup
│   ├── models.py            # Sessions, devices and the audio backend interface
│   ├── processes.py         # Which app a sound belongs to: helper processes, names and stable keys
│   ├── wasapi.py            # Reads and sets volumes, mutes and default devices
│   ├── watcher.py           # COM callbacks for changes made elsewhere in Windows
│   ├── booster.py           # Zero-dependency WASAPI Process Loopback >100%–600% volume booster
│   ├── app_icons.py         # Win32 HICON/MSIX PNG extractor, disk cache & icon colours
│   ├── state.py             # Drags, pins, devices, boost state, card order & ducking
│   └── views/
│       ├── kit.py           # Colours, badges, tiles, pills and level bars
│       ├── shared.py        # Cards used by both the popup and the page
│       ├── taskbar.py       # Taskbar item, hover preview and popup
│       └── notch.py         # Notch tiles and page
├── tests/
│   └── test_mixer.py        # Unit, UI invariant, drag/pin state, device switching & live WASAPI tests
└── LICENSE
```

```mermaid
%% Generated by https://gitdiagram.com/oscard-06/fenn-volume_mixer
flowchart TD

subgraph group_host["Fenn Integration"]
  node_fenn["Fenn Plugin API<br/>[fenn.py]"]
  node_entry["Event Orchestrator<br/>[main.py]"]
end

subgraph group_domain["Mixer Domain"]
  node_controller["Mixer Controller<br/>[state.py]"]
  node_settings[("Mixer Preferences<br/>[state.py]")]
end

subgraph group_audio["Audio and Icons"]
  node_wasapi["WASAPI Audio Backend<br/>[wasapi.py]"]
  node_icons["App Icon Cache<br/>[app_icons.py]"]
end

subgraph group_presentation["Mixer Surfaces"]
  node_views["Shared Cards and Colours<br/>[views/shared.py, kit.py]"]
  node_taskbar["Taskbar Pill and Panels<br/>[views/taskbar.py]"]
  node_notch["Notch Tiles and Page<br/>[views/notch.py]"]
end

node_user(("User"))
node_windows["Windows Core Audio"]

node_user -->|"uses surfaces"| node_fenn
node_fenn -->|"dispatches events"| node_entry
node_entry -->|"handles controls"| node_controller
node_entry -->|"builds views"| node_views
node_entry -->|"emits updates"| node_fenn
node_fenn -->|"sends messages"| node_entry
node_controller -->|"reads and controls"| node_wasapi
node_wasapi -->|"calls Core Audio"| node_windows
node_controller -->|"gets app icons"| node_icons
node_controller -->|"loads and saves"| node_settings
node_views -->|"creates UI nodes"| node_fenn
node_views -->|"renders surfaces"| node_taskbar
node_views -->|"renders surfaces"| node_notch
node_user -->|"adjusts mixer"| node_entry

click node_fenn "https://github.com/oscard-06/fenn-volume_mixer/blob/main/fenn.py"
click node_entry "https://github.com/oscard-06/fenn-volume_mixer/blob/main/main.py"
click node_controller "https://github.com/oscard-06/fenn-volume_mixer/blob/main/volume_mixer/state.py"
click node_settings "https://github.com/oscard-06/fenn-volume_mixer/blob/main/volume_mixer/state.py"
click node_wasapi "https://github.com/oscard-06/fenn-volume_mixer/blob/main/volume_mixer/wasapi.py"
click node_icons "https://github.com/oscard-06/fenn-volume_mixer/blob/main/volume_mixer/app_icons.py"
click node_views "https://github.com/oscard-06/fenn-volume_mixer/blob/main/volume_mixer/views/shared.py"
click node_taskbar "https://github.com/oscard-06/fenn-volume_mixer/blob/main/volume_mixer/views/taskbar.py"
click node_notch "https://github.com/oscard-06/fenn-volume_mixer/blob/main/volume_mixer/views/notch.py"

classDef toneNeutral fill:#f8fafc,stroke:#334155,stroke-width:1.5px,color:#0f172a
classDef toneBlue fill:#dbeafe,stroke:#2563eb,stroke-width:1.5px,color:#172554
classDef toneAmber fill:#fef3c7,stroke:#d97706,stroke-width:1.5px,color:#78350f
classDef toneMint fill:#dcfce7,stroke:#16a34a,stroke-width:1.5px,color:#14532d
classDef toneRose fill:#ffe4e6,stroke:#e11d48,stroke-width:1.5px,color:#881337
classDef toneIndigo fill:#e0e7ff,stroke:#4f46e5,stroke-width:1.5px,color:#312e81
classDef toneTeal fill:#ccfbf1,stroke:#0f766e,stroke-width:1.5px,color:#134e4a
class node_fenn,node_entry,node_user toneBlue
class node_controller,node_settings toneAmber
class node_wasapi,node_icons toneMint
class node_views,node_taskbar,node_notch toneRose
class node_windows toneIndigo
```

Run the full test suite anytime:

```powershell
python -m unittest discover -s tests -v
```

> [!NOTE]
> **Development disclosure:** Google Antigravity and Claude Code were used to aid development, refactoring and testing. The README pictures are drawn from the plugin's own views with sample apps, using [Phosphor](https://phosphoricons.com) icons (MIT). App logos belong to their owners.

<div align="center">

Licensed under the [MIT Licence](LICENSE). Built with pure Python stdlib for [Fenn](https://fenn.click).

</div>
