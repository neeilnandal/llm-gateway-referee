# llm-gateway-referee

A small LLM gateway with an output referee. Teams send prompts to one entry point; the gateway checks who is calling, limits how much each team can use, forwards the prompt to a model, checks the answer against fixed rules, and logs every request without storing its text.

It is a working, tested miniature of the job a platform team's AI gateway does, with containers, Kubernetes and CI, applied to a problem I already know from my MSc thesis. All data is synthetic, and the default backend is a scripted echo model, so it runs anywhere without a GPU or an API key.

## Why an output referee

In my MSc thesis (Leiden University, 2026), four open models made illegal chess moves 11–16% of the time. This fell to 2–4% (as reported) after prompt changes, including chain-of-thought. A rule-checking referee kept illegal moves off the board. The lesson carries over: a fluent answer is not necessarily an allowed one, and the cheapest reliable check is a set of plain rules that sit between the model and whoever uses its output.

## What happens to one request

| Step | What the gateway checks | If it fails |
|---|---|---|
| 1. Authenticate | `X-API-Key` belongs to a known team (keys held as SHA-256 digests, compared in constant time) | `401` |
| 2. Rate limit | The team still has a token in its bucket (separate bucket per team) | `429` |
| 3. Forward | The backend answers (echo by default; Ollama optional) | `502` |
| 4. Referee | The answer passes the output rules below | `422` (blocked) or masked (redacted) |
| 5. Log | One JSON line: team, status, decision, reason codes, sizes, latency. **No prompt or answer text.** | |

`GET /healthz` serves the Kubernetes probes; `GET /metrics` exposes request counts in Prometheus format.

## The output rules

| Code | Rule | Action |
|---|---|---|
| R1_IBAN | A valid IBAN (ISO 13616 mod-97 check digits) | Redact |
| R2_EMAIL | An e-mail address | Redact |
| R3_SECRET | Something shaped like an API key or access token | Redact |
| R4_FORMAT | The caller asked for JSON with certain keys; the answer is not that | Block |
| R5_BLOCKLIST | A term the calling team has blocked | Block |
| R6_LENGTH | Longer than the caller allows | Block |

The rules live in `gateway/referee.py` and can be read in one sitting. The referee is not a second model grading the first; every verdict has reason codes, so a team can see which rule fired and why. It supports a team's decision about what to do with an answer and leaves that decision with the team.

These rules map to three risks in the OWASP Top 10 for LLM Applications 2026: sensitive information disclosure (R1–R3), unbounded consumption (the rate limiter) and improper output handling (R4–R6).

## Run it

```bash
python -m unittest discover -s tests -t . -v        # 20 tests, standard library only

GATEWAY_KEYS="payments:my-key" python -m gateway.app # serves on :8080
bash scripts/smoke_test.sh http://localhost:8080 my-key
```

With Docker:

```bash
docker build -t llm-gateway-referee:dev .
docker run -p 8080:8080 -e GATEWAY_KEYS="payments:my-key" llm-gateway-referee:dev
```

## Kubernetes

`k8s/gateway.yaml` defines a namespace, a two-replica Deployment and a Service. The pod runs as a non-root user with a read-only root filesystem, no privilege escalation, all Linux capabilities dropped, resource limits, and readiness and liveness probes on `/healthz`. API keys come from a Secret, never from the image or Git.

On every push, GitHub Actions runs the unit tests, builds the image, starts a local Kubernetes cluster with kind, deploys the gateway and runs the smoke test through the Service.

## Limitations

- A demo, not a production gateway: no TLS (in a cluster this ends at the ingress), keys in an environment variable rather than a vault, rate-limit state in memory per replica.
- Regex rules miss what they are not written for, and an IBAN written in an unusual format may slip through. Rules reduce risk; they do not remove it.
- The echo backend proves the plumbing, not model quality.

## What I would do next

Move rate-limit state to a shared store so limits hold across replicas; load rules per team from a ConfigMap so teams own their policy; count verdicts per rule over time, so a team can see which rule fires most and fix the cause in its prompt.

## How it was built

I built it, ran it, tested it and made changes, e.g. the CI update and the file-permission fix. I did this with the assistance of an AI coding platform.

## Licence

MIT
