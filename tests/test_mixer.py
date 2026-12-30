"""Automated unit and live-Windows integration tests for the Volume Mixer plugin."""

from __future__ import annotations

import array
from dataclasses import replace
import os
from pathlib import Path
import struct
import tempfile
import tracemalloc
import unittest
import zlib

from volume_mixer.app_icons import IconCache, extract_resource_png, icon_tint
from volume_mixer.booster import apply_boost_buffer
from volume_mixer.models import (
    RawDevice,
    RawEndpoint,
    RawSession,
    SESSION_STATE_ACTIVE,
    SESSION_STATE_INACTIVE,
)
from volume_mixer.processes import make_app_key, owner_pid
from volume_mixer.state import MixerController
from volume_mixer.views import build_bar, build_page, build_popup, build_preview, build_tile
from volume_mixer.wasapi import WasapiMixer


class _MemoryStore:
    def __init__(self) -> None:
        self.data: dict = {}

    def load(self, name: str, default=None):
        return self.data.get(name, default)

    def save(self, name: str, value) -> None:
        self.data[name] = value


class _FakeBackend:
    def __init__(self, sessions: list[RawSession]) -> None:
        self.device_name = "Headphones (Studio USB)"
        self.master_volume = 0.72
        self.master_muted = False
        self.master_peak = 0.25
        self.sessions: dict[str, RawSession] = {s.app_key: s for s in sessions}
        self.read_calls = 0
        self.devices = [
            RawDevice("out-1", "Headphones (Studio USB)", False, True),
            RawDevice("out-2", "Speakers (Realtek Audio)", False, False),
            RawDevice("in-1", "Microphone (Webcam)", True, True),
            RawDevice("in-2", "Microphone (Studio USB)", True, False),
        ]
        self.device_reads = 0
        self.switch_works = True
        self.volumes_at_switch: dict[str, float] = {}

    def read_devices(self) -> list[RawDevice]:
        self.device_reads += 1
        return list(self.devices)

    def set_default_device(self, device_id: str) -> bool:
        self.volumes_at_switch = {k: s.volume for k, s in self.sessions.items()}
        if not self.switch_works:
            return False
        kind = next(d.is_input for d in self.devices if d.device_id == device_id)
        self.devices = [
            replace(d, is_default=d.device_id == device_id) if d.is_input == kind else d for d in self.devices
        ]
        return True

    def read_snapshot(self) -> RawEndpoint:
        self.read_calls += 1
        return RawEndpoint(
            device_id="fake-dev-1",
            device_name=self.device_name,
            master_volume=self.master_volume,
            master_muted=self.master_muted,
            master_peak=self.master_peak,
            sessions=list(self.sessions.values()),
        )

    def set_master_volume(self, level: float) -> bool:
        self.master_volume = max(0.0, min(1.0, float(level)))
        return True

    def set_master_muted(self, muted: bool) -> bool:
        self.master_muted = bool(muted)
        return True

    def set_app_volume(self, app_key: str, level: float) -> bool:
        cur = self.sessions.get(app_key)
        if not cur:
            return False
        self.sessions[app_key] = RawSession(
            app_key=cur.app_key,
            display_name=cur.display_name,
            exe_path=cur.exe_path,
            icon_resource=cur.icon_resource,
            state=cur.state,
            volume=max(0.0, min(1.0, float(level))),
            muted=cur.muted,
            peak=cur.peak,
            is_system_sounds=cur.is_system_sounds,
            pids=cur.pids,
        )
        return True

    def set_app_muted(self, app_key: str, muted: bool) -> bool:
        cur = self.sessions.get(app_key)
        if not cur:
            return False
        self.sessions[app_key] = RawSession(
            app_key=cur.app_key,
            display_name=cur.display_name,
            exe_path=cur.exe_path,
            icon_resource=cur.icon_resource,
            state=cur.state,
            volume=cur.volume,
            muted=bool(muted),
            peak=cur.peak,
            is_system_sounds=cur.is_system_sounds,
            pids=cur.pids,
        )
        return True


