from concurrent.futures import ThreadPoolExecutor

from runtime.errors import BusinessError
from tests.helpers import RehearsalCase


class BatchPlanningTests(RehearsalCase):
    def bands(self, *names):
        return [
            {**self.need(), "group_name": name}
            for name in (names or ("Park trio", "River band"))
        ]

    def plan(self, reference="BATCH-A", names=("Park trio", "River band")):
        return self.call("plan-batch", {"plan": reference, "bands": self.bands(*names)}, "viewer")

    def test_plan_covers_all_free_windows_without_holding_anything(self):
        plan = self.plan()
        self.assertEqual(plan["state"], "proposed")
        self.assertEqual(plan["version"], 1)
        self.assertEqual([entry["opening"] for entry in plan["assignments"]], ["WIN-SOUTH", "WIN-EAST"])
        self.assertEqual(plan["unassigned"], [])
        self.assertIsNone(plan["assignments"][0]["commitment"])
        self.assertEqual(self.call("unconfirmed")["holds"], [])

    def test_cardinality_beats_taking_each_bands_favourite_in_turn(self):
        # The flexible ensemble's top-scoring window is WIN-EAST, which is the
        # constrained ensemble's only option. Greedy first-pick would leave the
        # second band unplaced; the shared assignment must place both instead.
        plan = self.call("plan-batch", {"plan": "BATCH-GREEDY", "bands": [
            {**self.need(district="East"), "group_name": "Flexible ensemble"},
            {**self.need(starts=1216), "group_name": "Constrained ensemble"},
        ]}, "viewer")
        openings = {entry["group_name"]: entry["opening"] for entry in plan["assignments"]}
        self.assertEqual(len(plan["assignments"]), 2)
        self.assertEqual(openings["Constrained ensemble"], "WIN-EAST")
        self.assertEqual(openings["Flexible ensemble"], "WIN-SOUTH")

    def test_bands_without_a_window_are_listed_as_unassigned(self):
        plan = self.call("plan-batch", {"plan": "BATCH-BIG", "bands": [
            {**self.need(), "group_name": "Park trio"},
            {**self.need(group_size=15), "group_name": "Full orchestra"},
        ]}, "viewer")
        self.assertEqual(len(plan["assignments"]), 1)
        self.assertEqual(plan["unassigned"], [
            {"position": 1, "group_name": "Full orchestra", "result": plan["unassigned"][0]["result"]},
        ])

    def test_submitting_the_plan_settles_every_reservation_together(self):
        plan = self.plan()
        outcome = self.call("submit-batch", {"plan": "BATCH-A", "version": 1})
        self.assertEqual(outcome["status"], "settled")
        self.assertEqual(outcome["state"], "settled")
        commitments = [entry["commitment"] for entry in outcome["assignments"]]
        self.assertEqual(commitments, ["BATCH-A-01", "BATCH-A-02"])
        holds = self.call("unconfirmed")["holds"]
        self.assertEqual({entry["reference"] for entry in holds}, set(commitments))
        book = self.call("day-book", {"day": "2026-12-18"})["commitments"]
        self.assertEqual({entry["reference"] for entry in book}, set(commitments))

    def test_retry_with_the_same_idempotency_key_does_not_reopen_orders(self):
        self.plan()
        body = {"plan": "BATCH-A", "version": 1}
        first = self.call("submit-batch", body, key="batch-key")
        replay = self.call("submit-batch", body, key="batch-key")
        self.assertEqual(replay, first)
        # A different request key still cannot create a second set of orders.
        again = self.call("submit-batch", body, key="other-key")
        self.assertEqual(again["status"], "settled")
        self.assertEqual(again["assignments"], first["assignments"])
        stored = self.call("batch-plan", {"plan": "BATCH-A"}, "viewer")
        self.assertEqual(len(stored["assignments"]), 2)

    def test_counter_claim_forces_a_replan_that_must_be_reconfirmed(self):
        plan = self.plan()
        self.hold("HOLD-COUNTER", "WIN-SOUTH")
        outcome = self.call("submit-batch", {"plan": "BATCH-A", "version": 1})
        self.assertEqual(outcome["status"], "replan_required")
        self.assertEqual(outcome["version"], 2)
        self.assertEqual([entry["opening"] for entry in outcome["assignments"]], ["WIN-EAST"])
        self.assertEqual([entry["group_name"] for entry in outcome["unassigned"]], ["River band"])
        with self.assertRaisesRegex(BusinessError, "newer plan version"):
            self.call("submit-batch", {"plan": "BATCH-A", "version": 1})
        settled = self.call("submit-batch", {"plan": "BATCH-A", "version": 2})
        self.assertEqual(settled["status"], "settled")
        self.assertEqual([entry["commitment"] for entry in settled["assignments"]], ["BATCH-A-01"])
        stored = self.call("batch-plan", {"plan": "BATCH-A"}, "viewer")
        self.assertEqual(stored["version"], 2)
        self.assertEqual(len(stored["assignments"]), 1)

    def test_only_one_winner_when_batch_and_counter_race_for_one_window(self):
        plan = self.plan(names=("Park trio",))
        ranked = self.search()

        def counter():
            try:
                self.call("hold", {"reference": "HOLD-COUNTER", "opening": "WIN-SOUTH",
                                   "result": ranked["result"], "group_name": "Walk-in"})
            except BusinessError:
                return "lost"
            return "held"

        def batch():
            return self.call("submit-batch", {"plan": "BATCH-A", "version": 1})["status"]

        with ThreadPoolExecutor(max_workers=2) as executor:
            counter_outcome, batch_outcome = list(executor.map(lambda task: task(), (counter, batch)))
        self.assertIn(counter_outcome, {"held", "lost"})
        self.assertIn(batch_outcome, {"settled", "replan_required"})
        self.assertEqual(counter_outcome == "held", batch_outcome == "replan_required")
        claims = self.call("day-book", {"day": "2026-12-18"})["commitments"]
        south = [entry for entry in claims if entry["state"] == "held"]
        self.assertEqual(len(south), 1)

    def test_opening_interruption_between_plan_and_submission_triggers_replan(self):
        self.plan()
        self.call("interrupt-opening", {"opening": "WIN-SOUTH", "revision": 1,
                                        "blocked": True, "detail": "Power trip"})
        outcome = self.call("submit-batch", {"plan": "BATCH-A", "version": 1})
        self.assertEqual(outcome["status"], "replan_required")
        self.assertEqual(outcome["version"], 2)
        self.assertEqual([entry["opening"] for entry in outcome["assignments"]], ["WIN-EAST"])

    def test_batch_with_no_placeable_band_settles_without_orders(self):
        plan = self.call("plan-batch", {"plan": "BATCH-NONE", "bands": [
            {**self.need(group_size=40), "group_name": "Oversized ensemble"},
        ]}, "viewer")
        self.assertEqual(plan["assignments"], [])
        self.assertEqual(len(plan["unassigned"]), 1)
        outcome = self.call("submit-batch", {"plan": "BATCH-NONE", "version": 1})
        self.assertEqual(outcome["status"], "settled")
        self.assertEqual(self.call("unconfirmed")["holds"], [])

    def test_viewer_cannot_submit_a_batch(self):
        self.plan()
        with self.assertRaisesRegex(BusinessError, "Role cannot"):
            self.call("submit-batch", {"plan": "BATCH-A", "version": 1}, "viewer")
        self.assertEqual(self.call("unconfirmed")["holds"], [])

    def test_batch_reference_and_band_payload_are_validated(self):
        with self.assertRaises(BusinessError):
            self.call("plan-batch", {"plan": "lowercase", "bands": self.bands()}, "viewer")
        with self.assertRaises(BusinessError):
            self.call("plan-batch", {"plan": "BATCH-EMPTY", "bands": []}, "viewer")
        with self.assertRaises(BusinessError):
            self.call("plan-batch", {"plan": "BATCH-BAD",
                                     "bands": [{"day": "2026-12-18", "group_name": "Broken"}]}, "viewer")
        with self.assertRaisesRegex(BusinessError, "missing group_name"):
            self.call("plan-batch", {"plan": "BATCH-NO-NAME",
                                     "bands": [{"day": "2026-12-18", "starts": 1140, "ends": 1280,
                                                "group_size": 6, "minimum_duration": 45, "district": "South"}]},
                      "viewer")

    def test_unknown_batch_and_duplicate_reference_are_rejected(self):
        with self.assertRaisesRegex(BusinessError, "not found"):
            self.call("batch-plan", {"plan": "BATCH-MISSING"}, "viewer")
        self.plan()
        with self.assertRaises(BusinessError):
            self.plan()
