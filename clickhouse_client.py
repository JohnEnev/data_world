"""
ClickHouse client for querying 11.2B-row `github.events` with primary-index
optimizations, SQLite caching, and offline fallback snapshot support.
Uses Python stdlib only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from cache_store import CacheStore, load_dotenv
from scenes import REPO_ALIASES, load_fallback_snapshot

VALID_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}/[A-Za-z0-9_.-]{1,100}$")
CORE_EVENTS = ("WatchEvent", "PullRequestEvent", "PushEvent", "IssuesEvent", "ForkEvent", "ReleaseEvent")
# Human collaborative PRs & issues (avoids scanning massive CI PushEvent volume on ClickHouse/ClickHouse)
ACTIVE_ROAD_EVENTS = ("PullRequestEvent", "IssuesEvent")
# Complete monthly window in ClickHouse Playground github.events (Jul-Sep 2026 have partial ingestion)
DATASET_END_DATE = "2026-05-31"
WINDOW_365D_START = "2025-06-01"
HISTORY_START_DATE = "2024-06-01"  # 24 complete months (Jun 2024 - May 2026) for fast ClickHouse scans
RECENT_90D_START = "2026-03-01"    # Mar-May 2026 (3 complete months)
PRIOR_90D_START = "2025-12-01"     # Dec 2025-Feb 2026 (3 complete months)
WINDOW_LABEL = "Mar–May 2026 vs Dec–Feb 2026 · complete months"


def validate_repo_name(repo_name: str) -> str:
    cleaned = repo_name.strip().strip("/")
    if cleaned.startswith("https://github.com/"):
        cleaned = cleaned[len("https://github.com/") :].strip("/")
    elif cleaned.startswith("http://github.com/"):
        cleaned = cleaned[len("http://github.com/") :].strip("/")
    parts = cleaned.split("/")
    if len(parts) >= 2:
        cleaned = f"{parts[0]}/{parts[1]}"
    if not VALID_REPO_RE.match(cleaned):
        raise ValueError(f"Invalid GitHub repository name: {repo_name!r}. Expected format 'owner/repo'.")
    return cleaned


def _expand_repo_aliases(repos: list[str]) -> tuple[list[str], str]:
    """Expand repos with known ClickHouse org migrations (e.g. llama.cpp) and return SQL normalization expr."""
    expanded: list[str] = []
    alias_pairs: list[tuple[str, str]] = []
    for r in repos:
        canonical = validate_repo_name(r)
        aliases = REPO_ALIASES.get(canonical, [canonical])
        for a in aliases:
            if a not in expanded:
                expanded.append(a)
            if a != canonical:
                alias_pairs.append((a, canonical))

    expr = "repo_name"
    for old_name, canonical in alias_pairs:
        expr = f"if({expr} = '{old_name}', '{canonical}', {expr})"
    return expanded, expr


def _sql_in_list(values: list[str] | tuple[str, ...]) -> str:
    quoted = [f"'{v}'" for v in values]
    return ", ".join(quoted)


def _hash_key(prefix: str, parts: list[str]) -> str:
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"{prefix}:{digest}"


def _build_synthetic_history(repo_name: str, metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """Deterministic monthly curve from 2024-06 to 2026-05 (24 complete months) scaled from fallback snapshot."""
    total_12m = max(int(metrics.get("total_events", 12000)), 1200)
    stars_12m = max(int(metrics.get("stars", 1200)), 100)
    prs_12m = max(int(metrics.get("prs", 2400)), 200)
    actors_12m = max(int(metrics.get("unique_actors", 1800)), 150)
    growth = float(metrics.get("growth_ratio", 0.08))

    seed = int(hashlib.md5(repo_name.encode("utf-8")).hexdigest()[:8], 16)
    months: list[str] = []
    for yr in range(2024, 2027):
        start_m = 6 if yr == 2024 else 1
        end_m = 5 if yr == 2026 else 12
        for mo in range(start_m, end_m + 1):
            months.append(f"{yr:04d}-{mo:02d}-01")

    base_monthly = total_12m / 12.0
    star_ratio = stars_12m / max(total_12m, 1)
    pr_ratio = prs_12m / max(total_12m, 1)
    actor_ratio = actors_12m / max(total_12m, 1)

    rows: list[dict[str, Any]] = []
    n = len(months)
    for idx, m in enumerate(months):
        progress = idx / max(n - 1, 1)
        # Apply repo-specific trend + realistic release spikes
        slope = 0.45 + 0.55 * progress if growth >= 0 else 1.25 - 0.35 * progress
        if growth > 0.25:
            slope = 0.18 + 0.95 * (progress ** 1.45)
        wave = 1.0 + 0.14 * math.sin((idx + (seed % 7)) * 0.72)
        spike = 1.28 if (idx + (seed % 5)) % 9 == 0 else 1.0
        ev = max(25, int(base_monthly * slope * wave * spike))
        rows.append(
            {
                "month": m,
                "events": ev,
                "stars": max(5, int(ev * star_ratio * (1.0 + 0.15 * math.cos(idx * 0.6)))),
                "prs": max(5, int(ev * pr_ratio)),
                "actors": max(10, int(ev * min(0.75, actor_ratio * 1.65))),
            }
        )
    return rows


class ClickHouseClient:
    def __init__(self, cache: CacheStore | None = None, allow_network: bool = True) -> None:
        load_dotenv()
        self.url = os.environ.get("CLICKHOUSE_URL", "").strip() or "https://sql-clickhouse.clickhouse.com"
        self.user = os.environ.get("CLICKHOUSE_USER", "").strip() or "demo"
        self.password = os.environ.get("CLICKHOUSE_PASSWORD", "").strip()
        self.database = os.environ.get("CLICKHOUSE_DATABASE", "").strip() or "default"
        self.cache = cache or CacheStore()
        self.allow_network = allow_network
        self._fallback = load_fallback_snapshot()

    def _execute(self, sql: str, timeout: int = 35) -> tuple[list[dict[str, Any]], float, float, int]:
        if not self.allow_network:
            raise RuntimeError("Network queries disabled for ClickHouseClient")
        params = urllib.parse.urlencode({"database": self.database, "default_format": "JSON"})
        full_url = f"{self.url.rstrip('/')}/?{params}"
        headers = {"Content-Type": "text/plain; charset=utf-8"}
        if self.user:
            token = base64.b64encode(f"{self.user}:{self.password}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {token}"

        req = urllib.request.Request(full_url, data=sql.encode("utf-8"), headers=headers, method="POST")
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
        stats = payload.get("statistics") or {}
        server_ms = round(float(stats.get("elapsed", 0.0)) * 1000.0, 1)
        rows_read = int(stats.get("rows_read", 0))
        return payload.get("data", []), elapsed_ms, server_ms, rows_read

    def build_scene_metrics_sql(self, repos: list[str]) -> str:
        expanded, norm_expr = _expand_repo_aliases(repos)
        return (
            f"SELECT\n"
            f"    {norm_expr} AS canonical_repo,\n"
            f"    count() AS total_events,\n"
            f"    countIf(event_type = 'WatchEvent') AS stars,\n"
            f"    countIf(event_type = 'PullRequestEvent') AS prs,\n"
            f"    countIf(event_type = 'PushEvent') AS pushes,\n"
            f"    countIf(event_type = 'IssuesEvent') AS issues,\n"
            f"    countIf(event_type = 'ForkEvent') AS forks,\n"
            f"    countIf(event_type = 'ReleaseEvent') AS releases,\n"
            f"    uniqExact(actor_login) AS unique_actors,\n"
            f"    countIf(created_at >= '{RECENT_90D_START}') AS recent_90d,\n"
            f"    countIf(created_at >= '{PRIOR_90D_START}' AND created_at < '{RECENT_90D_START}') AS prior_90d\n"
            f"FROM github.events\n"
            f"WHERE event_type IN ({_sql_in_list(CORE_EVENTS)})\n"
            f"  AND repo_name IN ({_sql_in_list(expanded)})\n"
            f"  AND created_at >= '{WINDOW_365D_START}'\n"
            f"  AND created_at <= '{DATASET_END_DATE} 23:59:59'\n"
            f"GROUP BY canonical_repo\n"
            f"ORDER BY total_events DESC"
        )

    def build_shared_roads_sql(self, repos: list[str]) -> str:
        expanded, norm_expr = _expand_repo_aliases(repos)
        return (
            f"WITH active AS (\n"
            f"    SELECT DISTINCT {norm_expr} AS canonical_repo, actor_login\n"
            f"    FROM github.events\n"
            f"    WHERE event_type IN ({_sql_in_list(ACTIVE_ROAD_EVENTS)})\n"
            f"      AND repo_name IN ({_sql_in_list(expanded)})\n"
            f"      AND created_at >= '{WINDOW_365D_START}'\n"
            f"      AND created_at <= '{DATASET_END_DATE} 23:59:59'\n"
            f"      AND actor_login NOT LIKE '%[bot]'\n"
            f")\n"
            f"SELECT\n"
            f"    a.canonical_repo AS source,\n"
            f"    b.canonical_repo AS target,\n"
            f"    count() AS shared_contributors,\n"
            f"    arraySlice(groupArray(a.actor_login), 1, 5) AS top_actors\n"
            f"FROM active a\n"
            f"INNER JOIN active b ON a.actor_login = b.actor_login AND a.canonical_repo < b.canonical_repo\n"
            f"GROUP BY source, target\n"
            f"ORDER BY shared_contributors DESC\n"
            f"LIMIT 20"
        )

    def build_monthly_history_sql(self, repo_name: str) -> str:
        canonical = validate_repo_name(repo_name)
        expanded, _ = _expand_repo_aliases([canonical])
        return (
            f"SELECT\n"
            f"    toString(toStartOfMonth(created_at)) AS month,\n"
            f"    count() AS events,\n"
            f"    countIf(event_type = 'WatchEvent') AS stars,\n"
            f"    countIf(event_type = 'PullRequestEvent') AS prs,\n"
            f"    countIf(event_type = 'PushEvent') AS pushes,\n"
            f"    countIf(event_type = 'IssuesEvent') AS issues,\n"
            f"    uniqExact(actor_login) AS actors\n"
            f"FROM github.events\n"
            f"WHERE event_type IN ({_sql_in_list(CORE_EVENTS)})\n"
            f"  AND repo_name IN ({_sql_in_list(expanded)})\n"
            f"  AND created_at >= '{HISTORY_START_DATE}'\n"
            f"  AND created_at <= '{DATASET_END_DATE} 23:59:59'\n"
            f"GROUP BY month\n"
            f"ORDER BY month ASC"
        )

    def _normalize_metrics_row(self, raw: dict[str, Any]) -> dict[str, Any]:
        total = int(raw.get("total_events", 0))
        recent = int(raw.get("recent_90d", 0))
        prior = int(raw.get("prior_90d", 0))
        growth = round((recent - prior) / max(prior, 1), 3) if (recent or prior) else 0.0
        return {
            "repo_name": str(raw.get("canonical_repo") or raw.get("repo_name", "")),
            "total_events": total,
            "stars": int(raw.get("stars", 0)),
            "prs": int(raw.get("prs", 0)),
            "pushes": int(raw.get("pushes", 0)),
            "issues": int(raw.get("issues", 0)),
            "forks": int(raw.get("forks", 0)),
            "releases": int(raw.get("releases", 0)),
            "unique_actors": int(raw.get("unique_actors", 0)),
            "recent_90d": recent,
            "prior_90d": prior,
            "growth_ratio": float(raw.get("growth_ratio", growth)),
        }

    def get_scene_metrics(self, repos: list[str], force_refresh: bool = False) -> dict[str, Any]:
        clean_repos = [validate_repo_name(r) for r in repos]
        sql = self.build_scene_metrics_sql(clean_repos)
        cache_key = _hash_key("v2_scene_metrics", [DATASET_END_DATE, *sorted(clean_repos)])

        if not force_refresh:
            cached = self.cache.get_clickhouse(cache_key)
            if cached:
                return {
                    "data": cached["data"],
                    "sql": cached["sql"],
                    "elapsed_ms": cached["elapsed_ms"],
                    "server_ms": cached["server_ms"],
                    "rows_read": cached["rows_read"],
                    "source": "cache",
                }

        try:
            rows, elapsed_ms, server_ms, rows_read = self._execute(sql)
            by_repo = {}
            for r in rows:
                norm_row = self._normalize_metrics_row(r)
                by_repo[norm_row["repo_name"]] = norm_row
            # Ensure every requested repo has an entry
            for r in clean_repos:
                if r not in by_repo:
                    by_repo[r] = self._normalize_metrics_row({"repo_name": r})
            ordered = [by_repo[r] for r in clean_repos]
            self.cache.set_clickhouse(
                cache_key, ordered, sql, elapsed_ms, server_ms=server_ms, rows_read=rows_read
            )
            return {
                "data": ordered,
                "sql": sql,
                "elapsed_ms": elapsed_ms,
                "server_ms": server_ms,
                "rows_read": rows_read,
                "source": "clickhouse",
            }
        except Exception as exc:
            # Graceful fallback snapshot
            fb_repos = self._fallback.get("repos", {})
            ordered = []
            for r in clean_repos:
                snap = fb_repos.get(r)
                if snap:
                    ordered.append(self._normalize_metrics_row({"repo_name": r, **snap}))
                else:
                    ordered.append(self._normalize_metrics_row({"repo_name": r}))
            return {
                "data": ordered,
                "sql": sql,
                "elapsed_ms": 0.4,
                "server_ms": 0.0,
                "rows_read": 0,
                "source": "fallback",
                "error": str(exc),
            }

    def get_shared_contributor_roads(
        self,
        repos: list[str],
        scene_id: str | None = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        clean_repos = [validate_repo_name(r) for r in repos]
        sql = self.build_shared_roads_sql(clean_repos)
        cache_key = _hash_key("v3_shared_roads", [DATASET_END_DATE, *sorted(clean_repos)])

        if not force_refresh:
            cached = self.cache.get_clickhouse(cache_key)
            if cached:
                return {
                    "data": cached["data"],
                    "sql": cached["sql"],
                    "elapsed_ms": cached["elapsed_ms"],
                    "server_ms": cached["server_ms"],
                    "rows_read": cached["rows_read"],
                    "source": "cache",
                }

        try:
            rows, elapsed_ms, server_ms, rows_read = self._execute(sql)
            normalized = [
                {
                    "source": str(r["source"]),
                    "target": str(r["target"]),
                    "shared_contributors": int(r["shared_contributors"]),
                    "top_actors": list(r.get("top_actors") or [])[:5],
                }
                for r in rows
                if int(r.get("shared_contributors", 0)) > 0
            ]
            self.cache.set_clickhouse(
                cache_key, normalized, sql, elapsed_ms, server_ms=server_ms, rows_read=rows_read
            )
            return {
                "data": normalized,
                "sql": sql,
                "elapsed_ms": elapsed_ms,
                "server_ms": server_ms,
                "rows_read": rows_read,
                "source": "clickhouse",
            }
        except Exception as exc:
            fb_roads = []
            if scene_id and scene_id in self._fallback.get("roads", {}):
                fb_roads = list(self._fallback["roads"][scene_id])
            else:
                # Filter any known fallback road connecting the requested repos
                repo_set = set(clean_repos)
                seen_pairs: set[tuple[str, str]] = set()
                for roads in self._fallback.get("roads", {}).values():
                    for edge in roads:
                        pair = tuple(sorted((edge["source"], edge["target"])))
                        if edge["source"] in repo_set and edge["target"] in repo_set and pair not in seen_pairs:
                            seen_pairs.add(pair)
                            fb_roads.append(edge)
            return {
                "data": fb_roads,
                "sql": sql,
                "elapsed_ms": 0.3,
                "server_ms": 0.0,
                "rows_read": 0,
                "source": "fallback",
                "error": str(exc),
            }

    def get_repo_monthly_history(self, repo_name: str, force_refresh: bool = False) -> dict[str, Any]:
        canonical = validate_repo_name(repo_name)
        sql = self.build_monthly_history_sql(canonical)
        cache_key = _hash_key("v3_monthly_history", [HISTORY_START_DATE, DATASET_END_DATE, canonical])

        if not force_refresh:
            cached = self.cache.get_clickhouse(cache_key)
            if cached:
                return {
                    "data": cached["data"],
                    "sql": cached["sql"],
                    "elapsed_ms": cached["elapsed_ms"],
                    "server_ms": cached["server_ms"],
                    "rows_read": cached["rows_read"],
                    "source": "cache",
                }

        try:
            rows, elapsed_ms, server_ms, rows_read = self._execute(sql)
            normalized = [
                {
                    "month": str(r["month"])[:10],
                    "events": int(r["events"]),
                    "stars": int(r["stars"]),
                    "prs": int(r["prs"]),
                    "pushes": int(r.get("pushes", 0)),
                    "issues": int(r.get("issues", 0)),
                    "actors": int(r["actors"]),
                }
                for r in rows
            ]
            self.cache.set_clickhouse(
                cache_key, normalized, sql, elapsed_ms, server_ms=server_ms, rows_read=rows_read
            )
            return {
                "data": normalized,
                "sql": sql,
                "elapsed_ms": elapsed_ms,
                "server_ms": server_ms,
                "rows_read": rows_read,
                "source": "clickhouse",
            }
        except Exception as exc:
            snap = self._fallback.get("repos", {}).get(canonical, {})
            fb_hist = _build_synthetic_history(canonical, snap)
            return {
                "data": fb_hist,
                "sql": sql,
                "elapsed_ms": 0.4,
                "server_ms": 0.0,
                "rows_read": 0,
                "source": "fallback",
                "error": str(exc),
            }
