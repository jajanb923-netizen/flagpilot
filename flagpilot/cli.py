#!/usr/bin/env python3
"""FlagPilot — prompt-to-experiment CLI copilot for Flagsmith (Track 02).

    flagpilot plan "Test two checkout button texts, measure purchases, 50/50"
    flagpilot apply --plan plan.json --dry-run
    flagpilot apply --plan plan.json --approve
    flagpilot start checkout_button-test --approve
    flagpilot simulate --plan plan.json --users 400 --seed 42
    flagpilot results checkout_button-test
    flagpilot rollout checkout_button-test --winner variant-b --approve

Config (in priority order: flags > env vars > .env file > defaults):
    FLAGSMITH_API_KEY          Master API key (Management API) — required
                               for apply/start/results/rollout/audit.
    FLAGSMITH_PROJECT_ID       default 55347 (flagpilot)
    FLAGSMITH_ENVIRONMENT_KEY  default MREvd75rfLxcipttxXKXXQ (Development)
    GROQ_API_KEY               optional, only for --llm groq

Safety: keys come from env only, are never printed, and every mutation
needs an explicit --approve. `plan` and --dry-run never touch Flagsmith.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flagpilot import approve as approve_mod  # noqa: E402
from flagpilot.client import FlagsmithClient, FlagsmithAPIError  # noqa: E402
from flagpilot.planner import ExperimentSpec, parse_prompt  # noqa: E402

VERSION = "1.0.0"


def load_dotenv(path=".env"):
    """Minimal .env loader (KEY=VALUE, no interpolation). No secrets printed."""
    if not os.path.exists(path):
        return
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            os.environ.setdefault(key, value)


def make_client(args):
    return FlagsmithClient(
        project_id=args.project,
        environment_key=args.env,
    )


def resolve_experiment(client, name_or_id):
    """Find an experiment by id (digits) or by name (prefers non-completed)."""
    if str(name_or_id).isdigit():
        return client.get_experiment(int(name_or_id))
    exp = client.find_experiment_by_name(name_or_id)
    if exp is None:
        # Maybe the caller passed "<flag>-test" while the experiment has a
        # different name — list and suggest.
        names = [e.get("name") for e in client.list_experiments()]
        hint = f" Known experiments: {', '.join(names) or 'none'}."
        raise FlagsmithAPIError(0, f"no experiment named '{name_or_id}'.{hint}")
    return exp


def cmd_plan(args):
    prompt = " ".join(args.prompt)
    spec = parse_prompt(prompt, llm=args.llm)
    out = args.out or "plan.json"
    with open(out, "w") as fh:
        json.dump(spec.to_dict(), fh, indent=2)
    print(f"Plan for: {prompt!r}\n")
    print(f"  flag        {spec.flag_name} (multivariate, enabled)")
    print(f"  control     [{spec.control_key}] {spec.control_value!r} "
          f"({spec.control_allocation}%)")
    print(f"  variant     [{spec.variant_key}] {spec.variant_value!r} "
          f"({spec.variant_allocation}%)")
    print(f"  metric      {spec.metric_name} — {spec.metric_event} "
          f"({spec.metric_aggregation}, {spec.metric_direction})")
    print(f"  hypothesis  {spec.hypothesis}")
    print(f"  rollout     {spec.rollout_percent}% of traffic")
    if spec.assumptions:
        print("  assumptions:")
        for a in spec.assumptions:
            print(f"    - {a}")
    print(f"\nSaved to {out}. Review it, then run:")
    print(f"  flagpilot apply --plan {out} --dry-run")
    return 0


def cmd_apply(args):
    with open(args.plan) as fh:
        spec = ExperimentSpec.from_dict(json.load(fh))
    calls = approve_mod.plan_calls(spec)
    print(approve_mod.render_dry_run(calls))
    if args.dry_run:
        return 0
    approve_mod.require_approve(
        args.approve, "create flags, metrics and experiments")
    client = make_client(args)
    print("\nApplying (approved)...")
    # Flag — reuse if it already exists.
    feature = client.find_feature_by_name(spec.flag_name)
    if feature:
        print(f"  flag '{spec.flag_name}' already exists (id {feature['id']}) — reusing")
    else:
        feature = client.create_feature(
            spec.flag_name, spec.flag_description, spec.control_value)
        print(f"  flag '{spec.flag_name}' created (id {feature['id']})")
    fid = feature["id"]
    # Variants — reuse by key.
    existing = {opt.get("key"): opt for opt in client.list_mv_options(fid)}
    mv_ids = {}
    for key, value, alloc in (
            (spec.control_key, spec.control_value, spec.control_allocation),
            (spec.variant_key, spec.variant_value, spec.variant_allocation)):
        if key in existing:
            mv_ids[key] = existing[key]["id"]
            print(f"  variant [{key}] already exists (id {mv_ids[key]}) — reusing")
        else:
            opt = client.create_mv_option(fid, key, value, alloc)
            mv_ids[key] = opt["id"]
            print(f"  variant [{key}] {value!r} created (id {opt['id']})")
    # Metric — reuse by name.
    metric = client.find_metric_by_name(spec.metric_name)
    if metric:
        print(f"  metric '{spec.metric_name}' already exists "
              f"(id {metric['id']}) — reusing")
    else:
        metric = client.create_metric(
            spec.metric_name, spec.metric_event,
            spec.metric_aggregation, spec.metric_direction)
        print(f"  metric '{spec.metric_name}' created (id {metric['id']})")
    # Experiment — reuse a not-yet-started one by name, else create.
    exp = client.find_experiment_by_name(spec.experiment_name)
    if exp and exp.get("status") in ("created",):
        print(f"  experiment '{spec.experiment_name}' already exists "
              f"(id {exp['id']}, status {exp['status']}) — reusing")
    else:
        mv_options = [
            {"id": mv_ids[spec.control_key],
             "allocation": spec.control_allocation},
            {"id": mv_ids[spec.variant_key],
             "allocation": spec.variant_allocation},
        ]
        exp = client.create_experiment(
            fid, spec.experiment_name, spec.hypothesis, [metric["id"]],
            mv_options, spec.rollout_percent)
        print(f"  experiment '{spec.experiment_name}' created "
              f"(id {exp['id']}, status {exp.get('status')})")
    record = {
        "spec": spec.to_dict(),
        "feature_id": fid,
        "mv_option_ids": mv_ids,
        "metric_id": metric["id"],
        "experiment_id": exp["id"],
        "dashboard_url": client.dashboard_experiment_url(exp["id"]),
    }
    applied_path = args.plan + ".applied.json"
    with open(applied_path, "w") as fh:
        json.dump(record, fh, indent=2)
    print(f"\nDone. Experiment id {exp['id']} (status: {exp.get('status')}).")
    print(f"Dashboard: {record['dashboard_url']}")
    print(f"Record saved to {applied_path}")
    print("Next: flagpilot start "
          f"{spec.experiment_name} --approve")
    return 0


def cmd_start(args):
    client = make_client(args)
    exp = resolve_experiment(client, args.experiment)
    if exp.get("status") == "running":
        print(f"Experiment '{exp['name']}' (id {exp['id']}) is already running.")
        return 0
    approve_mod.require_approve(
        args.approve, f"start experiment '{exp['name']}'")
    started = client.start_experiment(exp["id"])
    print(f"Experiment '{exp['name']}' (id {exp['id']}) started "
          f"(status: {started.get('status', 'running')}).")
    print("The flag is now locked and rollout is live. "
          "Simulate traffic with:")
    print(f"  flagpilot simulate --plan plan.json --users 400 --seed 42")
    return 0


def cmd_simulate(args):
    from flagpilot import simulate as sim_mod
    if args.plan:
        with open(args.plan) as fh:
            spec = ExperimentSpec.from_dict(json.load(fh))
        flag_name = args.flag or spec.flag_name
        metric_event = args.metric_event or spec.metric_event
    else:
        flag_name = args.flag
        metric_event = args.metric_event
        if not flag_name or not metric_event:
            raise SystemExit("simulate needs --plan plan.json or "
                             "--flag NAME --metric-event EVENT")
    client_env = args.env or os.environ.get(
        "FLAGSMITH_ENVIRONMENT_KEY", "")
    if not client_env:
        raise SystemExit("FLAGSMITH_ENVIRONMENT_KEY is not set")
    print(f"Simulating {args.users} users on flag '{flag_name}' "
          f"(seed {args.seed}, control {args.rate_control:.0%}, "
          f"variant {args.rate_variant:.0%})...")
    counts = sim_mod.run(
        client_env, flag_name, metric_event, users=args.users,
        seed=args.seed, rate_control=args.rate_control,
        rate_variant=args.rate_variant, progress=True)
    print(sim_mod.summarise(counts))
    print("Events flushed to Flagsmith. Exposures + purchases should appear "
          "in the dashboard within a few minutes (warehouse processing).")
    return 0


def _pick_winner(results):
    """Best-effort winner pick from a results payload of unknown shape."""
    variants = None
    if isinstance(results, dict):
        variants = (results.get("variants") or results.get("results")
                    or results.get("data"))
    if not isinstance(variants, list):
        return None, results
    best, best_score = None, -1.0
    for var in variants:
        if not isinstance(var, dict):
            continue
        score = var.get("win_probability", var.get("winProbability"))
        if score is None:
            exp = var.get("exposures", 0) or 0
            conv = var.get("conversions", 0) or 0
            score = (conv / exp) if exp else 0.0
        if score > best_score:
            best_score, best = score, var
    return best, variants


def cmd_results(args):
    client = make_client(args)
    exp = resolve_experiment(client, args.experiment)
    print(f"Experiment '{exp['name']}' (id {exp['id']}, "
          f"status {exp.get('status')})")
    try:
        client.refresh_results(exp["id"])
        print("Results refreshed.")
    except FlagsmithAPIError as exc:
        print(f"Refresh skipped ({exc}). Showing last computed results.")
    results = client.get_results(exp["id"])
    print(json.dumps(results, indent=2)[:4000])
    best, variants = _pick_winner(results)
    if best:
        label = (best.get("variant") or best.get("variant_key")
                 or best.get("name") or best.get("multivariate_feature_option"))
        score = best.get("win_probability", best.get("winProbability"))
        print(f"\nSuggested winner: {label}"
              + (f" (win probability {score:.1%})" if isinstance(score, float)
                 else ""))
    else:
        print("\nNo per-variant results yet — run simulate first, then wait "
              "a few minutes for the warehouse to process events.")
    return 0


def cmd_rollout(args):
    client = make_client(args)
    exp = resolve_experiment(client, args.experiment)
    with open(args.plan) as fh:
        spec = ExperimentSpec.from_dict(json.load(fh))
    winner_key = args.winner
    if winner_key not in (spec.control_key, spec.variant_key):
        raise SystemExit(
            f"unknown winner key '{winner_key}' — expected "
            f"'{spec.control_key}' or '{spec.variant_key}'")
    winner_value = (spec.control_value if winner_key == spec.control_key
                    else spec.variant_value)
    feature = client.find_feature_by_name(spec.flag_name)
    if not feature:
        raise FlagsmithAPIError(0, f"flag '{spec.flag_name}' not found")
    states = client.list_feature_states(feature["id"])
    if not states:
        raise FlagsmithAPIError(
            0, f"no environment feature state for '{spec.flag_name}'")
    state = states[0]
    mv_options = client.list_mv_options(feature["id"])
    mv_values = []
    for opt in mv_options:
        mv_values.append({
            "multivariate_feature_option": opt["id"],
            "percentage_allocation": 100.0 if opt.get("key") == winner_key else 0.0,
        })
    approve_mod.require_approve(
        args.approve,
        f"roll out '{spec.flag_name}' to [{winner_key}] {winner_value!r} "
        f"at 100% and complete experiment '{exp['name']}'")
    client.update_feature_state(state["id"], True, winner_value, mv_values)
    print(f"Flag '{spec.flag_name}' set to [{winner_key}] {winner_value!r} "
          f"at 100% in environment.")
    completed = client.complete_experiment(exp["id"])
    print(f"Experiment '{exp['name']}' completed "
          f"(status: {completed.get('status', 'completed')}).")
    return 0


def cmd_audit(args):
    client = make_client(args)
    features = client.list_features()
    print(f"{len(features)} flags in project {client.project_id}:")
    now = datetime.now(timezone.utc)
    for feat in features:
        created = feat.get("created_date", "")[:10]
        age = ""
        try:
            dt = datetime.fromisoformat(
                feat["created_date"].replace("Z", "+00:00"))
            age = f"{(now - dt).days}d old"
            flag = "  REVIEW" if (now - dt).days > 30 else ""
        except Exception:
            flag = ""
        print(f"  - {feat.get('name')} [{feat.get('type')}] "
              f"enabled={feat.get('default_enabled')} created={created} "
              f"{age}{flag}")
    print("\nAudit is advisory only — it never changes anything.")
    return 0


def cmd_warehouse(args):
    client = make_client(args)
    env = client.get_environment()
    print(f"Environment: {env.get('name')} (key {client.environment_key[:8]}...)")
    conns = client.get_warehouse_connections()
    if not conns:
        print("No warehouse connection. Enable it in the dashboard: "
              "Environment Settings -> Warehouse -> Flagsmith -> Enable, "
              "then send a test event.")
        return 1
    for conn in conns:
        print(f"  warehouse: {conn.get('warehouse', conn.get('type', '?'))} "
              f"status={conn.get('status', '?')}")
        events = conn.get("events_received", conn.get("total_events"))
        if events is not None:
            print(f"  events received: {events}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="flagpilot",
        description="Prompt-to-experiment CLI copilot for Flagsmith.")
    parser.add_argument("--version", action="version",
                        version=f"flagpilot {VERSION}")
    parser.add_argument("--project", default=None,
                        help="Flagsmith project id (default: env or 55347)")
    parser.add_argument("--env", default=None,
                        help="Flagsmith environment key (default: env or Dev)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("plan", help="turn a prompt into an experiment plan")
    p.add_argument("prompt", nargs="+", help="the experiment idea")
    p.add_argument("--out", default="plan.json")
    p.add_argument("--llm", choices=["rule", "groq"], default="rule")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("apply", help="create flag + metric + experiment")
    p.add_argument("--plan", default="plan.json")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--approve", action="store_true")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("start", help="start an experiment")
    p.add_argument("experiment", help="experiment name or id")
    p.add_argument("--approve", action="store_true")
    p.set_defaults(func=cmd_start)

    p = sub.add_parser("simulate", help="simulate shoppers on the flag")
    p.add_argument("--plan", default=None)
    p.add_argument("--flag", default=None)
    p.add_argument("--metric-event", default=None)
    p.add_argument("--users", type=int, default=400)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--rate-control", type=float, default=0.05)
    p.add_argument("--rate-variant", type=float, default=0.08)
    p.set_defaults(func=cmd_simulate)

    p = sub.add_parser("results", help="refresh + show experiment results")
    p.add_argument("experiment", help="experiment name or id")
    p.set_defaults(func=cmd_results)

    p = sub.add_parser("rollout", help="roll out the winner to all traffic")
    p.add_argument("experiment", help="experiment name or id")
    p.add_argument("--winner", required=True,
                   help="variant key: control or variant-b")
    p.add_argument("--plan", default="plan.json")
    p.add_argument("--approve", action="store_true")
    p.set_defaults(func=cmd_rollout)

    p = sub.add_parser("audit", help="list flags, flag stale ones")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("warehouse", help="check warehouse connection status")
    p.set_defaults(func=cmd_warehouse)

    return parser


def main(argv=None):
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FlagsmithAPIError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
