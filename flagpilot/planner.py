"""Prompt -> ExperimentSpec.

Two parsers, in priority order:
1. Rule-based (default) — deterministic, no key, no network. It extracts
   the flag name, variant texts, metric event and split from the prompt with
   heuristics, and records every default it had to assume so the human can
   see exactly what was guessed.
2. Groq LLM (opt-in, --llm groq) — openai/gpt-oss-120b on the free tier.
   Falls back to the rule-based parser on any failure. NOT exercised on
   26 Nov (shared Groq budget was nearly exhausted by the PLE run).

The demo prompt the whole flow is built around:
    "Test two checkout button texts, measure purchases, 50/50"
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field, asdict

GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# Canonical demo defaults, keyed by flag name. Used only when the prompt
# does not spell out the variant texts.
DEFAULT_VARIANTS = {
    "checkout_button": ("Buy now", "Get yours today"),
    "signup_button": ("Sign up free", "Start free today"),
    "pricing_cta": ("See pricing", "Get started"),
    "headline": ("Welcome", "Your work, done faster"),
}

# noun -> flag name, in priority order (first match wins)
FLAG_PATTERNS = [
    (r"checkout\s+button", "checkout_button"),
    (r"sign[- ]?up\s+button", "signup_button"),
    (r"pricing", "pricing_cta"),
    (r"headline", "headline"),
    (r"hero\s+title", "headline"),
    (r"onboarding", "onboarding_flow"),
    (r"\bbutton\b", "button_test"),
    (r"\bprice\b", "pricing_test"),
    (r"\bmodal\b", "modal_test"),
]

# event word -> metric event name
METRIC_PATTERNS = [
    (r"purchas|buy|checkout|order", "purchase"),
    (r"sign[- ]?up|regist", "signup"),
    (r"subscri", "subscribe"),
    (r"click", "click"),
    (r"download", "download"),
]


def slugify(text):
    text = text.strip().lower()
    text = re.sub(r"[^a-z0-9]+", "_", text)
    return re.sub(r"_+", "_", text).strip("_") or "experiment_flag"


@dataclass
class ExperimentSpec:
    """Everything FlagPilot needs to build one experiment."""
    version: int = 1
    prompt: str = ""
    flag_name: str = "experiment_flag"
    flag_description: str = ""
    control_key: str = "control"
    control_value: str = "Control"
    variant_key: str = "variant-b"
    variant_value: str = "Variant B"
    control_allocation: float = 50.0
    variant_allocation: float = 50.0
    metric_name: str = "conversion"
    metric_event: str = "conversion"
    metric_aggregation: str = "occurrence"
    metric_direction: str = "up"
    hypothesis: str = ""
    rollout_percent: float = 100.0
    assumptions: list = field(default_factory=list)

    @property
    def experiment_name(self):
        return f"{self.flag_name}-test"

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        known = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in known})


def _find_flag_name(prompt):
    low = prompt.lower()
    for pattern, name in FLAG_PATTERNS:
        if re.search(pattern, low):
            return name, False
    # Fallback: the noun phrase after "test"/"try"/"compare".
    m = re.search(r"(?:test|try|compare)\s+(?:two\s+|the\s+)?([a-z][a-z ]{2,30})",
                  low)
    if m:
        return slugify(m.group(1)), True
    return "experiment_flag", True


def _find_variants(prompt, flag_name):
    """Quoted strings are variant texts. Otherwise use the demo defaults."""
    quoted = re.findall(r'"([^"]+)"|\'([^\']+)\'', prompt)
    texts = [a or b for a, b in quoted]
    if len(texts) >= 2:
        return texts[0], texts[1], False
    if len(texts) == 1:
        default = DEFAULT_VARIANTS.get(flag_name, ("Control", "Variant B"))
        return texts[0], default[1], True
    default = DEFAULT_VARIANTS.get(flag_name, ("Control", "Variant B"))
    return default[0], default[1], True


def _find_metric(prompt):
    low = prompt.lower()
    for pattern, event in METRIC_PATTERNS:
        if re.search(pattern, low):
            return event, False
    return "conversion", True


def _find_split(prompt):
    m = re.search(r"(\d+)\s*/\s*(\d+)", prompt)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a + b > 0:
            return round(100.0 * a / (a + b), 1), False
    m = re.search(r"(\d+)\s*%", prompt)
    if m:
        return float(m.group(1)), False
    return 50.0, True


def parse_rule_based(prompt):
    """Deterministic prompt -> spec. No key, no network, no surprises."""
    spec = ExperimentSpec(prompt=prompt)
    flag_name, flag_assumed = _find_flag_name(prompt)
    spec.flag_name = flag_name
    if flag_assumed:
        spec.assumptions.append(
            f"flag name guessed as '{flag_name}' (no known noun in prompt)")
    control, variant, variants_assumed = _find_variants(prompt, flag_name)
    spec.control_value = control
    spec.variant_value = variant
    if variants_assumed:
        spec.assumptions.append(
            f"variant texts not in prompt — using defaults "
            f"'{control}' / '{variant}'")
    event, metric_assumed = _find_metric(prompt)
    spec.metric_event = event
    spec.metric_name = event
    if metric_assumed:
        spec.assumptions.append(
            "metric event not in prompt — using generic 'conversion'")
    split, split_assumed = _find_split(prompt)
    spec.control_allocation = split
    spec.variant_allocation = round(100.0 - split, 1)
    if split_assumed:
        spec.assumptions.append("split not in prompt — using 50/50")
    spec.flag_description = (
        f"FlagPilot experiment flag for '{flag_name}' "
        f"(prompt: {prompt[:120]})"
    )
    spec.hypothesis = (
        f"Variant '{variant}' outperforms control '{control}' on "
        f"{event} for {flag_name}."
    )
    return spec


def parse_with_groq(prompt, api_key=None, model=GROQ_MODEL):
    """LLM prompt -> spec via Groq (free tier). Raises on any failure."""
    key = api_key or os.environ.get("GROQ_API_KEY", "")
    if not key:
        raise RuntimeError("GROQ_API_KEY is not set")
    system = (
        "You turn a plain-English A/B test idea into a JSON experiment spec. "
        "Reply with JSON ONLY, no other text. Keys: flag_name (snake_case), "
        "control_value, variant_value, metric_event (one word, e.g. purchase), "
        "control_allocation (number, 0-100), hypothesis (one sentence). "
        "If the prompt lacks variant texts, invent plausible ones for the "
        "context. If it lacks a split, use 50."
    )
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_tokens": 512,
    }).encode()
    req = urllib.request.Request(GROQ_URL, data=body, method="POST")
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Groq API {exc.code}: {exc.read()[:200]!r}")
    text = payload["choices"][0]["message"]["content"].strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S)
    data = json.loads(text)
    spec = ExperimentSpec(prompt=prompt)
    spec.flag_name = slugify(str(data.get("flag_name", "experiment_flag")))
    spec.control_value = str(data.get("control_value", "Control"))
    spec.variant_value = str(data.get("variant_value", "Variant B"))
    spec.metric_event = slugify(str(data.get("metric_event", "conversion")))
    spec.metric_name = spec.metric_event
    alloc = float(data.get("control_allocation", 50))
    spec.control_allocation = alloc
    spec.variant_allocation = round(100.0 - alloc, 1)
    spec.hypothesis = str(data.get("hypothesis", ""))
    spec.flag_description = (
        f"FlagPilot experiment flag for '{spec.flag_name}' "
        f"(prompt: {prompt[:120]})"
    )
    spec.assumptions.append("parsed by Groq LLM (openai/gpt-oss-120b)")
    return spec


def parse_prompt(prompt, llm="rule"):
    """Rule-based first; Groq only when asked for, with rule fallback."""
    if llm == "groq":
        try:
            return parse_with_groq(prompt)
        except Exception as exc:  # noqa: BLE001 - fallback is the point
            spec = parse_rule_based(prompt)
            spec.assumptions.append(f"Groq failed ({exc}); rule-based fallback")
            return spec
    return parse_rule_based(prompt)
