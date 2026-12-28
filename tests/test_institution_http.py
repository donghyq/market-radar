import io
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from collectors.institution_http import DAY, AccessPaused, InstitutionHttp


FIRST = "https://first.example/news"
SECOND = "https://second.example/notice"


def response_error(url, code, **headers):
    response_headers = Message()
    for name, value in headers.items():
        response_headers[name.replace("_", "-")] = value
    return HTTPError(url, code, "Test response", response_headers, io.BytesIO())


class InstitutionHttpTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        self.now = 100
        self.sent = []
        self.responses = {}
        self.limits = {
            "default": {"interval_seconds": 3, "requests_per_day": 4},
            "hosts": {},
            "disabled_hosts": ["blocked.example"],
            "allowed_paths": {},
        }

    def wait(self, delay):
        self.now += delay

    def send(self, request, *, timeout):
        self.sent.append((request.full_url, self.now))
        if request.full_url in self.responses:
            raise self.responses.pop(request.full_url)
        return io.BytesIO(b"ok")

    def client(self):
        return InstitutionHttp(self.state, self.limits, clock=lambda: self.now, sleep=self.wait, send=self.send)

    def test_parallel_clients_share_site_interval_and_budget_across_runs(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(lambda _: self.client().fetch(FIRST), range(4))), [b"ok"] * 4)
        self.assertEqual(self.sent, [(FIRST, time) for time in (100, 103, 106, 109)])
        with self.assertRaises(AccessPaused):
            self.client().fetch(FIRST)
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(self.client().fetch(SECOND), b"ok")
        self.now = DAY
        self.assertEqual(self.client().fetch(FIRST), b"ok")

    def test_forbidden_stops_entire_host_before_the_next_request(self):
        self.responses[FIRST] = response_error(FIRST, 403)
        with self.assertRaises(HTTPError):
            self.client().fetch(FIRST)
        with self.assertRaises(AccessPaused):
            self.client().fetch(FIRST + "/another")
        self.assertEqual(self.client().fetch(SECOND), b"ok")
        self.assertEqual(self.sent, [(FIRST, 100), (SECOND, 100)])

    def test_site_cooldown_is_used_only_when_retry_after_is_absent(self):
        self.limits["hosts"]["first.example"] = dict(self.limits["default"], retry_429_seconds=21600)
        for header, seconds in (({}, 21600), ({"Retry_After": "28000"}, 28000)):
            self.responses[FIRST] = response_error(FIRST, 429, **header)
            with self.assertRaises(HTTPError):
                self.client().fetch(FIRST)
            self.now += seconds - 1
            with self.assertRaises(AccessPaused):
                self.client().fetch(FIRST)
            self.now += 1
            self.assertEqual(self.client().fetch(FIRST), b"ok")

    def test_rate_limit_obeys_retry_after_and_keeps_other_sites_available(self):
        self.responses[FIRST] = response_error(FIRST, 429, Retry_After="300")
        with self.assertRaises(HTTPError):
            self.client().fetch(FIRST)
        self.now = 399
        with self.assertRaises(AccessPaused):
            self.client().fetch(FIRST)
        self.assertEqual(self.client().fetch(SECOND), b"ok")
        self.now = 400
        self.assertEqual(self.client().fetch(FIRST), b"ok")
        self.assertEqual(self.sent, [(FIRST, 100), (SECOND, 399), (FIRST, 400)])

    def test_rate_limit_without_retry_after_waits_a_day(self):
        self.responses[FIRST] = response_error(FIRST, 429)
        with self.assertRaises(HTTPError):
            self.client().fetch(FIRST)
        self.now += 3600
        with self.assertRaises(AccessPaused):
            self.client().fetch(FIRST)
        self.assertEqual(self.sent, [(FIRST, 100)])

    def test_server_failure_is_not_retried(self):
        self.responses[FIRST] = response_error(FIRST, 503)
        with self.assertRaises(HTTPError):
            self.client().fetch(FIRST)
        with self.assertRaises(AccessPaused):
            self.client().fetch(FIRST)
        self.assertEqual(self.sent, [(FIRST, 100)])

    def test_redirect_cannot_bypass_a_site_block(self):
        self.responses[FIRST] = response_error(FIRST, 302, Location="https://blocked.example/path")
        with self.assertRaises(AccessPaused):
            self.client().fetch(FIRST)
        self.assertEqual(self.sent, [(FIRST, 100)])

    def test_public_job_lookup_stops_at_a_login_redirect(self):
        self.responses[FIRST] = response_error(FIRST, 302, Location=SECOND)
        with self.assertRaises(HTTPError) as raised:
            self.client().fetch(FIRST, data=b"keyword=logistics", follow_redirects=False)
        self.assertEqual(raised.exception.code, 302)
        self.assertEqual(self.sent, [(FIRST, 100)])

    def test_redirect_respects_destination_budget(self):
        self.limits["hosts"]["second.example"] = {"interval_seconds": 3, "requests_per_day": 1}
        self.responses[FIRST] = response_error(FIRST, 302, Location=SECOND)
        self.assertEqual(self.client().fetch(FIRST), b"ok")
        with self.assertRaises(AccessPaused):
            self.client().fetch(SECOND)
        self.assertEqual(self.sent, [(FIRST, 100), (SECOND, 100)])
