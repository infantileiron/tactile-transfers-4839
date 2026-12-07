from app.domain.contracts import POLICY
from app.domain.engine import evaluate
from app.domain.workflow import apply
from tests.support import CatalogCase, PUBLISHER

FWD = {"id": "TG-FWD", "kind": "route", "title": "去程快线", "from": "西口", "to": "东口",
       "minutes": 5, "guides": ["tactile", "step-free"], "available": True}
BACK = {"id": "TG-BACK", "kind": "route", "title": "回程快线", "from": "东口", "to": "西口",
        "minutes": 5, "guides": ["tactile", "step-free"], "available": True}
SLOW = {"id": "TG-SLOW", "kind": "route", "title": "慢线", "from": "西口", "to": "东口",
        "minutes": 15, "guides": ["tactile", "step-free"], "available": True}
RECORDS = [FWD, BACK, SLOW]


def query(minute, start="西口", end="东口"):
    return {"from": start, "to": end, "required": ["tactile"], "minute": minute}


def ids(result):
    return [item["id"] for item in result["items"]]


def pending_ids(result):
    return [item["id"] for item in result["pending"]]


class FieldTimeStatusTests(CatalogCase):
    def test_clearance_dated_after_closure_reopens(self):
        closed = apply("close-route", {"route": "TG-FWD", "reason": "封路", "minute": 530},
                      RECORDS, POLICY, {})
        cleared = apply("record-clearance", {"route": "TG-FWD", "receipt": "lane-1", "minute": 545},
                        RECORDS + closed["changes"], POLICY, {"actor": "desk"})
        rows = [row for row in RECORDS if row["id"] != "TG-FWD"] + closed["changes"] + cleared["changes"]
        reopened = evaluate(query(550), rows, POLICY, {})
        self.assertIn("TG-FWD", ids(reopened))
        self.assertNotIn("TG-FWD", pending_ids(reopened))

    def test_late_arriving_old_clearance_does_not_unseal(self):
        closed = apply("close-route", {"route": "TG-FWD", "reason": "封路", "minute": 530},
                      RECORDS, POLICY, {})
        # The clearance describes minute 500 but is only synced after the closure.
        stale = {"id": "TG-SC-old", "kind": "clearance", "route": "TG-FWD",
                 "minute": 500, "available": True}
        rows = [row for row in RECORDS if row["id"] != "TG-FWD"] + closed["changes"] + [stale]
        result = evaluate(query(540), rows, POLICY, {})
        self.assertNotIn("TG-FWD", ids(result))
        self.assertNotIn("TG-FWD", pending_ids(result))

    def test_closed_before_known_clearance_is_pending(self):
        closed = apply("close-route", {"route": "TG-FWD", "reason": "封路", "minute": 530},
                      RECORDS, POLICY, {})
        clearance = {"id": "TG-SC-1", "kind": "clearance", "route": "TG-FWD",
                     "minute": 545, "available": True}
        rows = [row for row in RECORDS if row["id"] != "TG-FWD"] + closed["changes"] + [clearance]
        at_535 = evaluate(query(535), rows, POLICY, {})
        self.assertNotIn("TG-FWD", ids(at_535))
        self.assertIn("TG-FWD", pending_ids(at_535))
        # The leader can still take the slow line while waiting.
        self.assertIn("TG-SLOW", ids(at_535))

    def test_query_before_closure_keeps_route_open(self):
        closed = apply("close-route", {"route": "TG-FWD", "reason": "封路", "minute": 530},
                      RECORDS, POLICY, {})
        rows = [row for row in RECORDS if row["id"] != "TG-FWD"] + closed["changes"]
        self.assertIn("TG-FWD", ids(evaluate(query(524), rows, POLICY, {})))

    def test_close_and_clear_at_same_minute_stays_closed(self):
        closed = apply("close-route", {"route": "TG-FWD", "reason": "封路", "minute": 530},
                      RECORDS, POLICY, {})
        same = {"id": "TG-SC-same", "kind": "clearance", "route": "TG-FWD",
                "minute": 530, "available": True}
        rows = [row for row in RECORDS if row["id"] != "TG-FWD"] + closed["changes"] + [same]
        self.assertNotIn("TG-FWD", ids(evaluate(query(530), rows, POLICY, {})))

    def test_closure_before_any_event_marks_open_route_pending(self):
        # A known future closure keeps the segment's status unsettled even at a
        # query minute before the closure takes effect.
        closed = apply("close-route", {"route": "TG-FWD", "reason": "封路", "minute": 530},
                      RECORDS, POLICY, {})
        rows = [row for row in RECORDS if row["id"] != "TG-FWD"] + closed["changes"]
        early = evaluate(query(524), rows, POLICY, {})
        self.assertIn("TG-FWD", ids(early))
        self.assertIn("TG-FWD", pending_ids(early))

    def test_return_direction_is_unaffected(self):
        closed = apply("close-route", {"route": "TG-FWD", "reason": "封路", "minute": 530},
                      RECORDS, POLICY, {})
        rows = [row for row in RECORDS if row["id"] != "TG-FWD"] + closed["changes"]
        result = evaluate(query(535, "东口", "西口"), rows, POLICY, {})
        self.assertIn("TG-BACK", ids(result))


class LedgerStatusTests(CatalogCase):
    def test_late_old_clearance_in_draft_does_not_reopen_after_publish(self):
        generation = self.seed()
        self.edit("operate", {"command": "close-route", "expected_generation": generation,
                              "payload": {"route": "TG-COVER", "reason": "封路", "minute": 530}}, "close")
        # Simulate a delayed batch sync carrying an older clearance record.
        self.edit("ingest", {"events": [{"id": "TG-OLD-CLEAR", "sequence": 1,
                       "record": {"kind": "clearance", "route": "TG-COVER",
                                  "minute": 500, "available": True}}]}, "late-sync")
        current = self.catalog.info(PUBLISHER)["current"]
        published = self.edit("publish", {"expected_generation": current["generation"],
                                          "revision": current["revision"]}, "publish-late")
        query = {"from": "河门", "to": "展厅", "required": ["tactile"], "minute": 540}
        result = self.catalog.search(PUBLISHER, query)
        self.assertNotIn("TG-COVER", [item["id"] for item in result["items"]])
        self.assertEqual(published["generation"], result["generation"])
