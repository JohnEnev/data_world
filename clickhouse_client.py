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
# --- Analysis window -------------------------------------------------------------------
# The playground copy of github.events is still being (re)ingested and its platform-wide
# volume is shrinking and erratic after early 2026 (see FINDINGS.md / assess_months()).
# A month counts as COMPLETE only when every day is present AND the platform-wide volume
# is >= 60% of the median of the six preceding months. By that rule the last complete
# month is April 2026; May 2026 is at ~43% of trend and Jun-Aug 2026 are near empty.
DATASET_END_DATE = "2026-04-30"
WINDOW_365D_START = "2025-05-01"    # 12 complete months: May 2025 - Apr 2026
HISTORY_START_DATE = "2024-06-01"   # 23 complete months: Jun 2024 - Apr 2026
RECENT_90D_START = "2026-02-01"     # Feb-Apr 2026 (3 complete months)
PRIOR_90D_START = "2025-11-01"      # Nov 2025-Jan 2026 (3 complete months)
WINDOW_LABEL = "Feb–Apr 2026 vs Nov 2025–Jan 2026 · complete months · relative to all of GitHub"
COMPLETE_MONTH_MIN_RATIO = 0.60

# Platform baseline: each of these types fits under the playground's 1B-row read cap on its
# own (PushEvent does not, so it cannot be baselined platform-wide and is excluded from the
# share-of-activity metric; raw counts still include it).
BASELINE_EVENTS = ("WatchEvent", "PullRequestEvent", "IssuesEvent", "ForkEvent", "ReleaseEvent")
_BASELINE_KEYS = {
    "WatchEvent": "stars",
    "PullRequestEvent": "prs",
    "IssuesEvent": "issues",
    "ForkEvent": "forks",
    "ReleaseEvent": "releases",
}

# Automation accounts that should never count as "shared human contributors".
BOT_ACTOR_EXACT = (
    "dependabot", "github-actions", "renovate", "renovate-bot", "copilot", "copilot-swe-agent",
    "pre-commit-ci", "codecov", "codecov-commenter", "imgbot", "allcontributors", "mergify",
    "sonarcloud", "snyk-bot", "greenkeeper", "netlify", "vercel", "stale", "web-flow",
    "k8s-ci-robot", "openshift-ci", "openshift-merge-robot", "google-cla", "cla-assistant",
)
BOT_ACTOR_LIKE = ("%[bot]", "%-bot", "%\\_bot", "%-robot", "dependabot%", "github-actions%", "renovate%")


def bot_filter_sql(col: str = "actor_login") -> str:
    """SQL predicate that is TRUE for automation accounts."""
    exact = ", ".join(f"'{b}'" for b in BOT_ACTOR_EXACT)
    likes = " OR ".join(f"lower({col}) LIKE '{p}'" for p in BOT_ACTOR_LIKE)
    return f"(lower({col}) IN ({exact}) OR {likes})"


def is_bot_actor(login: str) -> bool:
    """Python mirror of bot_filter_sql (used by tests and fallback paths)."""
    low = login.lower()
    if low in BOT_ACTOR_EXACT:
        return True
    return (
        low.endswith("[bot]") or low.endswith("-bot") or low.endswith("_bot") or low.endswith("-robot")
        or low.startswith(("dependabot", "github-actions", "renovate"))
    )


def _month_key(iso: str) -> str:
    return str(iso)[:7]


