from __future__ import annotations

import json
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pet_core import (
    MoodStage,
    MoodThresholds,
    ShuffleBag,
    StateStore,
    elapsed_since,
    gesture_kind,
    increase_bond,
    mood_stage_for_elapsed,
    normal_ambient_category,
)


class MoodTests(unittest.TestCase):
    def setUp(self) -> None:
        self.thresholds = MoodThresholds(1800, 7200, 21600)

    def test_exact_threshold_boundaries(self) -> None:
        self.assertEqual(mood_stage_for_elapsed(1799, self.thresholds), MoodStage.NORMAL)
        self.assertEqual(mood_stage_for_elapsed(1800, self.thresholds), MoodStage.LONELY)
        self.assertEqual(mood_stage_for_elapsed(7199, self.thresholds), MoodStage.LONELY)
        self.assertEqual(mood_stage_for_elapsed(7200, self.thresholds), MoodStage.ANGRY)
        self.assertEqual(mood_stage_for_elapsed(21599, self.thresholds), MoodStage.ANGRY)
        self.assertEqual(mood_stage_for_elapsed(21600, self.thresholds), MoodStage.CRYING)

    def test_negative_elapsed_is_normal(self) -> None:
        self.assertEqual(mood_stage_for_elapsed(-100, self.thresholds), MoodStage.NORMAL)

    def test_elapsed_uses_utc_and_clamps_clock_rollback(self) -> None:
        now = datetime(2026, 7, 18, 12, 0, tzinfo=timezone.utc)
        prior = (now - timedelta(hours=7)).isoformat().replace("+00:00", "Z")
        future = (now + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
        self.assertEqual(elapsed_since(prior, now), 7 * 3600)
        self.assertEqual(elapsed_since(future, now), 0)


class InteractionTests(unittest.TestCase):
    def test_bond_increases_and_caps(self) -> None:
        self.assertEqual(increase_bond(20, 4), 24)
        self.assertEqual(increase_bond(99, 4), 100)
        self.assertEqual(increase_bond(100, 4), 100)

    def test_click_drag_boundary(self) -> None:
        self.assertEqual(gesture_kind(7, 0, 0.2, movement_threshold=8), "click")
        self.assertEqual(gesture_kind(8, 0, 0.2, movement_threshold=8), "drag")
        self.assertEqual(gesture_kind(0, 0, 0.6, movement_threshold=8), "hold")

    def test_morph_is_an_occasional_normal_ambient(self) -> None:
        self.assertEqual(normal_ambient_category(0.01, 0.12), "ambient")
        self.assertEqual(normal_ambient_category(0.12, 0.12), "calm")

    def test_morph_probability_is_validated(self) -> None:
        with self.assertRaises(ValueError):
            normal_ambient_category(0.5, 1.01)


class ShuffleBagTests(unittest.TestCase):
    def test_never_repeats_adjacent_values(self) -> None:
        bag = ShuffleBag(rng=random.Random(1234), last="happy_a")
        values = ["happy_a", "happy_b", "happy_c", "happy_d"]
        results = [bag.choose(values) for _ in range(100)]
        self.assertNotEqual(results[0], "happy_a")
        self.assertTrue(all(left != right for left, right in zip(results, results[1:])))

    def test_pool_can_expand_without_repeat(self) -> None:
        bag = ShuffleBag(rng=random.Random(7))
        first = bag.choose(["a", "b"])
        second = bag.choose(["a", "b", "c"])
        self.assertNotEqual(first, second)


class StateStoreTests(unittest.TestCase):
    def test_state_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            store = StateStore(path, initial_bond=20)
            state = store.load()
            state["bond"] = 64
            state["last_happy_id"] = "happy_wave"
            state["last_base_idle_id"] = "idle_lie"
            state["window_x"] = -220
            state["window_y"] = 400
            store.save(state)
            loaded = store.load()
            self.assertEqual(loaded["bond"], 64)
            self.assertEqual(loaded["last_happy_id"], "happy_wave")
            self.assertEqual(loaded["last_base_idle_id"], "idle_lie")
            self.assertEqual(loaded["window_x"], -220)

    def test_corrupt_state_is_backed_up(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            path.write_text("{not json", encoding="utf-8")
            store = StateStore(path, initial_bond=20)
            state = store.load()
            self.assertEqual(state["bond"], 20)
            self.assertFalse(path.exists())
            self.assertEqual(len(list(Path(folder).glob("state.broken-*.json"))), 1)

    def test_saved_json_is_valid_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            store = StateStore(path)
            state = store.load()
            store.save(state)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], 1)


if __name__ == "__main__":
    unittest.main()
