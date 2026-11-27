"""Offline tests for pagelog check. No network beyond localhost."""
import hashlib
import http.server
import json
import threading
import unittest

from pagelog import check

V1 = """# Pagelog test page
This is a test page. The plans and prices are made up.
- Starter plan: $20 per month
- Team plan: $45 per month
Prices valid from: 2026-12-01
Footer: served for a Pagelog test.
"""


class VerdictRule(unittest.TestCase):
    def test_score_maps_to_verdict(self):
        self.assertEqual(check.decide(0, False)[0], "IGNORED")
        self.assertEqual(check.decide(1, False)[0], "REVIEW")
        self.assertEqual(check.decide(2, False)[0], "ALERT")

    def test_price_number_change_is_alert_whatever_the_score(self):
        self.assertEqual(check.decide(0, True)[0], "ALERT")
        self.assertEqual(check.decide(None, True)[0], "ALERT")

    def test_no_score_and_no_rule_is_unknown(self):
        self.assertEqual(check.decide(None, False)[0], "UNKNOWN")

    def test_price_change_forces(self):
        r, a = check.line_diff(V1, V1.replace("$20", "$30"))
        self.assertEqual((r, a), (["- Starter plan: $20 per month"], ["- Starter plan: $30 per month"]))
        self.assertTrue(check.price_or_date_number_changed(r, a))

    def test_date_change_forces(self):
        r, a = check.line_diff(V1, V1.replace("2026-12-01", "2027-01-01"))
        self.assertTrue(check.price_or_date_number_changed(r, a))

    def test_footer_edit_does_not_force(self):
        r, a = check.line_diff(V1, V1.replace("served for a Pagelog test.", "a new footer line."))
        self.assertEqual(len(r), 1)
        self.assertFalse(check.price_or_date_number_changed(r, a))

    def test_reworded_price_line_same_number_does_not_force(self):
        r, a = check.line_diff(V1, V1.replace("$20 per month", "$20 a month"))
        self.assertFalse(check.price_or_date_number_changed(r, a))

    def test_whitespace_only_is_no_diff(self):
        self.assertEqual(check.line_diff(V1, "\n\n" + V1.replace("\n", "  \n")), ([], []))


class Cost(unittest.TestCase):
    def test_events_priced(self):
        self.assertAlmostEqual(check.apify_cost({"chargedEventCounts": {"actor-start": 1, "fetch": 1}}),
                               0.00155)

    def test_unknown_event_is_none(self):
        self.assertIsNone(check.apify_cost({"chargedEventCounts": {"surprise": 1}}))

    def test_budget_stops_before_cap(self):
        b = check.Budget(0.018)
        with self.assertRaises(check.Stop):
            b.reserve(check.APIFY_CAP_USD, "Apify run")


class FakeIO:
    def __init__(self, run, items):
        self.run, self._items, self.calls, self.sent = run, items, [], []

    def fetch(self, url):
        self.calls.append("fetch")
        return self.run

    def items(self, run):
        self.calls.append("items")
        return self._items

    def save(self, *a):
        self.calls.append("save")
        raise AssertionError("no Box copy on a failed fetch")

    def score(self, *a):
        self.calls.append("score")
        raise AssertionError("no score call on a failed fetch")

    def send(self, text):
        self.calls.append("send")
        self.sent.append(text)
        return 99