def assess_months(platform_rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Mark each platform month complete/incomplete (full day coverage and >= 60% of the
    trailing six-month median volume). Months before 6 predecessors exist are judged on days only."""
    rows = sorted(platform_rows, key=lambda r: r["month"])
    out: dict[str, dict[str, Any]] = {}
    for i, r in enumerate(rows):
        prior = sorted(int(x["total"]) for x in rows[max(0, i - 6):i])
        median = prior[len(prior) // 2] if prior else 0
        ratio = (int(r["total"]) / median) if median else None
        y, m = int(r["month"][:4]), int(r["month"][5:7])
        dim = (30 if m in (4, 6, 9, 11) else 28 if m == 2 and y % 4 else 29 if m == 2 else 31)
        full_days = int(r.get("days", dim)) >= dim
        out[_month_key(r["month"])] = {
            "complete": bool(full_days and (ratio is None or ratio >= COMPLETE_MONTH_MIN_RATIO)),
            "ratio_vs_trailing_median": None if ratio is None else round(ratio, 3),
            "platform_events": int(r["total"]),
            "days": int(r.get("days", 0)),
        }
    return out


def last_complete_month(platform_rows: list[dict[str, Any]]) -> str | None:
    """Latest month that is complete AND not preceded by an incomplete one in the trailing run."""
    verdict = assess_months(platform_rows)
    last = None
    for month in sorted(verdict):
        if not verdict[month]["complete"]:
            break
        last = month
    return last


def platform_window_total(platform_rows: list[dict[str, Any]], start: str, end: str) -> int:
    s_key, e_key = _month_key(start), _month_key(end)
    return sum(int(r["total"]) for r in platform_rows if s_key <= _month_key(r["month"]) <= e_key)


_TYPE_FIELDS = tuple(_BASELINE_KEYS.values())  # stars, prs, issues, forks, releases


def _platform_sum(platform_rows: list[dict[str, Any]], start: str, end: str) -> dict[str, int]:
    s_key, e_key = _month_key(start), _month_key(end)
    out = {f: 0 for f in _TYPE_FIELDS}
    for r in platform_rows:
        if s_key <= _month_key(r["month"]) <= e_key:
            for f in _TYPE_FIELDS:
                out[f] += int(r.get(f, 0))
    return out


def reference_weights(platform_rows: list[dict[str, Any]]) -> dict[str, float]:
    """Fixed event-mix weights = each type's share of platform volume over the 12-month window."""
    year = _platform_sum(platform_rows, WINDOW_365D_START, DATASET_END_DATE)
    total = sum(year.values()) or 1
    return {f: year[f] / total for f in _TYPE_FIELDS}


def weighted_share_ppm(
    counts: dict[str, int], platform_totals: dict[str, int], weights: dict[str, float]
) -> float:
    """Share of GitHub activity in parts-per-million.

    Each event type is measured against the SAME type platform-wide (a repo's share of all
    GitHub stars, of all PRs, ...) and the five shares are combined with fixed reference
    weights. A fixed mix means a platform-wide shift between event types (e.g. issue volume
    rising while stars shrink) cannot masquerade as growth or decline of a single repo.
    """
    total = 0.0
    for f in _TYPE_FIELDS:
        p = platform_totals.get(f, 0)
        if p > 0:
            total += weights.get(f, 0.0) * int(counts.get(f, 0)) / p
    return total * 1e6


def relative_growth_fields(raw: dict[str, Any], platform_rows: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Platform-relative metrics for one repo. `raw` holds per-type counts for the 12m window
    (stars, prs, ...) and for the recent/prior windows (recent_stars, prior_prs, ...)."""
    if not platform_rows:
        return {}
    w = reference_weights(platform_rows)
    prior_end = _prev_month_end(RECENT_90D_START)
    p_year = _platform_sum(platform_rows, WINDOW_365D_START, DATASET_END_DATE)
    p_recent = _platform_sum(platform_rows, RECENT_90D_START, DATASET_END_DATE)
    p_prior = _platform_sum(platform_rows, PRIOR_90D_START, prior_end)
    year = {f: int(raw.get(f, 0)) for f in _TYPE_FIELDS}
    recent = {f: int(raw.get(f"recent_{f}", 0)) for f in _TYPE_FIELDS}
    prior = {f: int(raw.get(f"prior_{f}", 0)) for f in _TYPE_FIELDS}
    s_year = weighted_share_ppm(year, p_year, w)
    s_recent = weighted_share_ppm(recent, p_recent, w)
    s_prior = weighted_share_ppm(prior, p_prior, w)
    rel = (s_recent / s_prior - 1.0) if s_prior > 0 else 0.0
    plat_recent, plat_prior = sum(p_recent.values()), sum(p_prior.values())
    return {
        "share_ppm": round(s_year, 2),
        "share_ppm_recent": round(s_recent, 2),
        "share_ppm_prior": round(s_prior, 2),
        "relative_growth": round(rel, 3),
        "platform_growth": round(plat_recent / plat_prior - 1.0, 3) if plat_prior else 0.0,
        "base_events": sum(year.values()),
        "recent_base": sum(recent.values()),
        "prior_base": sum(prior.values()),
    }


def _prev_month_end(start_iso: str) -> str:
    y, m = int(start_iso[:4]), int(start_iso[5:7])
    m -= 1
    if m == 0:
        y, m = y - 1, 12
    return f"{y:04d}-{m:02d}-28"


def enrich_history_with_share(rows: list[dict[str, Any]], platform_rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Attach per-month share of GitHub activity (ppm, fixed event-mix weights) to history rows."""
    if not platform_rows:
        return [{**r, "share_ppm": 0.0} for r in rows]
    w = reference_weights(platform_rows)
    plat = {_month_key(r["month"]): {f: int(r.get(f, 0)) for f in _TYPE_FIELDS} for r in platform_rows}
    out = []
    for r in rows:
        pm = plat.get(_month_key(r["month"]))
        share = weighted_share_ppm({f: int(r.get(f, 0)) for f in _TYPE_FIELDS}, pm, w) if pm else 0.0
        out.append({**r, "share_ppm": round(share, 2)})
    return out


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
    """Deterministic monthly curve from 2024-06 to 2026-04 (23 complete months) scaled from fallback snapshot."""
    total_12m = max(int(metrics.get("total_events", 12000)), 1200)
    stars_12m = max(int(metrics.get("stars", 1200)), 100)
    prs_12m = max(int(metrics.get("prs", 2400)), 200)
    actors_12m = max(int(metrics.get("unique_actors", 1800)), 150)
    growth = float(metrics.get("growth_ratio", 0.08))

    seed = int(hashlib.md5(repo_name.encode("utf-8")).hexdigest()[:8], 16)
    months: list[str] = []
    for yr in range(2024, 2027):
        start_m = 6 if yr == 2024 else 1
        end_m = 4 if yr == 2026 else 12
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
                "forks": max(1, int(ev * 0.03)),
                "releases": 1 if idx % 6 == 0 else 0,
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

    def _execute(self, sql: str, timeout: int = 25) -> tuple[list[dict[str, Any]], float, float, int]:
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
        # Per-type counts inside the recent / prior windows (inputs to the platform-relative growth)
        window_cols = ",\n".join(
            f"    countIf(event_type = '{ev}' AND created_at >= '{RECENT_90D_START}') AS recent_{col},\n"
            f"    countIf(event_type = '{ev}' AND created_at >= '{PRIOR_90D_START}' "
            f"AND created_at < '{RECENT_90D_START}') AS prior_{col}"
            for ev, col in _BASELINE_KEYS.items()
        )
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
            f"    uniqExactIf(actor_login, NOT {bot_filter_sql()}) AS unique_actors,\n"
            f"    countIf(created_at >= '{RECENT_90D_START}') AS recent_90d,\n"
            f"    countIf(created_at >= '{PRIOR_90D_START}' AND created_at < '{RECENT_90D_START}') AS prior_90d,\n"
            f"{window_cols}\n"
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
        n = len(expanded)
        max_pairs = max(1, n * (n - 1) // 2)  # one row per repo pair: never drop a road
        return (
            f"WITH active AS (\n"
            f"    SELECT {norm_expr} AS canonical_repo, actor_login, count() AS n\n"
            f"    FROM github.events\n"
            f"    WHERE event_type IN ({_sql_in_list(ACTIVE_ROAD_EVENTS)})\n"
            f"      AND repo_name IN ({_sql_in_list(expanded)})\n"
            f"      AND created_at >= '{WINDOW_365D_START}'\n"
            f"      AND created_at <= '{DATASET_END_DATE} 23:59:59'\n"
            f"      AND NOT {bot_filter_sql()}\n"
            f"    GROUP BY canonical_repo, actor_login\n"
            f")\n"
            f"SELECT\n"
            f"    a.canonical_repo AS source,\n"
            f"    b.canonical_repo AS target,\n"
            f"    count() AS shared_contributors,\n"
            f"    arraySlice(arrayMap(t -> t.1, arraySort(t -> -t.2, groupArray((a.actor_login, a.n + b.n)))), 1, 5) AS top_actors\n"
            f"FROM active a\n"
            f"INNER JOIN active b ON a.actor_login = b.actor_login AND a.canonical_repo < b.canonical_repo\n"
            f"GROUP BY source, target\n"
            f"ORDER BY shared_contributors DESC\n"
            f"LIMIT {max_pairs}"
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
            f"    countIf(event_type = 'ForkEvent') AS forks,\n"
            f"    countIf(event_type = 'ReleaseEvent') AS releases,\n"
            f"    uniqExactIf(actor_login, NOT {bot_filter_sql()}) AS actors\n"
            f"FROM github.events\n"
            f"WHERE event_type IN ({_sql_in_list(CORE_EVENTS)})\n"
            f"  AND repo_name IN ({_sql_in_list(expanded)})\n"
            f"  AND created_at >= '{HISTORY_START_DATE}'\n"
            f"  AND created_at <= '{DATASET_END_DATE} 23:59:59'\n"
            f"GROUP BY month\n"
            f"ORDER BY month ASC"
        )

    def build_platform_sql(self, event_type: str) -> str:
        return (
            f"SELECT\n"
            f"    toString(toStartOfMonth(created_at)) AS month,\n"
            f"    count() AS events,\n"
            f"    uniqExact(toDate(created_at)) AS days\n"
            f"FROM github.events\n"
            f"WHERE event_type = '{event_type}'\n"
            f"  AND created_at >= '{HISTORY_START_DATE}'\n"
            f"GROUP BY month\n"
            f"ORDER BY month ASC"
        )

    def get_platform_baseline(self, force_refresh: bool = False) -> dict[str, Any]:
        """Platform-wide monthly totals for BASELINE_EVENTS (one query per type so each stays
        under the playground's 1B-row cap; a combined scan would be silently truncated)."""
        cache_key = _hash_key("v1_platform_monthly", [HISTORY_START_DATE, *BASELINE_EVENTS])
        sql = "\n-- one query per event type (each < 1B rows):\n".join(self.build_platform_sql(t) for t in BASELINE_EVENTS)
        if not force_refresh:
            cached = self.cache.get_clickhouse(cache_key)
            if cached:
                return {"data": cached["data"], "sql": cached["sql"], "elapsed_ms": cached["elapsed_ms"],
                        "server_ms": cached["server_ms"], "rows_read": cached["rows_read"], "source": "cache"}
        try:
            from concurrent.futures import ThreadPoolExecutor

            t0 = time.monotonic()
            with ThreadPoolExecutor(max_workers=len(BASELINE_EVENTS)) as pool:
                futs = {t: pool.submit(self._execute, self.build_platform_sql(t), 50) for t in BASELINE_EVENTS}
                results = {t: f.result() for t, f in futs.items()}
            months: dict[str, dict[str, Any]] = {}
            server_ms = 0.0
            rows_read = 0
            for etype, (rows, _e, s_ms, r_read) in results.items():
                server_ms += s_ms
                rows_read += r_read
                if r_read >= 990_000_000:
                    raise RuntimeError(f"platform baseline for {etype} hit the 1B-row read cap (truncated)")
                for r in rows:
                    key = str(r["month"])[:10]
                    rec = months.setdefault(key, {"month": key, "total": 0, "days": 0,
                                                  **{v: 0 for v in _BASELINE_KEYS.values()}})
                    rec[_BASELINE_KEYS[etype]] = int(r["events"])
                    rec["total"] += int(r["events"])
                    rec["days"] = max(rec["days"], int(r["days"]))
            data = [months[k] for k in sorted(months)]
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
            self.cache.set_clickhouse(cache_key, data, sql, elapsed_ms, server_ms=server_ms, rows_read=rows_read)
            return {"data": data, "sql": sql, "elapsed_ms": elapsed_ms, "server_ms": round(server_ms, 1),
                    "rows_read": rows_read, "source": "clickhouse"}
        except Exception as exc:
            snap = self._fallback.get("platform") or []
            return {"data": list(snap), "sql": sql, "elapsed_ms": 0.3, "server_ms": 0.0, "rows_read": 0,
                    "source": "fallback", "error": str(exc)}

    def _normalize_metrics_row(self, raw: dict[str, Any], platform: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        total = int(raw.get("total_events", 0))
        recent = int(raw.get("recent_90d", 0))
        prior = int(raw.get("prior_90d", 0))
        growth = round((recent - prior) / max(prior, 1), 3) if (recent or prior) else 0.0
        out = {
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
            # Raw growth: NOT adjusted for the shrinking platform copy. Prefer relative_growth.
            "growth_ratio": float(raw.get("growth_ratio", growth)),
        }
        rel = relative_growth_fields(raw, platform)
        if rel:
            out.update(rel)
        else:  # fallback snapshot rows already carry the precomputed relative fields
            for k in ("base_events", "recent_base", "prior_base", "share_ppm", "share_ppm_recent",
                      "share_ppm_prior", "relative_growth", "platform_growth"):
                if k in raw:
                    out[k] = raw[k]
        return out

    def get_scene_metrics(self, repos: list[str], force_refresh: bool = False) -> dict[str, Any]:
        clean_repos = [validate_repo_name(r) for r in repos]
        sql = self.build_scene_metrics_sql(clean_repos)
        cache_key = _hash_key("v4_scene_metrics", [DATASET_END_DATE, RECENT_90D_START, *sorted(clean_repos)])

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
            platform = self.get_platform_baseline(force_refresh=force_refresh)["data"]
            rows, elapsed_ms, server_ms, rows_read = self._execute(sql)
            by_repo = {}
            for r in rows:
                norm_row = self._normalize_metrics_row(r, platform)
                by_repo[norm_row["repo_name"]] = norm_row
            # Ensure every requested repo has an entry
            for r in clean_repos:
                if r not in by_repo:
                    by_repo[r] = self._normalize_metrics_row({"repo_name": r}, platform)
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
        cache_key = _hash_key("v4_shared_roads", [DATASET_END_DATE, *sorted(clean_repos)])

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
        cache_key = _hash_key("v5_monthly_history", [HISTORY_START_DATE, DATASET_END_DATE, canonical])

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
                    "forks": int(r.get("forks", 0)),
                    "releases": int(r.get("releases", 0)),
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

    def resolve_repo_name(self, repo_name: str) -> str | None:
        """Return the spelling of `repo_name` that actually has events in the window.

        github.events names are case-sensitive, so 'Anthropics/Claude-Code' matches nothing.
        On an exact miss we look the repo up case-insensitively (WatchEvent alone is ~558M rows,
        under the playground's 1B-row cap) and pick the most active spelling.
        Returns None when no spelling has any activity in the window.
        """
        canonical = validate_repo_name(repo_name)
        exact = self.get_scene_metrics([canonical])
        if exact["source"] == "fallback":
            return canonical  # cannot verify offline; do not block
        if exact["data"] and int(exact["data"][0].get("total_events", 0)) > 0:
            return canonical

        key = _hash_key("v1_resolve_repo", [DATASET_END_DATE, canonical.lower()])
        cached = self.cache.get_clickhouse(key)
        if cached is not None:
            return cached["data"][0] if cached["data"] else None
        safe = canonical.lower().replace("\\", "").replace("'", "")
        sql = (
            "SELECT repo_name, count() AS c FROM github.events\n"
            f"WHERE event_type = 'WatchEvent' AND lower(repo_name) = '{safe}'\n"
            f"  AND created_at >= '{WINDOW_365D_START}' AND created_at <= '{DATASET_END_DATE} 23:59:59'\n"
            "GROUP BY repo_name ORDER BY c DESC LIMIT 5"
        )
        try:
            rows, elapsed_ms, server_ms, rows_read = self._execute(sql, timeout=25)
        except Exception as exc:
            # Never report a transient upstream failure as "0 events" - ask the user to retry.
            raise ConnectionError("ClickHouse lookup failed or timed out; please try again in a moment.") from exc
        best = str(rows[0]["repo_name"]) if rows else None
        if best and not VALID_REPO_RE.match(best):
            best = None
        self.cache.set_clickhouse(key, [best] if best else [], sql, elapsed_ms, server_ms=server_ms, rows_read=rows_read)
        return best
