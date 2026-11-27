"""Flagsmith Management API wrapper (stdlib only).

All calls go to https://api.flagsmith.com/api/v1/ with
``Authorization: Api-Key $FLAGSMITH_API_KEY``. The key is read from the
environment only and is never printed, logged, or written to disk.

Endpoint shapes were taken from the live OpenAPI schema
(https://api.flagsmith.com/api/v1/swagger.json, fetched 26 Nov 2026):
- POST /projects/{project_pk}/features/            (name required)
- POST /projects/{project_pk}/features/{id}/mv-options/
- POST /environments/{env_key}/experiment-metrics/
- POST /environments/{env_key}/experiments/
- POST /environments/{env_key}/experiments/{id}/start|complete|pause
- POST /environments/{env_key}/experiments/{id}/results/refresh
- GET  /environments/{env_key}/experiments/{id}/results
- GET  /environments/{env_key}/warehouse-connections/
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

BASE_URL = "https://api.flagsmith.com/api/v1"
DEFAULT_PROJECT_ID = 55347  # flagpilot (org flagpilot, ID 41516)
DEFAULT_ENVIRONMENT_KEY = "MREvd75rfLxcipttxXKXXQ"  # Development (client key)


class FlagsmithAPIError(Exception):
    """A Management API call failed (HTTP error or unusable payload)."""

    def __init__(self, status, message, body=None):
        super().__init__(f"Flagsmith API {status}: {message}")
        self.status = status
        self.body = body


class FlagsmithClient:
    """Thin wrapper around the Flagsmith Management API."""

    def __init__(self, api_key=None, project_id=None, environment_key=None,
                 base_url=BASE_URL):
        self.api_key = api_key or os.environ.get("FLAGSMITH_API_KEY", "")
        if not self.api_key:
            raise FlagsmithAPIError(
                0, "FLAGSMITH_API_KEY is not set (env var or .env file). "
                "Create a Master API key in the Flagsmith dashboard "
                "(Organisation settings) — no key is bundled with FlagPilot."
            )
        self.project_id = int(project_id or os.environ.get(
            "FLAGSMITH_PROJECT_ID", DEFAULT_PROJECT_ID))
        self.environment_key = environment_key or os.environ.get(
            "FLAGSMITH_ENVIRONMENT_KEY", DEFAULT_ENVIRONMENT_KEY)
        self.base_url = base_url.rstrip("/")

    # -- low-level ------------------------------------------------------
    def _request(self, method, path, body=None):
        url = self.base_url + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Api-Key {self.api_key}")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", "FlagPilot/1.0")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode())
            except Exception:
                payload = {}
            detail = ""
            if isinstance(payload, dict):
                detail = payload.get("detail") or payload.get("message") or ""
                if not detail and payload.get("non_field_errors"):
                    detail = "; ".join(str(x) for x in payload["non_field_errors"])
                if not detail:
                    detail = json.dumps(payload)[:400]
            raise FlagsmithAPIError(exc.code, detail or exc.reason, payload)
        except urllib.error.URLError as exc:
            raise FlagsmithAPIError(0, f"network error: {exc.reason}")

    def _get(self, path):
        return self._request("GET", path)

    def _post(self, path, body=None):
        return self._request("POST", path, body or {})

    def _put(self, path, body):
        return self._request("PUT", path, body)

    def _patch(self, path, body):
        return self._request("PATCH", path, body)

    # -- projects / features --------------------------------------------
    def list_features(self):
        """All features in the project (paginated; follows `next`)."""
        out, url = [], f"/projects/{self.project_id}/features/"
        while url:
            page = self._get(url)
            if isinstance(page, dict):
                out.extend(page.get("results", []))
                nxt = page.get("next")
                url = nxt.replace(self.base_url, "") if nxt else None
            else:  # plain list
                out.extend(page)
                url = None
        return out

    def find_feature_by_name(self, name):
        for feat in self.list_features():
            if feat.get("name") == name:
                return feat
        return None

    def get_feature(self, feature_id):
        return self._get(f"/projects/{self.project_id}/features/{feature_id}/")

    def create_feature(self, name, description="", initial_value="control"):
        """Create a MULTIVARIATE flag. Returns the feature object."""
        body = {
            "name": name,
            "type": "MULTIVARIATE",
            "default_enabled": True,
            "initial_value": initial_value,
            "description": description or f"FlagPilot experiment flag: {name}",
        }
        return self._post(f"/projects/{self.project_id}/features/", body)

    def create_mv_option(self, feature_id, key, value, allocation):
        """Create one variant. `key` must match ^[-a-zA-Z0-9_]+$."""
        body = {
            "feature": feature_id,
            "type": "unicode",
            "string_value": value,
            "default_percentage_allocation": allocation,
            "key": key,
        }
        return self._post(
            f"/projects/{self.project_id}/features/{feature_id}/mv-options/",
            body,
        )

    def list_mv_options(self, feature_id):
        return self._get(
            f"/projects/{self.project_id}/features/{feature_id}/mv-options/"
        )

    # -- feature states (environment rollout) ----------------------------
    def list_feature_states(self, feature_id):
        page = self._get(
            f"/environments/{self.environment_key}/featurestates/"
            f"?feature={feature_id}"
        )
        if isinstance(page, dict):
            return page.get("results", [])
        return page

    def update_feature_state(self, state_id, enabled, value, mv_values):
        """Set an environment feature state (winner rollout).

        mv_values: [{"multivariate_feature_option": id,
                      "percentage_allocation": pct}, ...]
        """
        body = {
            "enabled": enabled,
            "feature_state_value": value,
            "multivariate_feature_state_values": mv_values,
        }
        return self._put(
            f"/environments/{self.environment_key}/featurestates/{state_id}/",
            body,
        )

    # -- metrics ----------------------------------------------------------
    def list_metrics(self):
        page = self._get(
            f"/environments/{self.environment_key}/experiment-metrics/"
        )
        if isinstance(page, dict):
            return page.get("results", [])
        return page

    def find_metric_by_name(self, name):
        for metric in self.list_metrics():
            if metric.get("name") == name:
                return metric
        return None

    def get_metric(self, metric_id):
        return self._get(
            f"/environments/{self.environment_key}/experiment-metrics/"
            f"{metric_id}/"
        )

    def create_metric(self, name, event, aggregation="occurrence",
                      direction="up"):
        body = {
            "name": name,
            "aggregation": aggregation,
            "direction": direction,
            "definition": {"version": 1, "event": event},
        }
        return self._post(
            f"/environments/{self.environment_key}/experiment-metrics/", body
        )

    # -- experiments ------------------------------------------------------
    def list_experiments(self):
        page = self._get(f"/environments/{self.environment_key}/experiments/")
        if isinstance(page, dict):
            return page.get("results", [])
        return page

    def find_experiment_by_name(self, name):
        for exp in self.list_experiments():
            if exp.get("name") == name:
                return exp
        return None

    def get_experiment(self, experiment_id):
        return self._get(
            f"/environments/{self.environment_key}/experiments/{experiment_id}/"
        )

    def create_experiment(self, feature_id, name, hypothesis, metric_ids,
                          mv_options, rollout_percent=100):
        """Create an experiment (not started).

        mv_options: [{"id": <mv-option id>, "allocation": <pct>}, ...]
        metric_ids: [int, ...] — referenced as strings (schema: string).
        Falls back to metric names if the API rejects the id reference.
        """
        metrics = [
            {"metric": str(mid), "expected_direction": "up"}
            for mid in metric_ids
        ]
        body = {
            "feature": feature_id,
            "name": name,
            "hypothesis": hypothesis,
            "metrics": metrics,
            "experiment_rollout": {
                "enabled": True,
                "rollout_percentage": rollout_percent,
                "feature_state_value": {"type": "unicode", "value": "control"},
                "multivariate_feature_state_values": [
                    {"multivariate_feature_option": opt["id"],
                     "percentage_allocation": opt["allocation"]}
                    for opt in mv_options
                ],
            },
        }
        try:
            return self._post(
                f"/environments/{self.environment_key}/experiments/", body
            )
        except FlagsmithAPIError as exc:
            if exc.status == 400 and "metric" in str(exc).lower():
                # Retry referencing metrics by name instead of id.
                names = []
                for mid in metric_ids:
                    try:
                        names.append(self.get_metric(mid).get("name", str(mid)))
                    except FlagsmithAPIError:
                        names.append(str(mid))
                body["metrics"] = [
                    {"metric": n, "expected_direction": "up"} for n in names
                ]
                return self._post(
                    f"/environments/{self.environment_key}/experiments/", body
                )
            raise

    def start_experiment(self, experiment_id):
        return self._post(
            f"/environments/{self.environment_key}/experiments/"
            f"{experiment_id}/start/"
        )

    def pause_experiment(self, experiment_id):
        return self._post(
            f"/environments/{self.environment_key}/experiments/"
            f"{experiment_id}/pause/"
        )

    def complete_experiment(self, experiment_id):
        return self._post(
            f"/environments/{self.environment_key}/experiments/"
            f"{experiment_id}/complete/"
        )

    def refresh_results(self, experiment_id):
        return self._post(
            f"/environments/{self.environment_key}/experiments/"
            f"{experiment_id}/results/refresh/"
        )

    def get_results(self, experiment_id):
        return self._get(
            f"/environments/{self.environment_key}/experiments/"
            f"{experiment_id}/results/"
        )

    # -- environment / warehouse ------------------------------------------
    def get_environment(self):
        return self._get(f"/environments/{self.environment_key}/")

    def get_warehouse_connections(self):
        page = self._get(
            f"/environments/{self.environment_key}/warehouse-connections/"
        )
        if isinstance(page, dict):
            return page.get("results", [])
        return page

    def dashboard_experiment_url(self, experiment_id):
        return (
            "https://app.flagsmith.com/project/"
            f"{self.project_id}/environment/{self.environment_key}"
            f"/experiments/{experiment_id}"
        )