def _collect_ids(node, acc: list[str] | None = None) -> list[str]:
    if acc is None:
        acc = []
    if isinstance(node, dict):
        if "id" in node and isinstance(node["id"], str) and node.get("type") in {
            "button",
            "toggle",
            "slider",
            "input",
            "chips",
            "canvas",
        }:
            acc.append(node["id"])
        for child in node.get("children") or []:
            _collect_ids(child, acc)
    return acc


def _collect_types(node, acc: set[str] | None = None) -> set[str]:
    if acc is None:
        acc = set()
    if isinstance(node, dict):
        if "type" in node:
            acc.add(node["type"])
        for child in node.get("children") or []:
            _collect_types(child, acc)
    return acc


class _FakeBooster:
    def __init__(self, supported: bool = True) -> None:
        self._supported = supported
        self.targets: dict[str, tuple[tuple[int, ...], float]] = {}
        self.device_id: str | None = None
        self.stopped_count = 0

    @property
    def supported(self) -> bool:
        return self._supported

    def sync(self, targets: dict[str, tuple[tuple[int, ...], float]], device_id: str | None) -> None:
        self.targets = dict(targets)
        self.device_id = device_id

    def get_peak(self, app_key: str) -> float:
        return 0.55 if app_key in self.targets else 0.0

    def stop_all(self) -> None:
        self.targets.clear()
        self.stopped_count += 1


class VolumeMixerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        self.now = 100.0
        self.store = _MemoryStore()
        self.fake_png = self.data_dir / "fake_app.png"
        self.fake_png.write_bytes(b"\x89PNG\r\n\x1a\n")

        self.sessions = [
            RawSession("app:spotify:1", "Spotify", None, None, SESSION_STATE_ACTIVE, 0.80, False, 0.42, False, pids=(1001,)),
            RawSession("app:discord:2", "Discord", None, None, SESSION_STATE_INACTIVE, 1.00, False, 0.00, False, pids=(1002,)),
            RawSession("app:chrome:3", "Google Chrome", None, None, SESSION_STATE_ACTIVE, 0.60, True, 0.00, False, pids=(1003,)),
            RawSession("system-sounds", "System Sounds", None, None, SESSION_STATE_INACTIVE, 0.90, False, 0.00, True, pids=()),
        ]
        self.backend = _FakeBackend(self.sessions)
        self.booster = _FakeBooster()
        self.icons = IconCache(self.data_dir)
        self.ctrl = MixerController(
            self.backend,
            self.icons,
            self.store,
            clock=lambda: self.now,
            booster=self.booster,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sorting_and_filtering(self) -> None:
        self.ctrl.toggle_pin("app:discord:2")
        snap = self.ctrl.refresh()
        names = [a.name for a in snap.apps]
        # Playing apps first (alphabetical: Google Chrome, Spotify), then pinned idle (Discord), then System Sounds.
        self.assertEqual(names, ["Google Chrome", "Spotify", "Discord", "System Sounds"])

        self.assertEqual([a.name for a in self.ctrl.set_filter("Muted").filtered_apps], ["Google Chrome"])
        self.assertEqual([a.name for a in self.ctrl.set_filter("Pinned").filtered_apps], ["Discord"])
        self.assertEqual([a.name for a in self.ctrl.set_filter("All").filtered_apps], names)
        self.assertEqual([a.name for a in self.ctrl.set_search_query("spot").filtered_apps], ["Spotify"])

    def test_drag_anchor_live_readout_and_auto_unmute(self) -> None:
        self.ctrl.refresh()
        reads_before = self.backend.read_calls

        # Mid-drag ticks update displayed volume live without COM reads or moving slider anchor.
        s1 = self.ctrl.set_app_volume("app:chrome:3", 0.35, is_commit=False)
        ch1 = next(a for a in s1.apps if a.key == "app:chrome:3")
        self.assertAlmostEqual(ch1.volume, 0.35, places=2)
        self.assertAlmostEqual(ch1.slider_value, 0.60, places=2)
        self.assertFalse(ch1.muted)  # auto-unmuted when dragged above 0

        self.now += 0.03
        s2 = self.ctrl.set_app_volume("app:chrome:3", 0.48, is_commit=False)
        ch2 = next(a for a in s2.apps if a.key == "app:chrome:3")
        self.assertAlmostEqual(ch2.volume, 0.48, places=2)
        self.assertAlmostEqual(ch2.slider_value, 0.60, places=2)
        self.assertEqual(self.backend.read_calls, reads_before)

        # Commit syncs slider anchor cleanly to final volume.
        self.now += 0.03
        s3 = self.ctrl.set_app_volume("app:chrome:3", 0.52, is_commit=True)
        ch3 = next(a for a in s3.apps if a.key == "app:chrome:3")
        self.assertAlmostEqual(ch3.volume, 0.52, places=2)
        self.assertAlmostEqual(ch3.slider_value, 0.52, places=2)

    def test_sticky_pins_preserve_order_and_survive_offline_sessions(self) -> None:
        self.ctrl.toggle_pin("app:discord:2")
        self.ctrl.toggle_pin("app:spotify:1")
        snap = self.ctrl.refresh()
        self.assertEqual([a.key for a in snap.pinned_apps], ["app:discord:2", "app:spotify:1"])

        # Remove Discord session as if Discord closed or restarted WebRTC.
        self.backend.sessions.pop("app:discord:2")
        snap = self.ctrl.refresh()
        self.assertEqual([a.key for a in snap.pinned_apps], ["app:discord:2", "app:spotify:1"])
        self.assertTrue(snap.pinned_apps[0].offline)
        # With few apps there is no "Pinned" filter to click, so it must be unpinnable from the full list.
        self.assertIn("pin:app:discord:2", _collect_ids(build_popup(snap)[0]))
        # Unpinned bar uses native segments; pinning switches to custom view with real app icons.
        bar = build_bar(snap)
        self.assertIn("view", bar)
        self.assertNotIn("segments", bar)
        self.assertGreater(bar["width"], 80)

    def test_locked_card_order_while_ui_open(self) -> None:
        initial = self.ctrl.refresh()
        initial_order = [a.key for a in initial.apps]
        self.ctrl.set_ui_open(True)

        # Discord starts playing while popup is open; order stays frozen so buttons don't jump.
        self.backend.sessions["app:discord:2"] = RawSession(
            "app:discord:2", "Discord", None, None, SESSION_STATE_ACTIVE, 1.00, False, 0.50, False
        )
        mid = self.ctrl.refresh()
        self.assertEqual([a.key for a in mid.apps], initial_order)

        # Closing UI releases lock and re-sorts cleanly.
        self.ctrl.set_ui_open(False)
        reopened = self.ctrl.refresh()
        self.assertEqual([a.key for a in reopened.apps][0], "app:discord:2")

    def test_canonical_keys_ignore_updater_and_store_versions(self) -> None:
        k1 = make_app_key(False, r"C:\Users\u\AppData\Local\Discord\app-1.0.9270\Discord.exe", "", "", "")
        k2 = make_app_key(False, r"C:\Users\u\AppData\Local\Discord\app-1.0.9999\Discord.exe", "", "", "")
        self.assertEqual(k1, k2)

        s1 = make_app_key(False, r"C:\Program Files\WindowsApps\Gegucha.Fenn_0.6.3.0_x64__abc\fenn.exe", "", "", "")
        s2 = make_app_key(False, r"C:\Program Files\WindowsApps\Gegucha.Fenn_0.7.1.0_x64__abc\fenn.exe", "", "", "")
        self.assertEqual(s1, s2)

    def test_helpers_group_under_their_app(self) -> None:
        table = {
            10: (1, "explorer.exe"),
            20: (10, "cider.exe"),
            30: (20, "msedgewebview2.exe"),
            31: (30, "msedgewebview2.exe"),
            40: (50, "msedgewebview2.exe"),
            50: (1, "svchost.exe"),
            60: (20, "chrome.exe"),
        }
        self.assertEqual(owner_pid(31, table), 20)  # nested WebView2 -> Cider
        self.assertEqual(owner_pid(40, table), 40)  # WebView2 started by Windows stays itself
        self.assertEqual(owner_pid(60, table), 60)  # ordinary child process untouched
        self.assertEqual(owner_pid(99, table), 99)  # unknown pid

    def test_duck_others_exempts_pinned_and_restores_on_shutdown(self) -> None:
        self.ctrl.toggle_pin("app:discord:2")
        snap = self.ctrl.toggle_duck(True)

        by_key = {a.key: a for a in snap.apps}
        self.assertAlmostEqual(by_key["app:discord:2"].volume, 1.00, places=2)
        self.assertAlmostEqual(by_key["system-sounds"].volume, 0.90, places=2)
        self.assertAlmostEqual(by_key["app:spotify:1"].volume, 0.40, places=2)
        self.assertAlmostEqual(by_key["app:chrome:3"].volume, 0.30, places=2)

        snap = self.ctrl.set_duck_percent(70)
        by_key = {a.key: a for a in snap.apps}
        self.assertAlmostEqual(by_key["app:spotify:1"].volume, 0.24, places=2)

        self.ctrl.shutdown_cleanup()
        self.assertAlmostEqual(self.backend.sessions["app:spotify:1"].volume, 0.80, places=2)
        self.assertAlmostEqual(self.backend.sessions["app:chrome:3"].volume, 0.60, places=2)

    def test_manual_drag_and_pin_restore_during_ducking(self) -> None:
        snap = self.ctrl.toggle_duck(True)
        # Spotify ducked to 0.40; dragging it manually to 0.75 must NOT be re-ducked on refresh.
        self.ctrl.set_app_volume("app:spotify:1", 0.75, is_commit=True)
        self.now += 1.0
        snap = self.ctrl.refresh()
        spot = next(a for a in snap.apps if a.key == "app:spotify:1")
        self.assertAlmostEqual(spot.volume, 0.75, places=2)
        self.assertFalse(spot.ducked)

        # Pinning ducked Chrome immediately reflects its restored pre-duck baseline (0.60) in the snapshot.
        snap = self.ctrl.toggle_pin("app:chrome:3")
        chrome = next(a for a in snap.apps if a.key == "app:chrome:3")
        self.assertAlmostEqual(chrome.volume, 0.60, places=2)
        self.assertFalse(chrome.ducked)

    def test_scroll_accumulation_and_clamping(self) -> None:
        self.ctrl.refresh()
        # Two small touchpad ticks (0.25 * 0.04 = 0.01 each) accumulate cleanly.
        snap = self.ctrl.step_master_volume(0.25)
        self.assertAlmostEqual(snap.master_volume, 0.73, places=2)
        snap = self.ctrl.step_master_volume(20.0)
        self.assertEqual(snap.master_volume, 1.0)
        snap = self.ctrl.step_master_volume(-40.0)
        self.assertEqual(snap.master_volume, 0.0)

    def test_views_are_responsive_and_free_of_duplicate_ids(self) -> None:
        # Unpinned bar uses native segments strictly <= 14 chars.
        unpinned_snap = self.ctrl.refresh()
        unpinned_bar = build_bar(unpinned_snap)
        self.assertTrue(1 <= len(unpinned_bar["segments"]) <= 4)
        for seg in unpinned_bar["segments"]:
            self.assertLessEqual(len(seg["text"]), 14)

        # Pin an app with an image path and ensure the bar switches to a custom view containing image.
        self.ctrl.toggle_pin("app:spotify:1")
        snap = self.ctrl.refresh()
        spot_with_img = replace(snap.pinned_apps[0], icon_path=str(self.fake_png))
        snap = replace(snap, pinned_apps=[spot_with_img])

        for sz, w, h in (("small", 44, 44), ("wide", 104, 36), ("large", 104, 104)):
            tile = build_tile(snap, sz, w, h)
            types = _collect_types(tile)
            self.assertFalse(types & {"slider", "input", "list", "chips"})

        pinned_bar = build_bar(snap)
        self.assertNotIn("segments", pinned_bar)
        self.assertIn("image", _collect_types(pinned_bar["view"]))

        preview = build_preview(snap, inner_width=276)
        self.assertEqual(_collect_ids(preview), [])

        popup_view, title, actions = build_popup(snap, inner_width=392)
        self.assertEqual(title, "Volume Mixer")
        self.assertEqual(len(actions), 2)
        pop_ids = _collect_ids(popup_view)
        self.assertEqual(len(pop_ids), len(set(pop_ids)))

        wide_page, page_actions = build_page(snap, inner_width=588)
        self.assertEqual(len(page_actions), 2)
        self.assertIn("grid", _collect_types(wide_page))
        page_ids = _collect_ids(wide_page)
        self.assertEqual(len(page_ids), len(set(page_ids)))

        narrow_page, _ = build_page(snap, inner_width=340)
        self.assertIn("grid", _collect_types(narrow_page))

    def _defaults(self) -> list[str]:
        return [d.device_id for d in self.backend.devices if d.is_default]

    def test_switching_output_and_input(self) -> None:
        def rows(view) -> list[str]:
            return [i for i in _collect_ids(view) if i.startswith("device:")]

        snap = self.ctrl.refresh()
        self.assertEqual(rows(build_popup(snap)[0]), [])
        self.assertIn("menu:output", [m["id"] for m in build_bar(snap)["menu"]])

        snap = self.ctrl.set_device_picker("input")
        for view in (build_popup(snap)[0], build_page(snap)[0]):
            self.assertEqual(rows(view), ["device:in-1", "device:in-2"])

        snap = self.ctrl.set_default_device("in-2")
        self.assertEqual(self._defaults(), ["out-1", "in-2"])
        self.assertIsNone(snap.device_picker)
        self.assertTrue(next(d for d in snap.devices if d.device_id == "in-2").is_default)

        # An id that is no longer listed never reaches Windows.
        self.ctrl.set_default_device("unplugged")
        self.assertEqual(self._defaults(), ["out-1", "in-2"])

        # A refused switch keeps the list open and says so.
        self.backend.switch_works = False
        self.ctrl.set_device_picker("output")
        snap = self.ctrl.set_default_device("out-2")
        self.assertEqual((snap.device_picker, snap.device_error), ("output", True))
        self.assertEqual(self._defaults(), ["out-1", "in-2"])

    def test_output_switch_unducks_the_old_device_and_drops_master_boost(self) -> None:
        self.ctrl.refresh()
        self.ctrl.set_boost_enabled(True)
        self.ctrl.set_master_volume(1.8)
        self.ctrl.toggle_duck(True)
        self.assertAlmostEqual(self.backend.sessions["app:spotify:1"].volume, 0.40)

        snap = self.ctrl.set_default_device("out-2")
        self.assertAlmostEqual(self.backend.volumes_at_switch["app:spotify:1"], 0.80)
        self.assertAlmostEqual(self.backend.sessions["app:spotify:1"].volume, 0.40)
        self.assertLessEqual(snap.master_volume, 1.0)

    def test_devices_are_reread_only_while_a_panel_is_open(self) -> None:
        self.ctrl.refresh()
        self.now += 10
        self.ctrl.refresh()
        self.assertEqual(self.backend.device_reads, 1)
        self.ctrl.set_ui_open(True)
        self.ctrl.refresh()
        self.now += 0.14
        self.ctrl.refresh()
        self.assertEqual(self.backend.device_reads, 2)

    def test_boost_soft_limiter_and_lifecycle(self) -> None:
        # Soft limiter stays linear below 0.80 and smoothly caps 600% overdrive below 1.0.
        buf = array.array("f", [0.1, -0.1, 0.5, -0.5])
        out, peak = apply_boost_buffer(buf, 6.0)
        self.assertAlmostEqual(out[0], 0.6, places=4)
        self.assertAlmostEqual(out[1], -0.6, places=4)
        self.assertLessEqual(out[2], 1.0)
        self.assertGreater(out[2], 0.95)
        self.assertGreaterEqual(out[3], -1.0)
        self.assertLessEqual(peak, 1.0)

        # Boost is disabled by default; dragging above 1.0 clamps to 1.0.
        self.ctrl.refresh()
        s0 = self.ctrl.set_app_volume("app:spotify:1", 3.5, is_commit=True)
        spot0 = next(a for a in s0.apps if a.key == "app:spotify:1")
        self.assertEqual(spot0.volume, 1.0)
        self.assertEqual(self.booster.targets, {})

        # Enable boost with a 600% cap and boost Spotify to 450%.
        self.ctrl.set_boost_enabled(True)
        self.ctrl.set_boost_limit(600)
        self.ctrl.set_app_volume("app:spotify:1", 4.5, is_commit=True)
        self.now += 1.0
        snap = self.ctrl.refresh()
        spot = next(a for a in snap.apps if a.key == "app:spotify:1")
        self.assertAlmostEqual(spot.volume, 4.5, places=2)
        self.assertTrue(spot.boosted)
        self.assertFalse(spot.muted)
        # Native WASAPI session stays unmuted (1.0x) while loopback worker adds the extra boost on top.
        self.assertFalse(self.backend.sessions["app:spotify:1"].muted)
        self.assertIn("app:spotify:1", self.booster.targets)
        self.assertAlmostEqual(self.booster.targets["app:spotify:1"][1], 4.5, places=2)

        # Lowering boost cap to 250% clamps active boosted apps cleanly.
        snap = self.ctrl.set_boost_limit(250)
        spot = next(a for a in snap.apps if a.key == "app:spotify:1")
        self.assertAlmostEqual(spot.volume, 2.5, places=2)
        self.assertAlmostEqual(self.booster.targets["app:spotify:1"][1], 2.5, places=2)

        # User-muting a boosted app pauses loopback and shows muted, unmuting resumes boost.
        snap = self.ctrl.toggle_app_mute("app:spotify:1")
        spot = next(a for a in snap.apps if a.key == "app:spotify:1")
        self.assertTrue(spot.muted)
        self.assertNotIn("app:spotify:1", self.booster.targets)

        snap = self.ctrl.toggle_app_mute("app:spotify:1")
        spot = next(a for a in snap.apps if a.key == "app:spotify:1")
        self.assertFalse(spot.muted)
        self.assertIn("app:spotify:1", self.booster.targets)

        # The limits to choose from show only while boost is on, on both surfaces.
        off = replace(snap, boost_enabled=False)
        for build in (build_popup, build_page):
            ids = _collect_ids(build(snap)[0])
            self.assertIn("boost:600", ids)
            self.assertEqual(len(ids), len(set(ids)))
            self.assertNotIn("boost:600", _collect_ids(build(off)[0]))
            self.assertIn("boost_toggle", _collect_ids(build(off)[0]))

        # Shutdown stops booster and unmutes native dry-path session so app isn't left muted.
        self.ctrl.shutdown_cleanup()
        self.assertEqual(self.booster.targets, {})
        self.assertFalse(self.backend.sessions["app:spotify:1"].muted)

    def test_tint_follows_the_icon_and_falls_back(self) -> None:
        def png(*rgb: int) -> str:
            # Every PNG row filter gets used: the pixels must come out the same.
            rows, stride = [], 32 * 4
            line = bytes((*rgb, 255)) * 32
            for y in range(32):
                method, above = y % 5, line if y else bytes(stride)
                coded = bytearray()
                for i, value in enumerate(line):
                    left = line[i - 4] if i >= 4 else 0
                    corner = above[i - 4] if i >= 4 else 0
                    p = left + above[i] - corner
                    paeth = min((left, above[i], corner), key=lambda v: abs(p - v))
                    guess = (0, left, above[i], (left + above[i]) // 2, paeth)[method]
                    coded.append((value - guess) & 0xFF)
                rows.append(bytes([method]) + bytes(coded))
            chunk = lambda tag, body: struct.pack(">I", len(body)) + tag + body + bytes(4)
            header = struct.pack(">IIBBBBB", 32, 32, 8, 6, 0, 0, 0)
            path = self.data_dir / f"{rgb}.png"
            path.write_bytes(
                b"\x89PNG\r\n\x1a\n"
                + chunk(b"IHDR", header)
                + chunk(b"IDAT", zlib.compress(b"".join(rows)))
                + chunk(b"IEND", b"")
            )
            return str(path)

        def strongest(tint: str) -> int:
            channels = [int(tint[i : i + 2], 16) for i in (1, 3, 5)]
            return channels.index(max(channels))

        self.assertEqual([strongest(icon_tint(png(*c), "a")) for c in ((200, 20, 20), (20, 160, 30), (30, 40, 220))],
                         [0, 1, 2])
        broken = self.data_dir / "broken.png"
        broken.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(60))
        fallback = icon_tint(None, "app:grey")
        self.assertRegex(fallback, r"^#[0-9A-F]{6}$")
        self.assertEqual(icon_tint(png(128, 128, 128), "app:grey"), fallback)
        self.assertEqual(icon_tint(str(broken), "app:grey"), fallback)

        # Sizes that would ask for huge buffers, and data far larger than its picture, are harmless.
        def crafted(width: int, height: int, raw: bytes) -> bytes:
            header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
            body = zlib.compress(raw)
            return (
                b"\x89PNG\r\n\x1a\n"
                + struct.pack(">I", 13) + b"IHDR" + header + bytes(4)
                + struct.pack(">I", len(body)) + b"IDAT" + body + bytes(4)
            )

        bomb = crafted(8, 8, bytes(50_000_000))
        for data in (crafted(2**31, 0, b""), crafted(0, 2**31, b""), crafted(2**20, 1, b""), bomb):
            broken.write_bytes(data)
            tracemalloc.start()
            self.assertEqual(icon_tint(str(broken), "app:grey"), fallback)
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
            self.assertLess(peak, 10_000_000)

    def test_live_windows_wasapi_and_system_icon_extraction(self) -> None:
        audio_dll = os.path.expandvars(r"%SystemRoot%\System32\AudioSrv.Dll")
        if os.path.isfile(audio_dll):
            png = extract_resource_png(audio_dll, index=-203, size=48)
            self.assertIsNotNone(png)
            assert png is not None
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

        mixer = WasapiMixer()
        events: list[str] = []
        mixer.start_watcher(events.append)
        try:
            endpoint = mixer.read_snapshot()
            self.assertTrue(endpoint.device_name)
            self.assertGreaterEqual(endpoint.master_volume, 0.0)
            self.assertLessEqual(endpoint.master_volume, 1.0)
            if endpoint.device_id:
                default_ids = [d.device_id for d in mixer.read_devices() if d.is_default and not d.is_input]
                self.assertEqual(default_ids, [endpoint.device_id])
            self.assertFalse(mixer.set_default_device("not-a-device"))
        finally:
            mixer.stop_watcher()


if __name__ == "__main__":
    unittest.main()
