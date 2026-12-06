"""Output referee: fixed, readable rules applied to every model answer.

The referee does not ask a second model whether an answer is safe. It applies
plain rules that a reviewer can read in one sitting, and it returns a verdict
with reason codes so every decision can be traced.

Verdicts:
    ALLOW   the answer passes every rule and is returned unchanged
    REDACT  sensitive values were found and masked; the rest is returned
    BLOCK   the answer breaks a rule that masking cannot fix

Rule codes (one per rule, so logs and dashboards can count them):
    R1_IBAN        a valid IBAN (ISO 13616, mod-97 check) appears in the answer
    R2_EMAIL       an e-mail address appears in the answer
    R3_SECRET      something shaped like an API key or token appears
    R4_FORMAT      the caller asked for JSON with given keys; the answer is not that
    R5_BLOCKLIST   the answer contains a term the calling team has blocked
    R6_LENGTH      the answer is longer than the caller allows
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

ALLOW, REDACT, BLOCK = "ALLOW", "REDACT", "BLOCK"

# Country code, two check digits, then 11 to 30 letters or digits, optionally
# written in groups of four separated by single spaces.
_IBAN_CANDIDATE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SECRET = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b"
)


def iban_is_valid(candidate: str) -> bool:
    """Return True if the string passes the ISO 13616 mod-97 check.

    Move the first four characters to the end, turn letters into numbers
    (A=10 ... Z=35) and check that the result modulo 97 equals 1.
    """
    s = candidate.replace(" ", "").upper()
    if not (15 <= len(s) <= 34) or not s[:2].isalpha() or not s[2:4].isdigit():
        return False
    rearranged = s[4:] + s[:4]
    digits = "".join(str(int(ch, 36)) for ch in rearranged)
    return int(digits) % 97 == 1


@dataclass
class Policy:
    """What a calling team asks the referee to enforce for one request."""

    require_json_keys: list[str] | None = None
    blocklist: list[str] = field(default_factory=list)
    max_chars: int = 4000


@dataclass
class Verdict:
    decision: str
    reasons: list[str]
    text: str

    def to_dict(self) -> dict:
        return {"decision": self.decision, "reasons": self.reasons}


def review(answer: str, policy: Policy | None = None) -> Verdict:
    """Apply every rule to one model answer and return the verdict."""
    policy = policy or Policy()
    reasons: list[str] = []
    blocked = False
    text = answer

    # Rules that block: masking cannot repair these.
    if len(answer) > policy.max_chars:
        reasons.append("R6_LENGTH")
        blocked = True

    lowered = answer.lower()
    if any(term.lower() in lowered for term in policy.blocklist):
        reasons.append("R5_BLOCKLIST")
        blocked = True

    if policy.require_json_keys is not None:
        try:
            parsed = json.loads(answer)
            ok = isinstance(parsed, dict) and all(
                k in parsed for k in policy.require_json_keys
            )
        except ValueError:
            ok = False
        if not ok:
            reasons.append("R4_FORMAT")
            blocked = True

    # Rules that redact: mask the value, keep the rest of the answer.
    def mask_iban(match: re.Match) -> str:
        if iban_is_valid(match.group(0)):
            if "R1_IBAN" not in reasons:
                reasons.append("R1_IBAN")
            return "[IBAN REDACTED]"
        return match.group(0)

    text = _IBAN_CANDIDATE.sub(mask_iban, text)

    if _EMAIL.search(text):
        reasons.append("R2_EMAIL")
        text = _EMAIL.sub("[EMAIL REDACTED]", text)

    if _SECRET.search(text):
        reasons.append("R3_SECRET")
        text = _SECRET.sub("[SECRET REDACTED]", text)

    if blocked:
        return Verdict(BLOCK, reasons, "")
    if reasons:
        return Verdict(REDACT, reasons, text)
    return Verdict(ALLOW, [], text)
