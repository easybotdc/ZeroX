"""Per-request reasoning effort ("auto" mode): think harder only when the ask is actually hard.

Reasoning tokens are billed as output, so trivial asks ("lock this channel") run on low,
everyday admin work on medium, and big multi-step jobs (restructures, audits, code) on high.
Conservative on purpose: low only for clearly trivial asks, high only for clearly heavy ones.
"""

from __future__ import annotations

import re

_HEAVY = re.compile(
    r"\b(set ?up|restructure|reorgani[sz]e|redesign|overhaul|migrate|audit|blueprint|template|"
    r"whole server|entire server|every channel|all channels|all roles|everything|step by step|"
    r"analy[sz]e|investigate|debug|why (?:is|are|did|does|can'?t|won'?t)|slash command|script|code|"
    r"html|game|automation|workflow|plan|strategy|compare|optimi[sz]e|"
    r"(?:create|make|build|write|add)\s+(?:me\s+)?(?:a\s+|an\s+)?(?:new\s+)?(?:custom\s+)?(?:slash\s+)?command)\b",
    re.IGNORECASE,
)
_TRIVIAL = re.compile(
    r"^\s*(?:please\s+)?(?:(?:un)?lock|(?:un)?hide|list|show|who|what(?:'s| is)?|how many|stats?|ping|"
    r"(?:re)?name|slowmode|delete (?:this|that)|undo|thanks?|ty|ok(?:ay)?)\b",
    re.IGNORECASE,
)


def pick_effort(text: str, default: str = "medium") -> str:
    """low | medium | high for one request."""
    t = (text or "").strip()
    if not t:
        return default
    if len(t) > 500 or t.count("\n") >= 4 or _HEAVY.search(t):
        return "high"
    if len(t) <= 90 and _TRIVIAL.search(t):
        return "low"
    return default
