"""Model backends the gateway can forward to.

`EchoBackend` needs no model and makes the demo and the tests run anywhere.
`OllamaBackend` forwards to a local Ollama server (for example llama3.2).
"""
from __future__ import annotations

import json
import urllib.request


class EchoBackend:
    """Returns a scripted answer. Used for demos, tests and CI."""

    name = "echo"

    def complete(self, prompt: str) -> str:
        if prompt.startswith("ECHO:"):
            return prompt[len("ECHO:"):].strip()
        return f"You asked: {prompt}"


class OllamaBackend:
    name = "ollama"

    def __init__(self, base_url: str, model: str, timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def complete(self, prompt: str) -> str:
        body = json.dumps(
            {"model": self.model, "prompt": prompt, "stream": False}
        ).encode()
        req = urllib.request.Request(
            f"{self.base_url}/api/generate",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read())["response"]
