"""Traffic simulator — drives the demo shop's experiment with real users.

Uses the official Flagsmith Python SDK (6.7.0) against the environment
(client) key: identify -> getExperimentFlag (records an exposure) ->
trackEvent (records a conversion). Deterministic via --seed so the demo
reproduces exactly.

The SDK is an optional dependency: it is only imported here, and only when
`simulate` runs. If the import fails we add the pip --user site-packages
dir to sys.path first (this VM's python has ENABLE_USER_SITE=False).
"""

from __future__ import annotations

import random
import sys
import time


def _load_sdk():
    try:
        from flagsmith import Flagsmith
        return Flagsmith
    except ImportError:
        pass
    # Fall back to the pip --user install location.
    import site
    user_site = site.getusersitepackages()
    if user_site and user_site not in sys.path:
        sys.path.insert(0, user_site)
    from flagsmith import Flagsmith  # raises if truly missing
    return Flagsmith


def run(env_key, flag_name, metric_event, users=400, seed=42,
        rate_control=0.05, rate_variant=0.08, progress=False):
    """Simulate `users` shoppers. Returns per-variant exposure/conversion counts."""
    Flagsmith = _load_sdk()
    rng = random.Random(seed)
    client = Flagsmith(environment_key=env_key, enable_events=True)
    counts = {
        "control": {"exposed": 0, "converted": 0},
        "variant-b": {"exposed": 0, "converted": 0},
        "other": {"exposed": 0, "converted": 0},
    }
    try:
        for i in range(users):
            identifier = f"sim-user-{seed}-{i:04d}"
            flag = client.get_experiment_flag(flag_name, identifier)
            key = None
            if flag is not None:
                # flag.variant is the multivariate option key ("control"/"variant-b")
                key = getattr(flag, "variant", None) or None
            if key == "control":
                bucket, rate = "control", rate_control
            elif key == "variant-b":
                bucket, rate = "variant-b", rate_variant
            else:
                # Not enrolled / flag missing / no variant — no exposure recorded.
                bucket, rate = "other", 0.0
            counts[bucket]["exposed"] += 1
            if rate > 0 and rng.random() < rate:
                client.track_event(metric_event, identifier=identifier)
                counts[bucket]["converted"] += 1
            if progress and (i + 1) % 100 == 0:
                print(f"  ... {i + 1}/{users} users simulated", flush=True)
    finally:
        # Flush the async event processor, then close.
        try:
            client.flush_events()
        except Exception:
            pass
        time.sleep(1)
        try:
            client.close()
        except Exception:
            pass
    return counts


def summarise(counts):
    lines = []
    for bucket in ("control", "variant-b", "other"):
        c = counts[bucket]
        rate = (100.0 * c["converted"] / c["exposed"]) if c["exposed"] else 0.0
        lines.append(
            f"  {bucket:10s} exposed={c['exposed']:4d} "
            f"converted={c['converted']:4d} rate={rate:.2f}%"
        )
    return "\n".join(lines)
