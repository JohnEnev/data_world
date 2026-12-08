#!/usr/bin/env python3
"""
DataWorld Hybrid — Pure Python 3.13 stdlib HTTP server.
Serves static frontend assets, prewarmed Espresso SVG/PNG landmarks, and JSON APIs
backed by ClickHouse (github.events), F13 Espresso, and Tavily.

Run: python3 server.py   (default port 8001, override with PORT env var)
"""

from __future__ import annotations

import json
import math
import mimetypes
import os
import re
import sys
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import ratelimit
from cache_store import ASSETS_DIR, CacheStore, DATAWORLD_DIR, DEFAULT_DB_PATH, load_dotenv
from clickhouse_client import (
    ClickHouseClient,
    DATASET_END_DATE,
    HISTORY_START_DATE,
    PRIOR_90D_START,
    RECENT_90D_START,
    WINDOW_365D_START,
    WINDOW_LABEL,
    assess_months,
    enrich_history_with_share,
    validate_repo_name,
)
from espresso_client import EspressoClient
from scenes import ISO_SLOTS, ROOT_WORLDS, all_unique_repos, SCENES, THEMES, find_entity_meta, get_scene_spec, resolve_scene_id
from tavily_client import TavilyClient

STATIC_DIR = DATAWORLD_DIR / "static"

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("text/css", ".css")


# Cap on peer repos accepted from the client for a custom-repo join (keeps the
# self-join in the shared-contributor query small and the cache-key space bounded).
MAX_EXISTING_REPOS = 12


class RepoNotFoundError(LookupError):
    """Repo is well-formed but has no events in the ClickHouse window."""


def _growth_tier(growth_ratio: float) -> str:
    """Tier from platform-relative growth (share-of-GitHub-activity change)."""
    if growth_ratio >= 0.20:
        return "surging"
    if growth_ratio >= 0.05:
        return "growing"
    if growth_ratio >= -0.15:
        return "steady"
    return "cooling"


_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _span_label(start_iso: str, end_iso: str) -> str:
    sy, sm, ey, em = int(start_iso[:4]), int(start_iso[5:7]), int(end_iso[:4]), int(end_iso[5:7])
    if sy == ey:
        return f"{_MONTHS[sm - 1]}–{_MONTHS[em - 1]} {ey}"
    return f"{_MONTHS[sm - 1]} {sy}–{_MONTHS[em - 1]} {ey}"


def _prior_end_iso() -> str:
    y, m = int(RECENT_90D_START[:4]), int(RECENT_90D_START[5:7]) - 1
    if m == 0:
        y, m = y - 1, 12
    return f"{y:04d}-{m:02d}-01"


def window_labels() -> dict[str, str]:
    return {
        "recent": _span_label(RECENT_90D_START, DATASET_END_DATE),
        "prior": _span_label(PRIOR_90D_START, _prior_end_iso()),
        "year": _span_label(WINDOW_365D_START, DATASET_END_DATE),
        "history": _span_label(HISTORY_START_DATE, DATASET_END_DATE),
    }