class FailureCase(unittest.TestCase):
    """The empty 3xx body: Apify reports status 302 and no text."""

    def run_case(self, run, items, prev=None):
        io, logs = FakeIO(run, items), []
        verdict, new_prev = check.check_once("demo-moved", "https://x/demo/moved", prev,
                                            check.Budget(0.0), io, lambda s, **f: logs.append((s, f)))
        return verdict, new_prev, io, logs

    def test_empty_302_gives_unknown_no_score_no_copy(self):
        run = {"id": "R", "status": "SUCCEEDED", "defaultDatasetId": "D",
               "chargedEventCounts": {"actor-start": 1, "fetch": 1}}
        item = {"fetch": {"httpStatusCode": 302}, "markdown": ""}
        prev = {"box_path": "p", "box_file_id": "1", "body_sha256": "x", "body": V1}
        verdict, new_prev, io, logs = self.run_case(run, [item], prev)
        self.assertEqual(verdict, "UNKNOWN")
        self.assertEqual(io.calls, ["fetch", "items", "send"])
        self.assertIs(new_prev, prev)  # the previous copy stays the baseline
        text = io.sent[0]
        self.assertIn("UNKNOWN", text)
        self.assertIn("not a change", text)
        for word in ("wiped", "removed", "ALERT", "Change:"):
            self.assertNotIn(word, text)

    def test_non_final_run_is_unknown_without_dataset_read(self):
        run = {"id": "R", "status": "READY", "defaultDatasetId": "D", "chargedEventCounts": {}}
        verdict, _, io, _ = self.run_case(run, [])
        self.assertEqual((verdict, io.calls), ("UNKNOWN", ["fetch", "send"]))


GOOD_MD = "x" * 500


def item(status=200, md=GOOD_MD):
    fetch = {"loadedUrl": "https://example/"}
    if status is not None:
        fetch["httpStatusCode"] = status
    return {"url": "u", "fetch": fetch, "metadata": {}, "markdown": md}


RUN_OK = {"id": "R", "status": "SUCCEEDED", "defaultDatasetId": "D"}


class Validate(unittest.TestCase):
    def stops(self, items, msg_part, run=RUN_OK):
        with self.assertRaises(check.Stop) as cm:
            check.validate(run, items)
        self.assertIn(msg_part, str(cm.exception))

    def test_good_page_passes(self):
        _, md, status = check.validate(RUN_OK, [item()])
        self.assertEqual((md, status), (GOOD_MD, 200))

    def test_empty_body_rejected(self):
        self.stops([item(md="")], "chars")

    def test_whitespace_body_rejected(self):
        self.stops([item(md=" \n" * 300)], "chars")

    def test_page_3xx_rejected(self):
        self.stops([item(status=302)], "fetch status 302")

    def test_missing_status_rejected(self):
        self.stops([item(status=None)], "fetch status missing")

    def test_empty_dataset_rejected(self):
        self.stops([], "empty dataset")

    def test_failed_run_rejected(self):
        self.stops([item()], "status FAILED", run=dict(RUN_OK, status="FAILED"))


class Handler(http.server.BaseHTTPRequestHandler):
    routes = {}

    def _serve(self):
        code, headers, body = self.routes[self.path]
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    do_GET = _serve

    def log_message(self, *a):
        pass


class Gateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def stops(self, fn, path, msg_part):
        with self.assertRaises(check.Stop) as cm:
            fn("GET", self.base + path)
        self.assertIn(msg_part, str(cm.exception))

    def test_302_without_location_rejected(self):
        Handler.routes = {"/x": (302, {}, b"")}
        self.stops(check.call, "/x", "302")

    def test_302_with_location_not_followed(self):
        Handler.routes = {"/x": (302, {"Location": "/y"}, b""), "/y": (200, {}, b"{}")}
        self.stops(check.call, "/x", "302")

    def test_200_empty_body_rejected(self):
        Handler.routes = {"/x": (200, {}, b"")}
        self.stops(check.call, "/x", "empty body")

    def test_non_json_rejected(self):
        Handler.routes = {"/x": (200, {}, b"<html>")}
        self.stops(check.get_json, "/x", "not JSON")


class Hashes(unittest.TestCase):
    def test_each_hash_names_its_bytes(self):
        md = "page text"
        body = hashlib.sha256(md.encode()).hexdigest()
        data = (check.header("t", "R", "D", 200, "u", body) + md).encode()
        h = check.hash_block("S", body, data, hashlib.sha1(data).hexdigest())
        self.assertEqual({k: v["of"] for k, v in h.items()},
                         {"body_sha256": "body", "file_sha256": "file", "box_sha1": "file"})
        self.assertEqual(h["body_sha256"]["value"], body)
        self.assertEqual(h["file_sha256"]["value"], hashlib.sha256(data).hexdigest())
        self.assertNotEqual(h["body_sha256"]["value"], h["file_sha256"]["value"])


if __name__ == "__main__":
    unittest.main()
