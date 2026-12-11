#!/usr/bin/env python3
"""Assert-based checks for plugin-manager.py parsing and classification."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("plugin_manager", ROOT / "plugin-manager.py")
pm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pm)

PLUGINS = [
    {"id": "omaplug", "name": "Plugin Manager", "kinds": ["bar-widget"], "enabled": True, "firstParty": False},
    {"id": "omarchy.workspaces", "name": "Workspaces", "kinds": ["bar-widget"], "enabled": True, "firstParty": True},
    {"id": "io.github.katsari.nook", "name": "Nook", "kinds": ["bar-widget"], "enabled": True, "firstParty": False},
    {"id": "io.github.moneytosms.ssh-dock", "name": "SSH", "kinds": ["bar-widget"], "enabled": False, "firstParty": False},
    {"id": "omarchy.clock", "name": "Clock", "kinds": ["bar-widget"], "enabled": False, "firstParty": True},
    {"id": "expose.window-overview", "name": "Expose", "kinds": ["overlay"], "enabled": True, "firstParty": False},
    {"id": "noel.bunkialo", "name": "Bunkialo", "kinds": ["service"], "enabled": False, "firstParty": False},
]

CONFIG = {
    "bar": {
        "layout": {
            "left": [{"id": "omarchy.workspaces"}, {"id": "omaplug"}],
            "right": [
                {
                    "id": "io.github.katsari.nook",
                    "items": [
                        {"id": "io.github.moneytosms.ssh-dock", "serversJson": "[]"},
                        "omarchy.tailscale",
                    ],
                },
            ],
            "tray": [{"id": "superwhisper.panel"}],
        }
    }
}


class ClassifyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rows, self.orphans = pm.classify(PLUGINS, CONFIG)
        self.by_id = {row["id"]: row for row in self.rows}

    def test_top_level_bar_widgets_are_in_bar_with_placement(self) -> None:
        row = self.by_id["omaplug"]
        self.assertEqual(row["state"], "in-bar")
        self.assertEqual((row["section"], row["index"]), ("left", 1))
        self.assertIsNone(row["warning"])

    def test_nested_items_are_flagged_not_in_bar(self) -> None:
        row = self.by_id["io.github.moneytosms.ssh-dock"]
        self.assertEqual(row["state"], "nested")
        self.assertEqual(row["host"], "io.github.katsari.nook")
        self.assertEqual(row["warning"], pm.NESTED_WARNING)

    def test_enabled_off_bar_and_disabled(self) -> None:
        self.assertEqual(self.by_id["expose.window-overview"]["state"], "enabled")
        self.assertEqual(self.by_id["omarchy.clock"]["state"], "disabled")
        self.assertEqual(self.by_id["noel.bunkialo"]["state"], "disabled")

    def test_layout_ids_without_plugin_are_orphans(self) -> None:
        self.assertEqual(self.orphans, ["omarchy.tailscale", "superwhisper.panel"])

    def test_every_plugin_gets_exactly_one_row(self) -> None:
        self.assertEqual(len(self.rows), len(PLUGINS))
        self.assertEqual(len({row["id"] for row in self.rows}), len(PLUGINS))

    def test_top_level_wins_over_nested_duplicate(self) -> None:
        config = {"bar": {"layout": {
            "left": [{"id": "omarchy.clock"}],
            "right": [{"id": "host", "items": ["omarchy.clock"]}],
        }}}
        rows, _ = pm.classify([{"id": "omarchy.clock", "enabled": True}], config)
        self.assertEqual(rows[0]["state"], "in-bar")

    def test_empty_or_malformed_layout_does_not_crash(self) -> None:
        rows, orphans = pm.classify([{"id": "a", "enabled": False}], {"bar": {"layout": {"left": "bad"}}})
        self.assertEqual((rows[0]["state"], orphans), ("disabled", []))
        rows, orphans = pm.classify([{"id": "a", "enabled": False}], {})
        self.assertEqual((rows[0]["state"], orphans), ("disabled", []))


class VerifyPlacementTest(unittest.TestCase):
    def test_section_and_index_are_checked(self) -> None:
        self.assertTrue(pm.verify_placement(CONFIG, "omaplug", "left"))
        self.assertTrue(pm.verify_placement(CONFIG, "omaplug", "left", 1))
        self.assertFalse(pm.verify_placement(CONFIG, "omaplug", "left", 0))
        self.assertFalse(pm.verify_placement(CONFIG, "omaplug", "right"))

    def test_nested_child_is_not_a_top_level_placement(self) -> None:
        self.assertFalse(pm.verify_placement(CONFIG, "io.github.moneytosms.ssh-dock", "right"))


class GitParsingTest(unittest.TestCase):
    def test_submodule_status_flags(self) -> None:
        text = (
            " 42d97a3ae3fdefde6b2a190e4018430b646e25a1 desktop/.config/omarchy/plugins/omaplug (v1.7.4)\n"
            "+5bd4cc1985f0e5d6f1a61fbd385f164b2a6cb44a desktop/.config/omarchy/plugins/io.github.katsari.nook (heads/main)\n"
            "-00ae22d97ad47441e33dd1932f78c2d8d9b55181 desktop/.config/omarchy/plugins/io.github.moneytosms.asus\n"
        )
        rows = pm.parse_submodule_status(text)
        self.assertEqual([r["pointer"] for r in rows], ["match", "moved", "uninitialized"])
        self.assertEqual(rows[1]["id"], "io.github.katsari.nook")

    def test_dirty_counts_nonblank_porcelain_lines(self) -> None:
        self.assertEqual(pm.parse_dirty(""), 0)
        self.assertEqual(pm.parse_dirty(" M Panel.qml\n?? new.txt\n"), 2)

    def test_counts_are_ahead_then_behind(self) -> None:
        self.assertEqual(pm.parse_counts("2\t5\n".strip()), (2, 5))
        self.assertEqual(pm.parse_counts("0 3"), (0, 3))

    def test_malformed_counts_raise(self) -> None:
        with self.assertRaises(ValueError):
            pm.parse_counts("garbage")


if __name__ == "__main__":
    unittest.main(verbosity=2)
