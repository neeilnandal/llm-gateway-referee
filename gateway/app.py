"""The gateway: one HTTP entry point between calling teams and a language model.

Request path for POST /v1/complete:
    1. authenticate   the API key must belong to a known team       -> 401
    2. rate limit     the team must have a token left in its bucket -> 429
    3. forward        send the prompt to the configured backend     -> 502 on error
    4. referee        apply the output rules to the answer          -> 200 or 422
    5. log            one JSON line per request, without prompt or answer text

Also: GET /healthz (liveness and readiness probe) and GET /metrics
(Prometheus text format).

Standard library only, so the container image stays small and auditable.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sys
import threading
import time
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .backends import EchoBackend, OllamaBackend
from .ratelimit import TokenBucket
from .referee import BLOCK, Policy, review

MAX_BODY_BYTES = 64 * 1024

log = logging.getLogger("gateway")


def _digest(key: str) -> bytes:
    return hashlib.sha256(key.encode()).digest()


def parse_keys(spec: str) -> dict[bytes, str]:
    """Parse "team-a:key1,team-b:key2" into {sha256(key): team}.

    Only digests are kept in memory, and keys are compared in constant time.
    """
    keys: dict[bytes, str] = {}
    for pair in filter(None, (p.strip() for p in spec.split(","))):
        team, _, key = pair.partition(":")
        if not team or not key:
            raise ValueError("GATEWAY_KEYS entries must look like team:key")
        keys[_digest(key)] = team
    return keys


class Gateway:
    def __init__(self, keys: dict[bytes, str], limiter: TokenBucket, backend) -> None:
        self.keys = keys
        self.limiter = limiter
        self.backend = backend
        self.metrics: Counter = Counter()
        self._lock = threading.Lock()

    def team_for(self, presented: str | None) -> str | None:
        if not presented:
            return None
        d = _digest(presented)
        team = None
        for stored, name in self.keys.items():
            if hmac.compare_digest(stored, d):
                team = name
        return team

    def count(self, label: str) -> None:
        with self._lock:
            self.metrics[label] += 1

    def handle_complete(self, api_key: str | None, body: bytes) -> tuple[int, dict, dict]:
        """Return (status, response body, log fields). Pure logic, easy to test."""
        team = self.team_for(api_key)
        if team is None:
            return 401, {"error": "unknown or missing API key"}, {"team": None}
        if not self.limiter.allow(team):
            return 429, {"error": "rate limit exceeded, retry later"}, {"team": team}
        try:
            req = json.loads(body or b"{}")
            prompt = req["prompt"]
            if not isinstance(prompt, str) or not prompt:
                raise ValueError
            policy = Policy(
                require_json_keys=req.get("require_json_keys"),
                blocklist=req.get("blocklist", []),
                max_chars=int(req.get("max_chars", 4000)),
            )
        except (ValueError, KeyError, TypeError):
            return 400, {"error": "body must be JSON with a non-empty 'prompt'"}, {"team": team}
        try:
            answer = self.backend.complete(prompt)
        except Exception as exc:  # backend down or timed out
            return 502, {"error": "model backend unavailable"}, {
                "team": team,
                "backend_error": type(exc).__name__,
            }
        verdict = review(answer, policy)
        fields = {
            "team": team,
            "decision": verdict.decision,
            "reasons": verdict.reasons,
            "prompt_chars": len(prompt),
            "answer_chars": len(answer),
        }
        if verdict.decision == BLOCK:
            return 422, {"referee": verdict.to_dict()}, fields
        return 200, {"answer": verdict.text, "referee": verdict.to_dict()}, fields

    def metrics_text(self) -> str:
        with self._lock:
            items = sorted(self.metrics.items())
        lines = ["# TYPE gateway_requests_total counter"]
        for label, value in items:
            lines.append(f'gateway_requests_total{{outcome="{label}"}} {value}')
        return "\n".join(lines) + "\n"


def make_handler(gw: Gateway):
    class Handler(BaseHTTPRequestHandler):
        server_version = "llm-gateway-referee"

        def _send(self, status: int, payload, content_type="application/json"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/healthz":
                self._send(200, {"status": "ok", "backend": gw.backend.name})
            elif self.path == "/metrics":
                self._send(200, gw.metrics_text().encode(), "text/plain; version=0.0.4")
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/v1/complete":
                self._send(404, {"error": "not found"})
                return
            started = time.perf_counter()
            request_id = str(uuid.uuid4())
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                status, body, fields = 413, {"error": "request too large"}, {"team": None}
            else:
                status, body, fields = gw.handle_complete(
                    self.headers.get("X-API-Key"), self.rfile.read(length)
                )
            body["request_id"] = request_id
            self._send(status, body)
            outcome = fields.get("decision") or str(status)
            gw.count(outcome)
            log.info(json.dumps({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "request_id": request_id,
                "status": status,
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                **fields,
            }))

        def log_message(self, *args):  # silence the default access log
            pass

    return Handler


def build_from_env() -> Gateway:
    keys = parse_keys(os.environ.get("GATEWAY_KEYS", ""))
    if not keys:
        raise SystemExit("GATEWAY_KEYS is empty: refusing to start without API keys")
    limiter = TokenBucket(
        capacity=int(os.environ.get("RATE_CAPACITY", "5")),
        refill_per_sec=float(os.environ.get("RATE_REFILL_PER_SEC", "1")),
    )
    if os.environ.get("BACKEND", "echo") == "ollama":
        backend = OllamaBackend(
            os.environ.get("OLLAMA_URL", "http://localhost:11434"),
            os.environ.get("OLLAMA_MODEL", "llama3.2"),
        )
    else:
        backend = EchoBackend()
    return Gateway(keys, limiter, backend)


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(message)s")
    gw = build_from_env()
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(gw))
    log.info(json.dumps({"event": "started", "port": port, "backend": gw.backend.name}))
    server.serve_forever()


if __name__ == "__main__":
    main()