def _compute_proportions(metrics_list: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Map ClickHouse total_events onto crisp visual height scale and pulse frequency."""
    if not metrics_list:
        return {}
    logs = [math.log10(max(int(m.get("total_events", 0)), 10) + 1) for m in metrics_list]
    lo = min(logs)
    hi = max(logs)
    span = max(hi - lo, 0.35)
    total_scene = max(sum(int(m.get("total_events", 0)) for m in metrics_list), 1)
    ranked_names = [
        m["repo_name"]
        for m in sorted(metrics_list, key=lambda r: -int(r.get("total_events", 0)))
    ]
    rank_map = {name: idx + 1 for idx, name in enumerate(ranked_names)}

    out: dict[str, dict[str, Any]] = {}
    for m, lv in zip(metrics_list, logs):
        norm = max(0.0, min(1.0, (lv - lo) / span)) if hi > lo else 0.65
        height_scale = round(0.76 + norm * 0.48, 3)  # 0.76x .. 1.24x
        activity_score = int(round(20 + norm * 80))
        pulse_duration_s = round(3.6 - norm * 2.4, 2)  # 3.6s (calm) .. 1.2s (high-energy)
        raw_growth = float(m.get("growth_ratio", 0.0))
        # Headline growth is relative to the platform (share-of-activity change); raw growth is
        # kept alongside because the playground copy of github.events shrinks over time.
        growth = float(m.get("relative_growth", raw_growth))
        out[m["repo_name"]] = {
            "height_scale": height_scale,
            "activity_score": activity_score,
            "pulse_duration_s": pulse_duration_s,
            "growth_tier": _growth_tier(growth),
            "growth_pct": round(growth * 100.0, 1),
            "raw_growth_pct": round(raw_growth * 100.0, 1),
            "platform_growth_pct": round(float(m.get("platform_growth", 0.0)) * 100.0, 1),
            "share_ppm": float(m.get("share_ppm", 0.0)),
            "rank": rank_map.get(m["repo_name"], 1),
            "share_pct": round((int(m.get("total_events", 0)) / total_scene) * 100.0, 1),
        }
    return out


class DataWorldApp:
    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        assets_dir: Path | str = ASSETS_DIR,
        allow_network: bool = True,
    ) -> None:
        load_dotenv()
        self.cache = CacheStore(db_path=db_path)
        self.assets_dir = Path(assets_dir)
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.ch = ClickHouseClient(cache=self.cache, allow_network=allow_network)
        self.espresso = EspressoClient(cache=self.cache, assets_dir=self.assets_dir, allow_network=allow_network)
        self.tavily = TavilyClient(cache=self.cache, allow_network=allow_network)

    @staticmethod
    def is_scene_repo(repo_name: str) -> bool:
        return repo_name.lower() in {r.lower() for r in all_unique_repos()}

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "DataWorld Hybrid",
            "clickhouse_url": self.ch.url,
            "table": "github.events",
            "cache": self.cache.stats(),
            "landmarks": self.espresso.landmark_status(),
            "scenes": list(SCENES.keys()),
            "themes": list(THEMES.keys()),
            "has_espresso_key": bool(self.espresso.api_key),
            "has_tavily_key": bool(self.tavily.api_key),
        }

    def list_scenes(self) -> dict[str, Any]:
        scenes_summary = [
            {
                "id": s["id"],
                "title": s["title"],
                "subtitle": s["subtitle"],
                "level": s["level"],
                "parent_scene": s["parent_scene"],
                "entity_count": len(s["entities"]),
                "repos": [e["repo_name"] for e in s["entities"]],
            }
            for s in SCENES.values()
        ]
        return {
            "scenes": scenes_summary,
            "root_worlds": ROOT_WORLDS,
            "themes": list(THEMES.values()),
        }

    def build_scene_payload(self, scene_id: str, theme: str = "city", force_refresh: bool = False) -> dict[str, Any]:
        canonical_id = resolve_scene_id(scene_id)
        spec = get_scene_spec(canonical_id)
        theme_key = theme if theme in THEMES else "city"
        repos = [e["repo_name"] for e in spec["entities"]]

        with ThreadPoolExecutor(max_workers=8) as pool:
            f_platform = pool.submit(self.ch.get_platform_baseline, force_refresh)
            f_metrics = pool.submit(self.ch.get_scene_metrics, repos, force_refresh)
            f_roads = pool.submit(self.ch.get_shared_contributor_roads, repos, canonical_id, force_refresh)
            f_histories = {
                r: pool.submit(self.ch.get_repo_monthly_history, r, force_refresh)
                for r in repos
            }
            platform_res = f_platform.result()
            metrics_res = f_metrics.result()
            roads_res = f_roads.result()
            platform_rows = platform_res["data"]
            monthly_totals: dict[str, list[dict[str, Any]]] = {}
            month_set: set[str] = set()
            for r, fut in f_histories.items():
                rows = enrich_history_with_share(fut.result().get("data") or [], platform_rows)
                compact = [
                    {
                        "month": str(row["month"])[:10],
                        "events": int(row.get("events", 0)),
                        "stars": int(row.get("stars", 0)),
                        "prs": int(row.get("prs", 0)),
                        "actors": int(row.get("actors", 0)),
                        "share_ppm": float(row.get("share_ppm", 0.0)),
                    }
                    for row in rows
                ]
                monthly_totals[r] = compact
                for row in compact:
                    month_set.add(row["month"])
            timeline_months = sorted(month_set)

        metrics_by_repo = {row["repo_name"]: row for row in metrics_res["data"]}
        props = _compute_proportions(metrics_res["data"])

        entities_out: list[dict[str, Any]] = []
        for idx, ent in enumerate(spec["entities"]):
            repo = ent["repo_name"]
            m = metrics_by_repo.get(repo, {"repo_name": repo, "total_events": 0})
            p = props.get(
                repo,
                {"height_scale": 1.0, "activity_score": 50, "pulse_duration_s": 2.4, "growth_tier": "steady", "growth_pct": 0.0},
            )
            landmark_id = ent.get(f"landmark_id_{theme_key}")
            lm = self.espresso.get_landmark(
                theme=theme_key,
                slot=ent["landmark_slot"],
                instance_prefix=f"{canonical_id}_{theme_key}_e{idx}",
                generate_if_missing=False,
                landmark_id=landmark_id,
            )
            iso_pos = ent.get("position_override") or ISO_SLOTS[ent["iso_slot"] % len(ISO_SLOTS)]
            entities_out.append(
                {
                    **ent,
                    "position": iso_pos,
                    "metrics": m,
                    "visual": p,
                    "landmark": lm,
                }
            )

        # Normalize road weights for visual thickness
        roads_raw = roads_res["data"]
        max_shared = max((int(r["shared_contributors"]) for r in roads_raw), default=1)
        roads_out = [
            {
                **r,
                "weight": round(0.2 + 0.8 * (int(r["shared_contributors"]) / max(max_shared, 1)), 3),
            }
            for r in roads_raw
        ]

        queries = [
            {
                "scene_id": spec["id"],
                "label": f"Scene Metrics · {spec['title']}",
                "sql": metrics_res["sql"],
                "elapsed_ms": metrics_res["elapsed_ms"],
                "server_ms": metrics_res.get("server_ms", 0.0),
                "rows_read": metrics_res.get("rows_read", 0),
                "source": metrics_res["source"],
                "rows": len(metrics_res["data"]),
            },
            {
                "scene_id": spec["id"],
                "label": f"Shared-Contributor Roads · {spec['title']}",
                "sql": roads_res["sql"],
                "elapsed_ms": roads_res["elapsed_ms"],
                "server_ms": roads_res.get("server_ms", 0.0),
                "rows_read": roads_res.get("rows_read", 0),
                "source": roads_res["source"],
                "rows": len(roads_out),
            },
            {
                "scene_id": spec["id"],
                "label": "Platform Baseline · all of GitHub, per month",
                "sql": platform_res["sql"],
                "elapsed_ms": platform_res["elapsed_ms"],
                "server_ms": platform_res.get("server_ms", 0.0),
                "rows_read": platform_res.get("rows_read", 0),
                "source": platform_res["source"],
                "rows": len(platform_rows),
            },
        ]

        return {
            "scene": {
                "id": spec["id"],
                "title": spec["title"],
                "subtitle": spec["subtitle"],
                "level": spec["level"],
                "parent_scene": spec["parent_scene"],
                "parent_repo": spec["parent_repo"],
                "breadcrumbs": spec["breadcrumbs"],
                "window_label": WINDOW_LABEL,
                "window": window_labels(),
                "platform_growth_pct": round(
                    float(next(iter(metrics_by_repo.values()), {}).get("platform_growth", 0.0)) * 100.0, 1
                ),
            },
            "theme": THEMES[theme_key],
            "entities": entities_out,
            "roads": roads_out,
            "monthly_totals": monthly_totals,
            "timeline_months": timeline_months,
            "platform": self._platform_summary(platform_rows),
            "queries": queries,
            "summary": {
                "total_events": sum(int(e["metrics"].get("total_events", 0)) for e in entities_out),
                "total_stars": sum(int(e["metrics"].get("stars", 0)) for e in entities_out),
                "total_prs": sum(int(e["metrics"].get("prs", 0)) for e in entities_out),
                "road_count": len(roads_out),
                "photo_landmarks": sum(1 for e in entities_out if e["landmark"].get("has_photo")),
                "window_label": WINDOW_LABEL,
            },
        }

    @staticmethod
    def _platform_summary(platform_rows: list[dict[str, Any]]) -> dict[str, Any]:
        verdict = assess_months(platform_rows) if platform_rows else {}
        in_window = [m for m in sorted(verdict) if HISTORY_START_DATE[:7] <= m <= DATASET_END_DATE[:7]]
        return {
            "window": {
                "history_start": HISTORY_START_DATE,
                "end": DATASET_END_DATE,
                "recent_start": RECENT_90D_START,
                "prior_start": PRIOR_90D_START,
                "year_start": WINDOW_365D_START,
            },
            "monthly": [
                {"month": str(r["month"])[:10], "events": int(r["total"]), "complete": verdict.get(str(r["month"])[:7], {}).get("complete", False)}
                for r in platform_rows
                if str(r["month"])[:7] <= DATASET_END_DATE[:7]
            ],
            "months_complete_in_window": all(verdict[m]["complete"] for m in in_window) if in_window else None,
            "note": (
                "The ClickHouse playground copy of github.events thins out after early 2025 and is still being "
                "backfilled, so raw event counts fall for almost every repo. Growth is therefore shown as the change "
                "in a repo's share of platform-wide activity (stars, PRs, issues, forks, releases); raw counts are "
                "kept for reference."
            ),
        }

    def get_entity_history(self, repo_name: str, force_refresh: bool = False) -> dict[str, Any]:
        canonical = validate_repo_name(repo_name)
        res = self.ch.get_repo_monthly_history(canonical, force_refresh=force_refresh)
        platform_rows = self.ch.get_platform_baseline()["data"]
        return {
            "repo_name": canonical,
            "history": enrich_history_with_share(res["data"], platform_rows),
            "query": {
                "scene_id": canonical,
                "label": f"Monthly History · {canonical}",
                "sql": res["sql"],
                "elapsed_ms": res["elapsed_ms"],
                "server_ms": res.get("server_ms", 0.0),
                "rows_read": res.get("rows_read", 0),
                "source": res["source"],
                "rows": len(res["data"]),
            },
        }

    def inspect_custom_repo(
        self,
        repo_name: str,
        scene_id: str = "ai-ecosystem",
        theme: str = "city",
        existing_repos: list[str] | None = None,
        slot_index: int = 6,
    ) -> dict[str, Any]:
        requested = validate_repo_name(repo_name)
        # Scene repos match case-insensitively for free; anything else is resolved against ClickHouse.
        canonical = next((r for r in all_unique_repos() if r.lower() == requested.lower()), None)
        if canonical is None:
            canonical = self.ch.resolve_repo_name(requested)
        if canonical is None:
            raise RepoNotFoundError(
                f"No GitHub activity found for {requested} between {WINDOW_365D_START[:7]} and "
                f"{DATASET_END_DATE[:7]}. Check the owner/repo spelling, or the repo may be too new or too quiet."
            )
        theme_key = theme if theme in THEMES else "city"
        canonical_scene = resolve_scene_id(scene_id)
        spec = get_scene_spec(canonical_scene)
        scene_repos = [e["repo_name"] for e in spec["entities"]]
        peers: list[str] = []
        for r in (existing_repos if existing_repos else scene_repos):
            try:
                peers.append(validate_repo_name(str(r)))
            except ValueError:
                continue  # ignore junk from the client rather than failing the add
        peer_repos = list(dict.fromkeys(peers))[:MAX_EXISTING_REPOS]
        all_repos = list(dict.fromkeys([*peer_repos, canonical]))

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_metrics = pool.submit(self.ch.get_scene_metrics, [canonical], False)
            f_roads = pool.submit(self.ch.get_shared_contributor_roads, all_repos, None, False)
            m_res = f_metrics.result()
            r_res = f_roads.result()

        metrics_row = m_res["data"][0] if m_res["data"] else {"repo_name": canonical, "total_events": 0}
        if int(metrics_row.get("total_events", 0)) == 0 and m_res.get("source") != "fallback":
            raise RepoNotFoundError(
                f"{canonical} has 0 events between {WINDOW_365D_START[:7]} and {DATASET_END_DATE[:7]}."
            )
        meta = find_entity_meta(canonical)
        lm_slot = meta["landmark_slot"]
        iso_pos = ISO_SLOTS[slot_index % len(ISO_SLOTS)]
        lm = self.espresso.get_landmark(
            theme=theme_key,
            slot=lm_slot,
            instance_prefix=f"custom_{theme_key}_{re.sub(r'[^a-zA-Z0-9]', '_', canonical)}",
            generate_if_missing=False,
        )

        # Compute reasonable proportion against typical scene range
        lv = math.log10(max(int(metrics_row.get("total_events", 0)), 10) + 1)
        norm = max(0.0, min(1.0, (lv - 3.5) / 2.2))
        growth = float(metrics_row.get("relative_growth", metrics_row.get("growth_ratio", 0.0)))
        visual = {
            "raw_growth_pct": round(float(metrics_row.get("growth_ratio", 0.0)) * 100.0, 1),
            "platform_growth_pct": round(float(metrics_row.get("platform_growth", 0.0)) * 100.0, 1),
            "share_ppm": float(metrics_row.get("share_ppm", 0.0)),
            "height_scale": round(0.76 + norm * 0.46, 3),
            "activity_score": int(round(20 + norm * 80)),
            "pulse_duration_s": round(3.6 - norm * 2.4, 2),
            "growth_tier": _growth_tier(growth),
            "growth_pct": round(growth * 100.0, 1),
        }

        new_roads = [
            r for r in r_res["data"] if r["source"] == canonical or r["target"] == canonical
        ]
        max_shared = max((int(r["shared_contributors"]) for r in new_roads), default=1)
        roads_out = [
            {**r, "weight": round(0.25 + 0.75 * (int(r["shared_contributors"]) / max(max_shared, 1)), 3)}
            for r in new_roads
        ]

        return {
            "entity": {
                **meta,
                "repo_name": canonical,
                "is_custom": True,
                "position": iso_pos,
                "metrics": metrics_row,
                "visual": visual,
                "landmark": lm,
            },
            "roads": roads_out,
            "queries": [
                {
                    "scene_id": canonical_scene,
                    "label": f"Custom Repo Telemetry · {canonical}",
                    "sql": m_res["sql"],
                    "elapsed_ms": m_res["elapsed_ms"],
                    "server_ms": m_res.get("server_ms", 0.0),
                    "rows_read": m_res.get("rows_read", 0),
                    "source": m_res["source"],
                    "rows": len(m_res["data"]),
                },
                {
                    "scene_id": canonical_scene,
                    "label": f"Shared-Contributor Links · {canonical}",
                    "sql": r_res["sql"],
                    "elapsed_ms": r_res["elapsed_ms"],
                    "server_ms": r_res.get("server_ms", 0.0),
                    "rows_read": r_res.get("rows_read", 0),
                    "source": r_res["source"],
                    "rows": len(roads_out),
                },
            ],
        }

    def _require_known_repo(self, repo_name: str) -> dict[str, Any]:
        """Server-side metrics row for a repo; 404 if ClickHouse says it has no activity.

        Scene repos are always allowed. When ClickHouse is unreachable (source
        'fallback') we cannot verify, so we allow and rely on rate limits.
        """
        res = self.ch.get_scene_metrics([repo_name])
        row = res["data"][0] if res["data"] else {"repo_name": repo_name, "total_events": 0}
        known = repo_name.lower() in {r.lower() for r in all_unique_repos()}
        if not known and res.get("source") in ("clickhouse", "cache") and int(row.get("total_events", 0)) == 0:
            raise RepoNotFoundError(f"No GitHub activity found for {repo_name} in the dataset window.")
        return row

    def explain_with_tavily(self, body: dict[str, Any], admin: bool = False) -> dict[str, Any]:
        """Tavily briefing. Label, metrics and anchor months are all derived server-side;
        only repo_name (validated) is taken from the client. force_refresh needs admin."""
        repo_name = validate_repo_name(str(body.get("repo_name", "")))
        metrics = self._require_known_repo(repo_name)
        label = find_entity_meta(repo_name)["label"]
        force_refresh = bool(body.get("force_refresh", False)) and admin

        hist = self.ch.get_repo_monthly_history(repo_name).get("data") or []
        recent_hist = hist[-12:]
        peak_month = latest_month = None
        if recent_hist:
            peak_row = max(recent_hist, key=lambda r: int(r.get("events", 0)))
            peak_month = str(peak_row["month"])[:7]
            latest_month = str(recent_hist[-1]["month"])[:7]

        return self.tavily.explain_repo(
            repo_name=repo_name,
            label=label,
            metrics=metrics,
            peak_month=peak_month,
            latest_month=latest_month,
            force_refresh=force_refresh,
        )

    def generate_level3_visual(self, body: dict[str, Any], admin: bool = False) -> dict[str, Any]:
        """Espresso chart/flowchart. The prompt is built purely from the repo id plus
        server-fetched ClickHouse data; client label/metrics/roads are ignored."""
        repo_name = validate_repo_name(str(body.get("repo_name", "")))
        visual_type = "flowchart" if str(body.get("visual_type") or "chart").lower() == "flowchart" else "chart"
        force_refresh = bool(body.get("force_refresh", False)) and admin

        metrics = self._require_known_repo(repo_name)
        label = find_entity_meta(repo_name)["label"]
        hist_res = self.ch.get_repo_monthly_history(repo_name)

        roads: list[dict[str, Any]] = []
        try:
            spec = get_scene_spec(str(body.get("scene_id") or "ai-ecosystem"))
            repos = list(dict.fromkeys([*(e["repo_name"] for e in spec["entities"]), repo_name]))
            roads = self.ch.get_shared_contributor_roads(repos, scene_id=spec["id"])["data"]
        except KeyError:
            roads = []

        return self.espresso.generate_level3_visual(
            repo_name=repo_name,
            label=label,
            visual_type=visual_type,
            metrics=metrics,
            history=hist_res["data"],
            roads=roads,
            force_refresh=force_refresh,
        )

    def generate_landmark(self, body: dict[str, Any], admin: bool = False) -> dict[str, Any]:
        """Generate one of the fixed 12 landmark prompts. Unknown theme/slot/id just map
        onto that fixed set (never a client-built prompt); force_refresh needs admin."""
        theme = str(body.get("theme") or "city")
        if theme not in THEMES:
            theme = "city"
        try:
            slot = int(body.get("slot", 0))
        except (TypeError, ValueError):
            slot = 0
        landmark_id = str(body.get("landmark_id") or "")[:64] or None
        return self.espresso.get_landmark(
            theme=theme,
            slot=slot,
            generate_if_missing=True,
            force_refresh=bool(body.get("force_refresh", False)) and admin,
            landmark_id=landmark_id,
        )


def make_handler(app: DataWorldApp) -> type[BaseHTTPRequestHandler]:
    class DataWorldHandler(BaseHTTPRequestHandler):
        server_version = "DataWorldHybrid/1.0"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            if os.environ.get("DATAWORLD_QUIET") == "1":
                return
            sys.stderr.write(f"[DataWorld] {self.address_string()} - {format % args}\n")

        def _client_ip(self) -> str:
            # Behind Vercel the platform sets X-Forwarded-For; locally trust the socket only.
            if os.environ.get("VERCEL") or os.environ.get("DW_TRUST_PROXY") == "1":
                fwd = (self.headers.get("X-Forwarded-For") or self.headers.get("X-Real-IP") or "").split(",")[0].strip()
                if fwd:
                    return fwd[:64]
            return str(self.client_address[0]) if self.client_address else "local"

        def _begin_request(self) -> bool:
            """Populate per-request context; returns whether the caller is an admin."""
            ratelimit.request_ctx.ip = self._client_ip()
            admin = ratelimit.is_admin_token(self.headers.get("X-Admin-Token"))
            ratelimit.request_ctx.admin = admin
            return admin

        def _handle_error(self, exc: Exception) -> None:
            if isinstance(exc, ratelimit.RateLimitError):
                raw = json.dumps({"error": str(exc), "code": "rate_limited", "retry_after": exc.retry_after}).encode("utf-8")
                self.send_response(HTTPStatus.TOO_MANY_REQUESTS)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Retry-After", str(exc.retry_after))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
            elif isinstance(exc, RepoNotFoundError):
                self._send_json({"error": str(exc), "code": "repo_not_found"}, status=HTTPStatus.NOT_FOUND)
            elif isinstance(exc, (ConnectionError, TimeoutError)):
                self._send_json({"error": str(exc), "code": "upstream_unavailable"}, status=HTTPStatus.SERVICE_UNAVAILABLE)
            elif isinstance(exc, KeyError):
                self._send_json({"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
            elif isinstance(exc, ValueError):
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            else:
                traceback.print_exc()
                self._send_json({"error": "Internal error"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _site_url(self) -> str:
            """Absolute origin for og:/twitter: tags (SITE_URL env wins, else derived from the request)."""
            env = os.environ.get("SITE_URL", "").strip().rstrip("/")
            if env.startswith(("http://", "https://")):
                return env
            host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "localhost").split(",")[0].strip()
            host = re.sub(r"[^A-Za-z0-9.:\-\[\]]", "", host)[:100] or "localhost"
            proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip()
            if proto not in ("http", "https"):
                proto = "http" if host.startswith(("localhost", "127.", "[::1]")) else "https"
            return f"{proto}://{host}"

        def _send_index(self) -> None:
            html = (STATIC_DIR / "index.html").read_text(encoding="utf-8").replace("%%SITE_URL%%", self._site_url())
            data = html.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def _send_file(self, base_dir: Path, rel_path: str, max_age: int = 60) -> None:
            clean_rel = urllib.parse.unquote(rel_path).lstrip("/")
            candidate = (base_dir / clean_rel).resolve()
            base_resolved = base_dir.resolve()
            if not str(candidate).startswith(str(base_resolved)) or not candidate.is_file():
                self._send_json({"error": "File not found"}, status=HTTPStatus.NOT_FOUND)
                return
            ctype, _ = mimetypes.guess_type(str(candidate))
            if not ctype:
                ctype = "application/octet-stream"
            data = candidate.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", f"public, max-age={max_age}")
            self.end_headers()
            self.wfile.write(data)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0:
                return {}
            if length > 2_000_000:
                raise ValueError("Request payload too large")
            raw = self.rfile.read(length).decode("utf-8")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("JSON body must be an object")
            return parsed

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            try:
                admin = self._begin_request()
                if path in ("/", "/index.html"):
                    self._send_index()
                    return

                if path == "/favicon.ico":
                    self._send_file(STATIC_DIR, "favicon.svg", max_age=86400)
                    return

                if path.startswith("/static/"):
                    self._send_file(STATIC_DIR, path[len("/static/") :], max_age=0)
                    return

                if path.startswith("/assets/"):
                    self._send_file(app.assets_dir, path[len("/assets/") :], max_age=3600)
                    return

                if path == "/api/health":
                    self._send_json(app.health())
                    return

                if path == "/api/scenes":
                    self._send_json(app.list_scenes())
                    return

                if path.startswith("/api/scene/"):
                    scene_id = urllib.parse.unquote(path[len("/api/scene/") :]).strip("/")
                    theme = (qs.get("theme") or ["city"])[0]
                    refresh = admin and (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
                    payload = app.build_scene_payload(scene_id=scene_id, theme=theme, force_refresh=refresh)
                    self._send_json(payload)
                    return

                m_hist = re.match(r"^/api/entity/([^/]+)/([^/]+)/history$", path)
                if m_hist:
                    owner = urllib.parse.unquote(m_hist.group(1))
                    repo = urllib.parse.unquote(m_hist.group(2))
                    refresh = admin and (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
                    if not app.is_scene_repo(f"{owner}/{repo}"):
                        ratelimit.check_heavy()
                    payload = app.get_entity_history(f"{owner}/{repo}", force_refresh=refresh)
                    self._send_json(payload)
                    return

                self._send_json({"error": f"Unknown route: {path}"}, status=HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._handle_error(exc)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            try:
                admin = self._begin_request()
                ratelimit.check_heavy()
                body = self._read_json_body()

                if path == "/api/entity/custom":
                    payload = app.inspect_custom_repo(
                        repo_name=str(body.get("repo_name", "")),
                        scene_id=str(body.get("scene_id") or "ai-ecosystem"),
                        theme=str(body.get("theme") or "city"),
                        existing_repos=body.get("existing_repos") if isinstance(body.get("existing_repos"), list) else None,
                        slot_index=int(body.get("slot_index", 6) or 6),
                    )
                    self._send_json(payload)
                    return

                if path == "/api/tavily/explain":
                    payload = app.explain_with_tavily(body, admin=admin)
                    self._send_json(payload)
                    return

                if path == "/api/espresso/visual":
                    payload = app.generate_level3_visual(body, admin=admin)
                    self._send_json(payload)
                    return

                if path == "/api/espresso/landmark":
                    payload = app.generate_landmark(body, admin=admin)
                    self._send_json(payload)
                    return

                self._send_json({"error": f"Unknown POST route: {path}"}, status=HTTPStatus.NOT_FOUND)
            except Exception as exc:
                self._handle_error(exc)

    return DataWorldHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8001,
    allow_network: bool = True,
    db_path: Path | str = DEFAULT_DB_PATH,
    assets_dir: Path | str = ASSETS_DIR,
) -> tuple[ThreadingHTTPServer, DataWorldApp]:
    app = DataWorldApp(db_path=db_path, assets_dir=assets_dir, allow_network=allow_network)
    handler = make_handler(app)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd, app


def main() -> int:
    load_dotenv()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8001"))
    httpd, app = create_server(host=host, port=port, allow_network=True)
    status = app.health()
    print(f"DataWorld Hybrid listening on http://{host}:{port}")
    print(
        f"  ClickHouse: {status['clickhouse_url']} (table: {status['table']})\n"
        f"  Landmarks cached: city={status['landmarks']['city']['cached']}/{status['landmarks']['city']['total']}, "
        f"medieval={status['landmarks']['medieval']['cached']}/{status['landmarks']['medieval']['total']}\n"
        f"  Keys loaded: Espresso={status['has_espresso_key']}, Tavily={status['has_tavily_key']}"
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down DataWorld Hybrid.")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
