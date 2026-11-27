# FlagPilot — prompt-to-experiment copilot for Flagsmith

> **Toggle Wars — Track 02: AI Agents and Feature Flags ($1,000).**
> One prompt becomes a running Flagsmith experiment — with a human in the
> loop at every mutation.

Setting up an A/B test in the dashboard is ~15 manual steps: create a
multivariate flag, add variants with keys, define a metric, wire up an
experiment, start it, watch results, then roll out the winner by hand.
FlagPilot compresses all of that into one prompt — and adds the safety piece
the dashboard flow lacks: a **dry-run diff + explicit `--approve` gate**
before anything is created, started, or rolled out.

```
$ flagpilot plan "Test two checkout button texts, measure purchases, 50/50"
→ plan.json: flag checkout_button, control "Buy now", variant "Get yours today",
  metric purchase (occurrence, up), hypothesis, 50/50 split

$ flagpilot apply --plan plan.json --dry-run     # see the exact API calls
$ flagpilot apply --plan plan.json --approve     # creates flag + variants + metric + experiment
$ flagpilot start checkout_button-test --approve
$ flagpilot simulate --plan plan.json --users 400 --seed 42
$ flagpilot results checkout_button-test         # win probability per variant
$ flagpilot rollout checkout_button-test --winner variant-b --approve
```

## Demo video

*(Recorded 27 Nov 2026 — link added at submit time.)*
Prompt → plan → approve → live experiment in the Flagsmith dashboard →
simulated traffic → results with win probability → winner rollout. Under
3 minutes, end to end, on real Flagsmith Cloud (free tier).

## Quickstart

```bash
git clone https://github.com/jajanb923-netizen/flagpilot
cd flagpilot
cp .env.example .env   # then set FLAGSMITH_API_KEY (Master API key, dashboard)
# `simulate` needs the Python SDK (optional extra):
pip install flagsmith

# No key at all? `plan` and --dry-run work offline (rule-based parser).
python3 -m flagpilot.cli plan "Test two checkout button texts, measure purchases, 50/50"
python3 -m flagpilot.cli apply --plan plan.json --dry-run
```

Or install it: `pip install -e .` then use the `flagpilot` command directly.

## Commands

| Command | What it does | Mutates? |
|---|---|---|
| `plan "<prompt>" [--llm rule\|groq] [--out plan.json]` | Prompt → experiment spec (flag, variants, metric, hypothesis, split). Rule-based by default; `--llm groq` uses free gpt-oss-120b with rule fallback. | No |
| `apply --plan plan.json [--dry-run] [--approve]` | Creates the multivariate flag + variants (with keys) + metric + experiment (not started). Reuses existing objects by name. | Yes, with `--approve` |
| `start <experiment> [--approve]` | Starts the experiment (locks the flag, enables rollout). | Yes, with `--approve` |
| `simulate --plan plan.json [--users 400] [--seed 42] [--rate-control 0.05] [--rate-variant 0.08]` | Deterministic simulated shoppers: exposure via `getExperimentFlag`, conversion via `purchase` event. | Writes events only |
| `results <experiment>` | Refreshes + prints win probability per variant, suggests a winner. | Refresh only |
| `rollout <experiment> --winner <key> [--approve]` | Sets the flag to the winner at 100% and completes the experiment. | Yes, with `--approve` |
| `audit` | Lists flags; flags ones older than 30 days for review. Advisory only. | No |
| `warehouse` | Checks the environment's warehouse connection (experiments need one). | No |

Every mutating command without `--approve` prints its dry-run and refuses
to run. Nothing is ever created, started, or rolled out silently.

## How it works

- **Core: Python 3 stdlib only** (`urllib`, `argparse`, `json`). Zero install
  friction; deterministic and testable.
- **Flagsmith access: direct Management API** (`https://api.flagsmith.com/api/v1`,
  `Authorization: Api-Key`). The MCP server is deliberately NOT used for
  writes — per the official docs it cannot start experiments.
- **Parsing: rule-based first.** Flag name, variant texts, metric event and
  split are extracted with heuristics; every default is recorded in the plan
  as an `assumption` so the human sees what was guessed. Groq is an opt-in
  second opinion, never a requirement — the demo runs with no key at all.
- **Demo app: "Kunyuk Coffee"** (`demo/shop/index.html`) — one static page,
  JS SDK `@flagsmith/flagsmith@12.4.0`, `enableEvents: true`. The checkout
  button renders from the experiment flag; a click sends the `purchase` event.
  Serve with `python3 -m http.server` from `demo/shop`.
- **Simulator** (`flagpilot simulate`) — official Python SDK (6.7.0):
  identify → `getExperimentFlag` (exposure) → `trackEvent` (conversion),
  seeded for reproducible demo runs.

## Demo scenario (fixed, for a reproducible video)

- Flag `checkout_button`, multivariate. Control: "Buy now" / Variant B:
  "Get yours today". Metric: `purchase` event, occurrence, direction up.
- Hypothesis: "A benefit-led CTA converts better than a plain CTA on the
  Kunyuk Coffee checkout." Split 50/50, rollout 100%.
- Simulator: 400 users, seed 42, control 5% / variant 8% purchase rate —
  visible separation in Flagsmith results within minutes.

## Why this maps to the Track 02 scorecard

- **Use of Flagsmith**: the whole tool is Flagsmith operations — flags,
  variants, metrics, experiments, results, rollout. Nothing works without a
  live Flagsmith project.
- **Impact**: every team running experiments does this by hand in the
  dashboard today; FlagPilot compresses prompt → running experiment to under
  a minute, and the approval gate is the missing safety piece for letting an
  agent touch production flags.
- **Creativity**: the closed loop (plan → approve → run → measure →
  recommend → rollout) with a dry-run diff. The official setup prompt stops
  at setup; FlagPilot operates.
- **Demo video**: live end-to-end on real Flagsmith Cloud — prompt, plan,
  approve, dashboard experiment, simulated traffic, results with win
  probability, winner rollout.

## Safety

- Keys only from environment variables (`.env` supported, gitignored).
  Never printed, never committed, never in chat.
- `--dry-run` on every mutating command; `--approve` required for every
  mutation. No silent writes, ever.
- Plan files are plain JSON — review before you approve.

## License

MIT — see [LICENSE](LICENSE).
