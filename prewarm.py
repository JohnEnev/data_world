#!/usr/bin/env python3
"""
Prewarm script for DataWorld Hybrid.
1) Prewarms ClickHouse github.events snapshots (3 scenes + shared-contributor roads + monthly history).
2) Prewarms all 12 single-object isometric Espresso landmarks (6 city + 6 medieval) with photo=True,
   paced 1.5s apart to respect Espresso's 2 req/s rate limit.
3) Prewarms 2 sample Level-3 Espresso visuals (1 monthly trend chart + 1 contributor flowchart).

Run:
  python3 prewarm.py
  python3 prewarm.py --update-fallback   # Also saves real ClickHouse snapshot to fallback_data.json
  python3 prewarm.py --skip-espresso     # Only refresh ClickHouse cache
  python3 prewarm.py --force             # Regenerate even if cached
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone

from cache_store import CacheStore, load_dotenv
from clickhouse_client import ClickHouseClient
from espresso_client import EspressoClient
from landmarks import all_landmark_specs
from scenes import FALLBACK_DATA_PATH, SCENES, all_unique_repos


def prewarm_clickhouse(ch: ClickHouseClient, force: bool = False, update_fallback: bool = False) -> None:
    print("\n=== 1/3 Prewarming ClickHouse (github.events) ===")
    snapshot_repos: dict = {}
    snapshot_roads: dict = {}

    plat = ch.get_platform_baseline(force_refresh=force)
    print(f"  [platform] baseline -> {plat['source']} ({plat['elapsed_ms']} ms, {len(plat['data'])} months)")
    if plat["source"] == "fallback":
        print(f"    WARNING: platform baseline unavailable: {plat.get('error')}", file=sys.stderr)

    for scene_id, spec in SCENES.items():
        repos = [e["repo_name"] for e in spec["entities"]]
        m = ch.get_scene_metrics(repos, force_refresh=force)
        print(f"  [scene:{scene_id}] metrics -> {m['source']} ({m['elapsed_ms']} ms, {len(m['data'])} repos)")
        for row in m["data"]:
            snapshot_repos[row["repo_name"]] = {k: v for k, v in row.items() if k != "repo_name"}

        r = ch.get_shared_contributor_roads(repos, scene_id=scene_id, force_refresh=force)
        print(f"  [scene:{scene_id}] roads   -> {r['source']} ({r['elapsed_ms']} ms, {len(r['data'])} roads)")
        snapshot_roads[scene_id] = r["data"]

    repos_all = all_unique_repos()
    print(f"  Prewarming monthly history for {len(repos_all)} repos ...")
    for repo in repos_all:
        h = ch.get_repo_monthly_history(repo, force_refresh=force)
        print(f"    - {repo:28s} -> {h['source']:10s} ({h['elapsed_ms']:6.1f} ms, {len(h['data'])} months)")

    if update_fallback and snapshot_repos:
        fb = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "note": "Real ClickHouse github.events snapshot captured by prewarm.py",
            "repos": snapshot_repos,
            "roads": snapshot_roads,
            "platform": plat["data"],
        }
        FALLBACK_DATA_PATH.write_text(json.dumps(fb, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"  Updated fallback snapshot -> {FALLBACK_DATA_PATH}")


def prewarm_landmarks(espresso: EspressoClient, force: bool = False, delay_s: float = 1.5) -> None:
    specs = all_landmark_specs()
    print(f"\n=== 2/3 Prewarming {len(specs)} Espresso Landmarks (photo=true, paced {delay_s}s) ===")
    generated_count = 0
    for idx, spec in enumerate(specs, start=1):
        theme = spec["theme"]
        slot = spec["slot"]
        label = f"[{idx:02d}/{len(specs)}] {theme:8s} slot {slot} ({spec['id']})"
        if not force:
            existing = espresso.get_landmark(theme=theme, slot=slot, generate_if_missing=False)
            if not existing["is_fallback"]:
                sem = existing["semantic"]
                print(
                    f"  {label} -> CACHED | photo={existing['has_photo']} | "
                    f"parts={sum(sem['part_counts'].values())} | roles={sem['role_counts']}"
                )
                continue

        if generated_count > 0:
            time.sleep(delay_s)

        print(f"  {label} -> generating via Espresso ...")
        try:
            res = espresso.get_landmark(theme=theme, slot=slot, generate_if_missing=True, force_refresh=force)
            generated_count += 1
            sem = res["semantic"]
            print(
                f"    OK ({res['latency_ms']:.0f} ms) | photo={res['has_photo']} | "
                f"parts={sum(sem['part_counts'].values())} | glow={sem['role_counts'].get('glow', 0)} "
                f"accent={sem['role_counts'].get('accent', 0)}"
            )
        except Exception as exc:
            print(f"    ERROR: {exc}", file=sys.stderr)


def prewarm_level3_samples(ch: ClickHouseClient, espresso: EspressoClient, force: bool = False) -> None:
    print("\n=== 3/3 Prewarming 2 Sample Level-3 Espresso Visuals ===")
    samples = [
        ("vllm-project/vllm", "vLLM", "chart", "ai-ecosystem"),
        ("huggingface/transformers", "Hugging Face", "flowchart", "ai-ecosystem"),
    ]
    for idx, (repo, label, vtype, scene_id) in enumerate(samples):
        if idx > 0:
            time.sleep(1.5)
        spec = SCENES[scene_id]
        scene_repos = [e["repo_name"] for e in spec["entities"]]
        metrics = ch.get_scene_metrics([repo])["data"][0]
        history = ch.get_repo_monthly_history(repo)["data"]
        roads = ch.get_shared_contributor_roads(scene_repos, scene_id=scene_id)["data"]
        print(f"  [{idx + 1}/2] {repo} ({vtype}) ...")
        res = espresso.generate_level3_visual(
            repo_name=repo,
            label=label,
            visual_type=vtype,
            metrics=metrics,
            history=history,
            roads=roads,
            force_refresh=force,
        )
        print(
            f"    -> {res['source']} ({res['latency_ms']:.0f} ms, "
            f"text_nodes={res['semantic'].get('text_count', 0)})"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Prewarm ClickHouse and F13 Espresso caches for DataWorld Hybrid")
    parser.add_argument("--skip-clickhouse", action="store_true", help="Skip ClickHouse queries")
    parser.add_argument("--skip-espresso", action="store_true", help="Skip Espresso landmark generation")
    parser.add_argument("--skip-charts", action="store_true", help="Skip sample Level-3 Espresso visuals")
    parser.add_argument("--force", action="store_true", help="Force regeneration ignoring cache")
    parser.add_argument("--update-fallback", action="store_true", help="Write fresh ClickHouse snapshot to fallback_data.json")
    parser.add_argument("--delay", type=float, default=1.5, help="Delay between Espresso requests (seconds)")
    args = parser.parse_args()

    load_dotenv()
    cache = CacheStore()
    ch = ClickHouseClient(cache=cache, allow_network=True)
    espresso = EspressoClient(cache=cache, allow_network=True, min_interval_s=args.delay, timeout_s=300)

    t0 = time.monotonic()
    if not args.skip_clickhouse:
        prewarm_clickhouse(ch, force=args.force, update_fallback=args.update_fallback)
    if not args.skip_espresso:
        prewarm_landmarks(espresso, force=args.force, delay_s=args.delay)
    if not args.skip_charts:
        prewarm_level3_samples(ch, espresso, force=args.force)

    print(f"\nPrewarm finished in {time.monotonic() - t0:.1f}s. Cache stats: {cache.stats()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
