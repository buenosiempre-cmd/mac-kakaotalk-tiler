#!/usr/bin/env python3
"""Unit tests for newest-first tiling, migration, and window matching."""
from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TILE = ROOT / "kakao-tile.py"

spec = importlib.util.spec_from_file_location("kakao_tile", TILE)
assert spec is not None and spec.loader is not None
tile = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tile)


def room(name: str, x: int = 0, idx: int = 1) -> dict:
    return dict(name=name, x=x, y=40, w=400, h=800, idx=idx)


class OrderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = dict(tile.DEFAULTS)
        self.cfg["data_dir"] = self.tmp.name
        self.cfg["max_chats"] = 3

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_newest_first_visible_slots(self) -> None:
        ordered = ["RoomA", "RoomB", "RoomC", "RoomD"]
        visible, overflow = tile.visible_and_overflow(ordered, 3)
        self.assertEqual(visible, ["RoomA", "RoomB", "RoomC"])
        self.assertEqual(overflow, ["RoomD"])

    def test_new_rooms_insert_at_slot_1(self) -> None:
        tile.save_order(self.cfg, ["RoomA", "RoomB"])
        rooms = [room("RoomA", 500, 2), room("RoomB", 900, 3), room("RoomC", 100, 1)]
        ordered = tile.resolve_order(rooms, self.cfg, active="RoomC")
        self.assertEqual(ordered[0], "RoomC")
        self.assertEqual(ordered[1:], ["RoomA", "RoomB"])

    def test_multiple_new_rooms_put_active_first(self) -> None:
        tile.save_order(self.cfg, ["RoomA"])
        rooms = [
            room("RoomA", 500, 3),
            room("RoomB", 100, 2),
            room("RoomC", 200, 1),
        ]
        ordered = tile.resolve_order(rooms, self.cfg, active="RoomB")
        self.assertEqual(ordered[:2], ["RoomB", "RoomC"])
        self.assertEqual(ordered[2], "RoomA")

    def test_visible_slot_click_does_not_reorder(self) -> None:
        ordered = ["RoomA", "RoomB", "RoomC", "RoomD"]
        new, promoted = tile.promote_overflow(ordered, "RoomB", 3)
        self.assertIsNone(promoted)
        self.assertEqual(new, ordered)

    def test_overflow_promotion_moves_to_slot_1(self) -> None:
        ordered = ["RoomA", "RoomB", "RoomC", "RoomD", "RoomE"]
        new, promoted = tile.promote_overflow(ordered, "RoomE", 3)
        self.assertEqual(promoted, "RoomE")
        self.assertEqual(new, ["RoomE", "RoomA", "RoomB", "RoomC", "RoomD"])
        visible, overflow = tile.visible_and_overflow(new, 3)
        self.assertEqual(visible, ["RoomE", "RoomA", "RoomB"])
        self.assertEqual(overflow, ["RoomC", "RoomD"])

    def test_migration_reverses_old_order_once(self) -> None:
        path = tile.order_path(self.cfg)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("OldA\nOldB\nOldC\n", encoding="utf8")
        first = tile.load_order(self.cfg)
        self.assertEqual(first, ["OldC", "OldB", "OldA"])
        marker = tile.format_path(self.cfg)
        self.assertEqual(marker.read_text(encoding="utf8").strip(), "newest-first")
        second = tile.load_order(self.cfg)
        self.assertEqual(second, ["OldC", "OldB", "OldA"])

    def test_migration_skipped_when_marker_present(self) -> None:
        tile.format_path(self.cfg).write_text("newest-first\n", encoding="utf8")
        tile.order_path(self.cfg).write_text("KeepA\nKeepB\n", encoding="utf8")
        self.assertEqual(tile.load_order(self.cfg), ["KeepA", "KeepB"])

    def test_overflow_room_names_newest_first(self) -> None:
        tile.save_order(self.cfg, ["RoomA", "RoomB", "RoomC", "RoomD"])
        overflow = tile.overflow_room_names(self.cfg, ["RoomA", "RoomB", "RoomC", "RoomD"])
        self.assertEqual(overflow, {"RoomD"})


class ActiveWindowTests(unittest.TestCase):
    def test_main_window_beats_floating_axwindows_front(self) -> None:
        wins = [
            dict(name="PinnedRoom", floating=True, x=0, y=0, w=400, h=800),
            dict(name="OverflowRoom", floating=False, x=900, y=0, w=400, h=800),
            dict(name="카카오톡", floating=False, x=0, y=0, w=300, h=800),
        ]
        active = tile.resolve_active_chat("OverflowRoom", "PinnedRoom", wins)
        self.assertEqual(active, "OverflowRoom")

    def test_fallback_skips_always_on_top_window(self) -> None:
        wins = [
            dict(name="PinnedRoom", floating=True),
            dict(name="VisibleRoom", floating=False),
        ]
        active = tile.resolve_active_chat("", "", wins)
        self.assertEqual(active, "VisibleRoom")

    def test_photo_and_main_list_are_ignored(self) -> None:
        wins = [
            dict(name="카카오톡", floating=False),
            dict(name="VisibleRoom", floating=False),
        ]
        self.assertEqual(tile.resolve_active_chat("카카오톡", "나의 프로필 사진", wins), "VisibleRoom")
        self.assertIsNone(
            tile.resolve_active_chat("보낸이, 2026. 1. 2.", "앨범", [dict(name="카카오톡")])
        )

    def test_raise_order_skips_floating_and_puts_slot_1_last(self) -> None:
        names = tile.raise_order(
            ["OldRoom"],
            ["Slot1", "Slot2", "Slot3"],
            floating={"Slot2"},
        )
        self.assertEqual(names, ["OldRoom", "Slot3", "Slot1"])


class CoreGraphicsFallbackTests(unittest.TestCase):
    def test_empty_cg_names_are_kept_by_pid(self) -> None:
        raw = [
            dict(pid=42, owner="KakaoTalk", name="", layer=0, x=10, y=20, w=400, h=800),
            dict(pid=99, owner="Other", name="", layer=0, x=0, y=0, w=100, h=100),
        ]
        kept = tile.filter_cg_windows(raw, 42)
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0]["pid"], 42)
        self.assertEqual(kept[0]["name"], "")

    def test_empty_cg_name_matches_ax_by_bounds(self) -> None:
        ax = dict(name="RoomA", x=100, y=40, w=400, h=800)
        cg = [dict(name="", x=102, y=41, w=400, h=798, layer=3)]
        matched = tile.match_cg_window(ax, cg)
        self.assertIsNotNone(matched)
        annotated = tile.annotate_floating([ax], cg)
        self.assertTrue(annotated[0]["floating"])
        self.assertEqual(annotated[0]["layer"], 3)

    def test_named_cg_window_still_matches(self) -> None:
        ax = dict(name="RoomA", x=100, y=40, w=400, h=800)
        cg = [
            dict(name="Other", x=0, y=0, w=10, h=10, layer=0),
            dict(name="RoomA", x=100, y=40, w=400, h=800, layer=0),
        ]
        matched = tile.match_cg_window(ax, cg)
        self.assertEqual(matched["name"], "RoomA")
        self.assertFalse(tile.annotate_floating([ax], cg)[0]["floating"])


if __name__ == "__main__":
    unittest.main()
