import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from gateway.app import Gateway, make_handler, parse_keys
from gateway.backends import EchoBackend
from gateway.ratelimit import TokenBucket


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class RateLimit(unittest.TestCase):
    def test_burst_then_refill(self):
        clock = FakeClock()
        bucket = TokenBucket(capacity=2, refill_per_sec=1, clock=clock)
        self.assertTrue(bucket.allow("a"))
        self.assertTrue(bucket.allow("a"))
        self.assertFalse(bucket.allow("a"))
        self.assertTrue(bucket.allow("b"), "teams have separate buckets")
        clock.t = 1.0
        self.assertTrue(bucket.allow("a"))


class Keys(unittest.TestCase):
    def test_malformed_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_keys("team-a")


def make_gateway(capacity=5):
    return Gateway(
        parse_keys("payments:key-pay,lending:key-lend"),
        TokenBucket(capacity=capacity, refill_per_sec=0.001),
        EchoBackend(),
    )


class HandleComplete(unittest.TestCase):
    def call(self, gw, key, body):
        return gw.handle_complete(key, json.dumps(body).encode())

    def test_unknown_key_is_401(self):
        status, _, _ = self.call(make_gateway(), "wrong", {"prompt": "hi"})
        self.assertEqual(status, 401)

    def test_bad_body_is_400(self):
        status, _, _ = self.call(make_gateway(), "key-pay", {"text": "hi"})
        self.assertEqual(status, 400)

    def test_allowed_answer_is_200(self):
        status, body, fields = self.call(make_gateway(), "key-pay", {"prompt": "ECHO: hello"})
        self.assertEqual(status, 200)
        self.assertEqual(body["answer"], "hello")
        self.assertEqual(fields["team"], "payments")

    def test_redacted_answer_is_200_without_the_iban(self):
        status, body, _ = self.call(
            make_gateway(), "key-pay", {"prompt": "ECHO: IBAN NL91ABNA0417164300"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["referee"]["decision"], "REDACT")
        self.assertNotIn("NL91", body["answer"])

    def test_blocked_answer_is_422_with_no_text(self):
        status, body, _ = self.call(
            make_gateway(), "key-lend",
            {"prompt": "ECHO: not json", "require_json_keys": ["summary"]},
        )
        self.assertEqual(status, 422)
        self.assertNotIn("answer", body)

    def test_rate_limit_is_429_per_team(self):
        gw = make_gateway(capacity=1)
        self.assertEqual(self.call(gw, "key-pay", {"prompt": "a"})[0], 200)
        self.assertEqual(self.call(gw, "key-pay", {"prompt": "a"})[0], 429)
        self.assertEqual(self.call(gw, "key-lend", {"prompt": "a"})[0], 200)

    def test_log_fields_never_contain_prompt_or_answer_text(self):
        _, _, fields = self.call(make_gateway(), "key-pay", {"prompt": "ECHO: secret plan"})
        self.assertNotIn("secret plan", json.dumps(fields))


class OverHttp(unittest.TestCase):
    """End to end over a real socket, as the Kubernetes probes and clients see it."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(make_gateway()))
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def test_healthz(self):
        with urllib.request.urlopen(self.url("/healthz")) as r:
            self.assertEqual(json.loads(r.read())["status"], "ok")

    def test_complete_and_metrics(self):
        req = urllib.request.Request(
            self.url("/v1/complete"),
            data=json.dumps({"prompt": "ECHO: hi"}).encode(),
            headers={"X-API-Key": "key-pay", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req) as r:
            body = json.loads(r.read())
        self.assertEqual(body["answer"], "hi")
        self.assertIn("request_id", body)
        with urllib.request.urlopen(self.url("/metrics")) as r:
            self.assertIn('outcome="ALLOW"', r.read().decode())

    def test_missing_key_over_http_is_401(self):
        req = urllib.request.Request(
            self.url("/v1/complete"), data=b'{"prompt": "hi"}', method="POST"
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req)
        self.assertEqual(ctx.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
