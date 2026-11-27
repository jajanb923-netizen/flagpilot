"""Approval gate + dry-run rendering.

Rule: FlagPilot never mutates Flagsmith without an explicit ``--approve``.
Without it, mutating commands print the exact API calls they WOULD make
and exit non-zero. With ``--dry-run`` they print the same plan and exit 0.
"""

from __future__ import annotations

import json


def plan_calls(spec):
    """The exact Management API calls `apply` would make for a spec."""
    calls = [
        ("POST", f"/projects/{{project}}/features/",
         {"name": spec.flag_name, "type": "MULTIVARIATE",
          "default_enabled": True, "initial_value": spec.control_value}),
        ("POST", f"/projects/{{project}}/features/{{feature}}/mv-options/",
         {"key": spec.control_key, "type": "unicode",
          "string_value": spec.control_value,
          "default_percentage_allocation": spec.control_allocation}),
        ("POST", f"/projects/{{project}}/features/{{feature}}/mv-options/",
         {"key": spec.variant_key, "type": "unicode",
          "string_value": spec.variant_value,
          "default_percentage_allocation": spec.variant_allocation}),
        ("POST", "/environments/{env}/experiment-metrics/",
         {"name": spec.metric_name, "aggregation": spec.metric_aggregation,
          "direction": spec.metric_direction,
          "definition": {"version": 1, "event": spec.metric_event}}),
        ("POST", "/environments/{env}/experiments/",
         {"feature": "{feature}", "name": spec.experiment_name,
          "hypothesis": spec.hypothesis,
          "metrics": [{"metric": "{metric}", "expected_direction": "up"}],
          "experiment_rollout": {
              "enabled": True, "rollout_percentage": spec.rollout_percent,
              "feature_state_value": {"type": "unicode",
                                      "value": spec.control_value},
              "multivariate_feature_state_values": [
                  {"multivariate_feature_option": "{control_option}",
                   "percentage_allocation": spec.control_allocation},
                  {"multivariate_feature_option": "{variant_option}",
                   "percentage_allocation": spec.variant_allocation},
              ]}}),
    ]
    return calls


def render_dry_run(calls):
    lines = ["DRY RUN — no changes will be made. Planned API calls:"]
    for i, (method, path, body) in enumerate(calls, 1):
        lines.append(f"\n  {i}. {method} {path}")
        lines.append("     " + json.dumps(body, indent=None)[:400])
    lines.append("\nRe-run with --approve to execute.")
    return "\n".join(lines)


def require_approve(approve, what):
    """Exit non-zero unless the human passed --approve."""
    if approve:
        return
    raise SystemExit(
        f"Refusing to {what} without --approve.\n"
        f"Run again with --approve after reviewing the dry-run above."
    )
