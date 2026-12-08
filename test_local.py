#!/usr/bin/env python3
"""
Offline local test suite for DataWorld Hybrid.
Verifies:
  1) Semantic SVG Compiler against real F13 Espresso SVG (`experiments/espresso/test5_single_landmark.svg`)
  2) SVG sanitization (strips <script>, on*, <foreignObject>, javascript:/external hrefs)
  3) Scene specs, 12 landmark prompts (6 city + 6 medieval), and procedural SVG fallbacks
  4) ClickHouse SQL builder & repo-name SQL-injection validation
  5) All HTTP server endpoints (static, assets, scenes, history, custom repo, Tavily, Level-3 visuals)
     without making any external network calls.
"""

from __future__ import annotations

import http.client
import io
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

DATAWORLD_DIR = Path(__file__).resolve().parent
HACKATHON_ROOT = DATAWORLD_DIR.parent
SAMPLE_ESPRESSO_SVG = HACKATHON_ROOT / "experiments" / "espresso" / "test5_single_landmark.svg"

if str(DATAWORLD_DIR) not in sys.path:
    sys.path.insert(0, str(DATAWORLD_DIR))

from clickhouse_client import ClickHouseClient, validate_repo_name
from landmarks import LANDMARKS, all_landmark_specs, build_fallback_landmark_svg
from scenes import SCENES, all_unique_repos, resolve_scene_id
from server import DataWorldApp, make_handler
from svg_compiler import compile_svg


class TestSemanticSvgCompiler(unittest.TestCase):
    def test_real_espresso_landmark_semantic_tagging(self) -> None:
        self.assertTrue(SAMPLE_ESPRESSO_SVG.exists(), f"Missing sample SVG at {SAMPLE_ESPRESSO_SVG}")
        raw = SAMPLE_ESPRESSO_SVG.read_text(encoding="utf-8")
        compiled = compile_svg(raw, id_prefix="hero_tower")

        self.assertEqual(compiled["viewBox"], "0 0 1024 688")
        self.assertGreaterEqual(compiled["path_count"], 100)
        self.assertGreaterEqual(compiled["part_counts"].get("window", 0), 20)
        self.assertGreaterEqual(compiled["part_counts"].get("glass facade", 0), 15)
        self.assertGreaterEqual(compiled["part_counts"].get("colorful panel", 0), 10)
        self.assertGreaterEqual(compiled["part_counts"].get("base plinth", 0), 2)
        self.assertGreaterEqual(compiled["part_counts"].get("light strip", 0), 1)
        self.assertGreater(compiled["role_counts"]["glow"], 20)
        self.assertGreater(compiled["role_counts"]["accent"], 10)
        self.assertGreater(compiled["role_counts"]["roof"], 2)

        # Verify compiled output is valid XML with namespaced IDs and 1:1 semantic attributes
        root = ET.fromstring(compiled["svg"])
        self.assertIn("dw-landmark-svg", root.attrib.get("class", ""))
        self.assertIn('id="hero_tower__component-1"', compiled["svg"])
        self.assertIn('data-semantic-part="window"', compiled["svg"])
        self.assertIn("dw-glow", compiled["svg"])
        self.assertIn("dw-accent", compiled["svg"])

        # Fix 5.1: Verify DOM element count matches part_counts 1:1 (no double tagging!)
        dom_part_counts: dict[str, int] = {}
        for elem in root.iter():
            part = elem.attrib.get("data-semantic-part")
            if part:
                dom_part_counts[part] = dom_part_counts.get(part, 0) + 1
        self.assertEqual(dom_part_counts, compiled["part_counts"])

    def test_svg_sanitization_strips_xss(self) -> None:
        malicious = """
        <svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 100">
          <script>alert('xss')</script>
          <foreignObject width="100" height="100"><div>evil</div></foreignObject>
          <g id="component-1" onclick="alert(1)" onload="hack()">
            <!--window-->
            <a href="javascript:alert(2)" xlink:href="https://evil.example/payload">
              <path d="M0 0 L10 10" fill="red" style="fill: url(https://evil.example/x); color: expression(alert(3));" />
            </a>
          </g>
        </svg>
        """
        compiled = compile_svg(malicious, id_prefix="safe")
        out = compiled["svg"]
        self.assertNotIn("<script", out.lower())
        self.assertNotIn("foreignobject", out.lower())
        self.assertNotIn("onclick", out.lower())
        self.assertNotIn("onload", out.lower())
        self.assertNotIn("javascript:", out.lower())
        self.assertNotIn("https://evil.example", out.lower())
        self.assertNotIn("expression(", out.lower())
        self.assertGreaterEqual(compiled["sanitized_removed"], 5)
        self.assertIn('data-semantic-part="window"', out)


class TestScenesAndLandmarks(unittest.TestCase):
    def test_twelve_distinct_landmarks_and_fallbacks(self) -> None:
        specs = all_landmark_specs()
        self.assertEqual(len(specs), 14)
        self.assertEqual(len(LANDMARKS["city"]), 7)
        self.assertEqual(len(LANDMARKS["medieval"]), 7)
        prompts = [s["prompt"] for s in specs]
        self.assertEqual(len(set(prompts)), 14, "All 14 landmark prompts must be unique")
        ids = {s["id"] for s in specs}
        self.assertIn("db_clickhouse_city", ids)
        self.assertIn("db_clickhouse_medieval", ids)

        for spec in specs:
            fb = build_fallback_landmark_svg(spec["theme"], spec["slot"], landmark_id=spec["id"])
            compiled = compile_svg(fb, id_prefix=spec["id"])
            self.assertGreater(compiled["role_counts"]["glow"], 0)
            self.assertGreater(compiled["role_counts"]["accent"], 0)
            self.assertGreater(compiled["role_counts"]["roof"], 0)
            self.assertGreater(compiled["role_counts"]["facade"], 0)
            self.assertGreater(compiled["role_counts"]["base"], 0)

    def test_three_level_scenes_and_aliases(self) -> None:
        self.assertEqual(
            set(SCENES.keys()),
            {"ai-ecosystem", "huggingface", "inference-stack", "database-ecosystem"},
        )
        self.assertEqual(resolve_scene_id("pytorch-inference"), "inference-stack")
        self.assertEqual(resolve_scene_id("database-kingdom"), "database-ecosystem")
        for sid, scene in SCENES.items():
            self.assertEqual(len(scene["entities"]), 6, f"Scene {sid} should have 6 entities")
        self.assertIn("ClickHouse/ClickHouse", all_unique_repos())
        self.assertGreaterEqual(len(all_unique_repos()), 20)

    def test_clickhouse_sql_and_validation(self) -> None:
        self.assertEqual(validate_repo_name("pytorch/pytorch"), "pytorch/pytorch")
        self.assertEqual(validate_repo_name("https://github.com/vllm-project/vllm/"), "vllm-project/vllm")
        with self.assertRaises(ValueError):
            validate_repo_name("pytorch/pytorch'; DROP TABLE github.events; --")
        with self.assertRaises(ValueError):
            validate_repo_name("not-a-repo")

        with tempfile.TemporaryDirectory() as tmp:
            import sqlite3
            from cache_store import CacheStore

            # Fix 3: Verify existing legacy cache.db migrates cleanly to include server_ms & rows_read
            legacy_db = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(str(legacy_db))
            conn.execute(
                "CREATE TABLE clickhouse_cache (cache_key TEXT PRIMARY KEY, payload_json TEXT NOT NULL, "
                "sql_text TEXT NOT NULL, elapsed_ms REAL NOT NULL, updated_at REAL NOT NULL)"
            )
            conn.commit()
            conn.close()

            store = CacheStore(legacy_db)
            store.set_clickhouse("k1", [{"a": 1}], "SELECT 1", elapsed_ms=1850.0, server_ms=42.5, rows_read=98000)
            hit = store.get_clickhouse("k1")
            self.assertIsNotNone(hit)
            self.assertEqual(hit["server_ms"], 42.5)
            self.assertEqual(hit["rows_read"], 98000)
            self.assertLess(hit["elapsed_ms"], 100.0)

            ch = ClickHouseClient(cache=store, allow_network=False)
            sql_m = ch.build_scene_metrics_sql(["pytorch/pytorch", "ggml-org/llama.cpp"])
            self.assertIn("event_type IN ('WatchEvent'", sql_m)
            self.assertIn("ggerganov/llama.cpp", sql_m)
            # Windows clamp to months the platform baseline marks complete (through Apr 2026)
            self.assertIn("2026-04-30 23:59:59", sql_m)
            self.assertIn("2025-05-01", sql_m)
            self.assertIn("2026-02-01", sql_m)
            self.assertIn("2025-11-01", sql_m)
            self.assertIn("recent_stars", sql_m)
            sql_r = ch.build_shared_roads_sql(["pytorch/pytorch", "vllm-project/vllm"])
            self.assertIn("PullRequestEvent", sql_r)
            self.assertIn("IssuesEvent", sql_r)
            self.assertNotIn("PushEvent", sql_r)
            sql_h = ch.build_monthly_history_sql("vllm-project/vllm")
            self.assertIn("toStartOfMonth(created_at)", sql_h)
            self.assertIn("2024-06-01", sql_h)
            self.assertIn("2026-04-30 23:59:59", sql_h)

    def test_tavily_html_stripping_and_concise_bullets(self) -> None:
        from tavily_client import clean_text, extract_concise_bullets

        dirty = "<b>vLLM v0.8</b> &amp;lt;script&amp;gt; shipped &quot;V1 engine&quot; &mdash; 2x throughput."
        cleaned = clean_text(dirty)
        self.assertNotIn("<", cleaned)
        self.assertNotIn("&quot;", cleaned)
        self.assertIn("vLLM v0.8", cleaned)

        bullets = extract_concise_bullets(
            answer=(
                "The global AI market size is projected to grow to $500 billion by 2030 at a 35% CAGR. "
                "vLLM v0.8 shipped the V1 serving engine with PagedAttention and speculative decoding improvements. "
                "Contributors also merged multimodal vision-language batching and FP8 kernels."
            ),
            results=[],
            repo_name="vllm-project/vllm",
            label="vLLM",
            peak_month="2026-04",
            latest_month="2026-05",
        )
        self.assertGreaterEqual(len(bullets), 2)
        self.assertLessEqual(len(bullets), 3)
        joined = " ".join(bullets).lower()
        self.assertNotIn("cagr", joined)
        self.assertNotIn("market size", joined)
        self.assertIn("v1 serving engine", joined)


class _FakeSocket:
    """In-memory bidirectional HTTP/1.1 byte pipe for sandbox-safe handler testing."""

    def __init__(self, raw_request: bytes) -> None:
        self._in = io.BytesIO(raw_request)
        self._out = io.BytesIO()

    def makefile(self, mode: str, *_args, **_kwargs):
        if "r" in mode:
            return self._in
        return self._out

    def sendall(self, data: bytes) -> None:
        self._out.write(data)

    def raw_response(self) -> bytes:
        return self._out.getvalue()


class _DummyServer:
    server_name = "127.0.0.1"
    server_port = 8001


class TestHttpServerOffline(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(cls._tmp.name)
        cls.app = DataWorldApp(
            db_path=tmp_path / "test_cache.db",
            assets_dir=tmp_path / "assets",
            allow_network=False,
        )
        cls.handler_cls = make_handler(cls.app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _dispatch(self, method: str, path: str, body: bytes = b"", headers: dict[str, str] | None = None) -> tuple[int, bytes, str]:
        hdrs = {"Host": "127.0.0.1:8001", "Connection": "close", **(headers or {})}
        if body:
            hdrs["Content-Length"] = str(len(body))
        head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
        sock = _FakeSocket(head.encode("utf-8") + body)
        self.handler_cls(sock, ("127.0.0.1", 55555), _DummyServer())

        resp_sock = _FakeSocket(sock.raw_response())
        resp = http.client.HTTPResponse(resp_sock)
        resp.begin()
        data = resp.read()
        ctype = resp.getheader("Content-Type", "")
        status = resp.status
        resp.close()
        return status, data, ctype

    def _get(self, path: str) -> tuple[int, bytes, str]:
        return self._dispatch("GET", path)

    def _post_json(self, path: str, body: dict) -> tuple[int, dict]:
        raw = json.dumps(body).encode("utf-8")
        st, data, _ = self._dispatch("POST", path, body=raw, headers={"Content-Type": "application/json"})
        return st, json.loads(data.decode("utf-8"))

    def test_static_frontend_files(self) -> None:
        st, body, ctype = self._get("/")
        self.assertEqual(st, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"DataWorld", body)

        for path, expected_ct in (("/static/styles.css", "text/css"), ("/static/app.js", "javascript")):
            st, body, ctype = self._get(path)
            self.assertEqual(st, 200)
            self.assertIn(expected_ct, ctype)
            self.assertGreater(len(body), 500)

    def test_social_meta_favicon_and_og_image(self) -> None:
        import struct

        st, body, _ = self._dispatch("GET", "/", headers={"Host": "dataworld.example.com", "X-Forwarded-Proto": "https"})
        html = body.decode("utf-8")
        self.assertEqual(st, 200)
        self.assertIn('property="og:image" content="https://dataworld.example.com/static/og.png"', html)
        self.assertIn('name="twitter:card" content="summary_large_image"', html)
        self.assertIn('rel="icon"', html)
        self.assertNotIn("%%SITE_URL%%", html)
        st, png, ctype = self._get("/static/og.png")
        self.assertEqual((st, ctype), (200, "image/png"))
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", png[16:24]), (1200, 630))
        st, svg, ctype = self._get("/favicon.ico")
        self.assertEqual(st, 200)
        self.assertIn("svg", ctype)
        gif = DATAWORLD_DIR / "docs" / "demo.gif"
        self.assertTrue(gif.exists() and gif.stat().st_size < 5_000_000)

    def test_health_and_scenes_endpoints(self) -> None:
        st, raw, _ = self._get("/api/health")
        self.assertEqual(st, 200)
        health = json.loads(raw)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["table"], "github.events")

        st, raw, _ = self._get("/api/scenes")
        self.assertEqual(st, 200)
        scenes = json.loads(raw)
        self.assertEqual(len(scenes["scenes"]), 4)
        self.assertEqual(scenes["root_worlds"], ["ai-ecosystem", "database-ecosystem"])
        self.assertEqual(len(scenes["themes"]), 2)

    def test_all_scenes_and_themes(self) -> None:
        for scene_id in ("ai-ecosystem", "huggingface", "inference-stack", "pytorch-inference", "database-ecosystem"):
            for theme in ("city", "medieval"):
                st, raw, _ = self._get(f"/api/scene/{scene_id}?theme={theme}")
                self.assertEqual(st, 200)
                data = json.loads(raw)
                self.assertEqual(data["theme"]["id"], theme)
                self.assertEqual(len(data["entities"]), 6)
                self.assertGreater(len(data["roads"]), 0)
                self.assertEqual(len(data["queries"]), 3)  # metrics, roads, platform baseline
                # Upgrade 1: 24-month monthly_totals included directly in scene payload for 0ms Time-Travel
                self.assertEqual(len(data.get("timeline_months", [])), 23)
                self.assertEqual(len(data.get("monthly_totals", {})), 6)
                if scene_id == "database-ecosystem":
                    repos = [e["repo_name"] for e in data["entities"]]
                    self.assertIn("ClickHouse/ClickHouse", repos)
                    self.assertIn("duckdb/duckdb", repos)
                    ch_ent = next(e for e in data["entities"] if e["repo_name"] == "ClickHouse/ClickHouse")
                    expected_lm = "db_clickhouse_city" if theme == "city" else "db_clickhouse_medieval"
                    self.assertEqual(ch_ent["landmark"]["landmark_id"], expected_lm)
                    pg_ent = next(e for e in data["entities"] if e["repo_name"] == "postgres/postgres")
                    self.assertIn("read-only mirror", pg_ent["tagline"])

                # Verify seeded Espresso SVG + PNG on city slot 0 when available
                if scene_id == "ai-ecosystem" and theme == "city" and SAMPLE_ESPRESSO_SVG.exists():
                    pytorch = next(e for e in data["entities"] if e["repo_name"] == "pytorch/pytorch")
                    self.assertTrue(pytorch["landmark"]["has_photo"])
                    png_url = pytorch["landmark"]["png_url"]
                    self.assertTrue(png_url.startswith("/assets/"))
                    pst, pbytes, ptype = self._get(png_url)
                    self.assertEqual(pst, 200)
                    self.assertIn("image/png", ptype)
                    self.assertTrue(pbytes.startswith(b"\x89PNG"))

    def test_entity_history_and_custom_repo(self) -> None:
        st, raw, _ = self._get("/api/entity/pytorch/pytorch/history")
        self.assertEqual(st, 200)
        data = json.loads(raw)
        # 23 complete months: Jun 2024 through Apr 2026 (May 2026+ is under-ingested platform-wide)
        self.assertEqual(len(data["history"]), 23)
        self.assertEqual(data["history"][0]["month"], "2024-06-01")
        self.assertEqual(data["history"][-1]["month"], "2026-04-01")
        self.assertIn("share_ppm", data["history"][-1])
        self.assertIn("toStartOfMonth", data["query"]["sql"])
        self.assertIn("server_ms", data["query"])

        st, res = self._post_json(
            "/api/entity/custom",
            {"repo_name": "openai/whisper", "scene_id": "ai-ecosystem", "theme": "city"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(res["entity"]["repo_name"], "openai/whisper")
        self.assertIn("dw-landmark-svg", res["entity"]["landmark"]["svg"])

        # Reject invalid repo string
        st, err = self._post_json("/api/entity/custom", {"repo_name": "bad; DROP TABLE x"})
        self.assertEqual(st, 400)
        self.assertIn("error", err)

    # ---- Credit lockdown -------------------------------------------------
    def _post_hdr(self, path: str, body: dict, headers: dict | None = None) -> tuple[int, dict]:
        raw = json.dumps(body).encode("utf-8")
        st, data, _ = self._dispatch(
            "POST", path, body=raw, headers={"Content-Type": "application/json", **(headers or {})}
        )
        return st, json.loads(data.decode("utf-8"))

    def test_force_refresh_ignored_without_admin_token(self) -> None:
        import os
        import ratelimit

        ratelimit.LIMITER.reset()
        seen: list[dict] = []
        orig_l3, orig_lm = self.app.espresso.generate_level3_visual, self.app.espresso.get_landmark

        def fake_l3(**kw):
            seen.append(("l3", kw["force_refresh"], kw["label"], kw["metrics"].get("repo_name")))
            return orig_l3(**{**kw, "force_refresh": False})

        def fake_lm(**kw):
            seen.append(("lm", kw.get("force_refresh")))
            return orig_lm(**{**kw, "generate_if_missing": False, "force_refresh": False})

        self.app.espresso.generate_level3_visual = fake_l3
        self.app.espresso.get_landmark = fake_lm
        os.environ["ADMIN_TOKEN"] = "s3cret-test-token"
        try:
            body = {"repo_name": "vllm-project/vllm", "visual_type": "chart", "force_refresh": True,
                    "label": "EVIL <prompt injection>", "metrics": {"repo_name": "evil/evil", "total_events": 999}}
            st, _ = self._post_hdr("/api/espresso/visual", body)
            self.assertEqual(st, 200)
            st, _ = self._post_hdr("/api/espresso/visual", body, {"X-Admin-Token": "wrong"})
            self.assertEqual(st, 200)
            st, _ = self._post_hdr("/api/espresso/visual", body, {"X-Admin-Token": "s3cret-test-token"})
            self.assertEqual(st, 200)
            self.assertEqual([x[1] for x in seen], [False, False, True])
            # Client-supplied label/metrics never reach the Espresso prompt inputs
            for _, _, label, metric_repo in seen:
                self.assertEqual(label, "vLLM")
                self.assertEqual(metric_repo, "vllm-project/vllm")

            seen.clear()
            self._post_hdr("/api/espresso/landmark", {"theme": "city", "slot": 1, "force_refresh": True})
            self._post_hdr("/api/espresso/landmark", {"theme": "city", "slot": 1, "force_refresh": True},
                           {"X-Admin-Token": "s3cret-test-token"})
            self.assertEqual([x[1] for x in seen], [False, True])
        finally:
            os.environ.pop("ADMIN_TOKEN", None)
            self.app.espresso.generate_level3_visual = orig_l3
            self.app.espresso.get_landmark = orig_lm

    def test_admin_token_unset_never_grants_admin(self) -> None:
        import os
        import ratelimit

        os.environ.pop("ADMIN_TOKEN", None)
        self.assertFalse(ratelimit.is_admin_token(""))
        self.assertFalse(ratelimit.is_admin_token("anything"))
        os.environ["ADMIN_TOKEN"] = "abc"
        try:
            self.assertTrue(ratelimit.is_admin_token("abc"))
            self.assertFalse(ratelimit.is_admin_token("abd"))
        finally:
            os.environ.pop("ADMIN_TOKEN", None)

    def test_tavily_peak_month_is_server_derived(self) -> None:
        import ratelimit

        ratelimit.LIMITER.reset()
        captured: dict = {}
        orig = self.app.tavily.explain_repo

        def fake(**kw):
            captured.update(kw)
            return orig(**kw)

        self.app.tavily.explain_repo = fake
        try:
            st, _ = self._post_hdr(
                "/api/tavily/explain",
                {"repo_name": "vllm-project/vllm", "peak_month": "1999-01", "latest_month": "1999-02",
                 "label": "x", "metrics": {"total_events": 1}, "force_refresh": True},
            )
            self.assertEqual(st, 200)
            self.assertNotEqual(captured["peak_month"], "1999-01")
            self.assertRegex(captured["peak_month"], r"^20\d\d-\d\d$")
            self.assertFalse(captured["force_refresh"])
            self.assertEqual(captured["label"], "vLLM")
            self.assertGreater(captured["metrics"]["total_events"], 1)
        finally:
            self.app.tavily.explain_repo = orig

    def test_existing_repos_capped(self) -> None:
        import ratelimit

        ratelimit.LIMITER.reset()
        captured: dict = {}
        orig = self.app.ch.get_shared_contributor_roads

        def fake(repos, scene_id=None, force_refresh=False):
            captured["repos"] = list(repos)
            return orig(repos, scene_id, force_refresh)

        self.app.ch.get_shared_contributor_roads = fake
        try:
            peers = [f"org{i}/repo{i}" for i in range(60)]
            st, _ = self._post_hdr(
                "/api/entity/custom",
                {"repo_name": "openai/whisper", "scene_id": "ai-ecosystem", "existing_repos": peers},
            )
            self.assertEqual(st, 200)
            self.assertLessEqual(len(captured["repos"]), 13)
            self.assertIn("openai/whisper", captured["repos"])
        finally:
            self.app.ch.get_shared_contributor_roads = orig

    def test_rate_limiter_and_http_429(self) -> None:
        import os
        import ratelimit

        rl = ratelimit.RateLimiter()
        self.assertEqual(rl.hit("b", "ip", 2, 10, now=100.0), 0)
        self.assertEqual(rl.hit("b", "ip", 2, 10, now=101.0), 0)
        self.assertGreater(rl.hit("b", "ip", 2, 10, now=102.0), 0)
        self.assertEqual(rl.hit("b", "other", 2, 10, now=102.0), 0)
        self.assertEqual(rl.hit("b", "ip", 2, 10, now=111.0), 0)  # window slid

        ratelimit.LIMITER.reset()
        os.environ["DW_RL_HEAVY"] = "3/60"
        try:
            codes = [self._post_hdr("/api/tavily/explain", {"repo_name": "vllm-project/vllm"})[0] for _ in range(5)]
            self.assertEqual(codes[:3], [200, 200, 200])
            self.assertEqual(codes[3:], [429, 429])
            st, err = self._post_hdr("/api/tavily/explain", {"repo_name": "vllm-project/vllm"})
            self.assertEqual(err["code"], "rate_limited")
        finally:
            os.environ.pop("DW_RL_HEAVY", None)
            ratelimit.LIMITER.reset()

    def test_paid_gate_blocks_live_calls_and_espresso_deadline(self) -> None:
        import os
        import socket
        import urllib.request
        from unittest import mock

        import ratelimit
        from espresso_client import EspressoClient

        ratelimit.LIMITER.reset()
        with tempfile.TemporaryDirectory() as tmp:
            from cache_store import CacheStore

            es = EspressoClient(cache=CacheStore(Path(tmp) / "c.db"), assets_dir=Path(tmp) / "a",
                                allow_network=True, min_interval_s=0.0, timeout_s=6)
            es.api_key = "dummy"
            self.assertLess(es.timeout_s, 60)  # must stay under Vercel maxDuration
            timeouts: list[float] = []

            def boom(req, timeout=None):
                timeouts.append(timeout)
                raise socket.timeout("slow upstream")

            with mock.patch.object(urllib.request, "urlopen", boom):
                with self.assertRaises(TimeoutError):
                    es._call_espresso("hello")
            self.assertTrue(timeouts and all(t <= 6.0 for t in timeouts))

            # Per-IP paid budget: 2 calls allowed, third is refused before any network I/O
            os.environ["DW_RL_PAID_IP"] = "2/600"
            ratelimit.LIMITER.reset()
            try:
                calls = {"n": 0}

                def ok(req, timeout=None):
                    calls["n"] += 1
                    raise RuntimeError("upstream error")

                with mock.patch.object(urllib.request, "urlopen", ok):
                    for _ in range(2):
                        with self.assertRaises(RuntimeError):
                            es._call_espresso("hello")
                    n_before = calls["n"]
                    with self.assertRaises(ratelimit.RateLimitError):
                        es._call_espresso("hello")
                    self.assertEqual(calls["n"], n_before)
            finally:
                os.environ.pop("DW_RL_PAID_IP", None)
                ratelimit.LIMITER.reset()

    def test_tavily_and_level3_espresso_visuals(self) -> None:
        st, tv = self._post_json(
            "/api/tavily/explain",
            {"repo_name": "vllm-project/vllm", "label": "vLLM"},
        )
        self.assertEqual(st, 200)
        self.assertIn("PagedAttention", tv["answer"])
        self.assertTrue(isinstance(tv.get("bullets"), list) and 2 <= len(tv["bullets"]) <= 3)
        self.assertIn("major releases engineering milestones", tv["query"])
        self.assertNotIn("why activity changed", tv["query"])
        self.assertEqual(tv.get("latest_month"), "2026-04")

        # Verify UI never displays "SQLITE"
        for static_file in ("index.html", "styles.css", "app.js"):
            txt = (DATAWORLD_DIR / "static" / static_file).read_text(encoding="utf-8")
            self.assertNotIn("sqlite", txt.lower(), f"Found 'sqlite' in static/{static_file}")

        for vtype in ("chart", "flowchart"):
            st, vis = self._post_json(
                "/api/espresso/visual",
                {"repo_name": "vllm-project/vllm", "label": "vLLM", "visual_type": vtype, "scene_id": "ai-ecosystem"},
            )
            self.assertEqual(st, 200)
            self.assertEqual(vis["visual_type"], vtype)
            if vtype == "chart":
                self.assertIn("line chart of monthly GitHub events", vis["prompt"])
            self.assertIn("<svg", vis["svg"])
            self.assertIn("dw-visual-svg", vis["svg"])
            ET.fromstring(vis["svg"])


class TestPlatformRelativeGrowth(unittest.TestCase):
    """The playground copy of github.events shrinks; growth must be measured against the platform."""

    @staticmethod
    def _platform(scale_recent: float = 1.0, mix_shift: bool = False) -> list[dict]:
        import clickhouse_client as cc

        base = {"stars": 1_000_000, "prs": 3_000_000, "issues": 1_000_000, "forks": 300_000, "releases": 100_000}
        rows = []
        months = [f"{y}-{m:02d}-01" for y in (2024, 2025, 2026) for m in range(1, 13)]
        months = [m for m in months if "2024-06" <= m[:7] <= "2026-04"]
        for mo in months:
            recent = mo[:7] >= cc.RECENT_90D_START[:7]
            f = scale_recent if recent else 1.0
            r = {k: int(v * f) for k, v in base.items()}
            if mix_shift and recent:  # issues triple, stars halve platform-wide
                r["issues"] *= 3
                r["stars"] //= 2
            r.update(month=mo, days=30, total=sum(r.values()))
            rows.append(r)
        return rows

    @staticmethod
    def _repo(recent_scale: float, mix: bool = False) -> dict:
        raw = {"stars": 12000, "prs": 36000, "issues": 12000, "forks": 3600, "releases": 1200}
        for k, v in raw.copy().items():
            raw[f"prior_{k}"] = v // 4
            f = recent_scale
            if mix and k == "issues":
                f *= 3
            if mix and k == "stars":
                f *= 0.5
            raw[f"recent_{k}"] = int(v // 4 * f)
        return raw

    def test_repo_shrinking_with_platform_is_flat_not_decline(self) -> None:
        import clickhouse_client as cc

        rel = cc.relative_growth_fields(self._repo(0.6), self._platform(0.6))
        self.assertAlmostEqual(rel["relative_growth"], 0.0, delta=0.02)
        self.assertAlmostEqual(rel["platform_growth"], -0.4, delta=0.02)
        # A repo holding steady in raw terms while the platform shrinks is a real gainer
        gain = cc.relative_growth_fields(self._repo(1.0), self._platform(0.6))
        self.assertAlmostEqual(gain["relative_growth"], 1 / 0.6 - 1, delta=0.02)

    def test_event_mix_shift_does_not_masquerade_as_growth(self) -> None:
        import clickhouse_client as cc

        plat = self._platform(1.0, mix_shift=True)
        # repo mirrors the platform's per-type movement exactly -> share unchanged
        rel = cc.relative_growth_fields(self._repo(1.0, mix=True), plat)
        self.assertAlmostEqual(rel["relative_growth"], 0.0, delta=0.02)

    def test_history_share_and_fallback_without_platform(self) -> None:
        import clickhouse_client as cc

        plat = self._platform()
        rows = [{"month": "2025-01-01", "stars": 1000, "prs": 3000, "issues": 1000, "forks": 300, "releases": 100, "events": 5400}]
        out = cc.enrich_history_with_share(rows, plat)
        self.assertAlmostEqual(out[0]["share_ppm"], 1000.0, delta=1.0)
        self.assertEqual(cc.relative_growth_fields({}, None), {})

    def test_complete_month_detection_on_real_snapshot(self) -> None:
        import clickhouse_client as cc

        fb = json.loads((DATAWORLD_DIR / "fallback_data.json").read_text(encoding="utf-8"))
        plat = fb["platform"]
        verdict = cc.assess_months(plat)
        self.assertEqual(cc.last_complete_month(plat), cc.DATASET_END_DATE[:7])
        self.assertTrue(all(v["complete"] for k, v in verdict.items() if k <= cc.DATASET_END_DATE[:7]))
        self.assertFalse(verdict["2026-05"]["complete"])  # ~43% of trailing median volume
        self.assertFalse(verdict["2026-06"]["complete"])
        # Snapshot repos carry the platform-relative fields
        row = fb["repos"]["vllm-project/vllm"]
        for key in ("share_ppm", "relative_growth", "platform_growth", "growth_ratio"):
            self.assertIn(key, row)
        self.assertLess(row["platform_growth"], 0)


class TestRoadsBotsAndCustomRepo(unittest.TestCase):
    def test_bot_filter_python_and_sql(self) -> None:
        import clickhouse_client as cc

        for bot in ("dependabot[bot]", "foo-bot", "my_bot", "k8s-ci-robot", "github-actions", "Renovate", "mergify[bot]"):
            self.assertTrue(cc.is_bot_actor(bot), bot)
        for human in ("alice", "abbot", "robotics-fan", "DarkLight1337"):
            self.assertFalse(cc.is_bot_actor(human), human)
        sql = cc.bot_filter_sql()
        for needle in ("'dependabot'", "'github-actions'", "'renovate'", "LIKE '%[bot]'", "LIKE '%-bot'"):
            self.assertIn(needle, sql)

    def test_roads_sql_keeps_every_pair_and_orders_top_actors_by_activity(self) -> None:
        ch = ClickHouseClient(cache=None, allow_network=False)
        repos = [f"org{i}/repo{i}" for i in range(9)] + ["custom/new"]
        sql = ch.build_shared_roads_sql(repos)
        self.assertIn(f"LIMIT {10 * 9 // 2}", sql)  # all 45 pairs, not the old LIMIT 20
        self.assertNotIn("LIMIT 20", sql)
        self.assertIn("arraySort(t -> -t.2", sql)  # top_actors ordered by event count desc
        self.assertIn("NOT (lower(actor_login)", sql)

    def _app_with_fake_clickhouse(self, tmp: str):
        app = DataWorldApp(db_path=Path(tmp) / "c.db", assets_dir=Path(tmp) / "a", allow_network=False)
        app.ch.allow_network = True
        calls: list[str] = []

        def fake_execute(sql: str, timeout: int = 25):
            calls.append(sql)
            if "lower(repo_name) =" in sql:
                if "anthropics/claude-code" in sql:
                    return [{"repo_name": "anthropics/claude-code", "c": "36893"}], 1.0, 1.0, 5
                return [], 1.0, 1.0, 5
            if "AS canonical_repo" in sql and "total_events" in sql:
                hit = "anthropics/claude-code" if "'anthropics/claude-code'" in sql else (
                    "pytorch/pytorch" if "'pytorch/pytorch'" in sql else None)
                if hit:
                    return [{"canonical_repo": hit, "total_events": "900", "stars": "400",
                             "prs": "200", "issues": "100", "forks": "50", "releases": "5", "pushes": "145",
                             "unique_actors": "300", "recent_90d": "300", "prior_90d": "200"}], 1.0, 1.0, 9
                return [], 1.0, 1.0, 9  # wrong-case / unknown spelling matches nothing
            return [], 1.0, 1.0, 1

        app.ch._execute = fake_execute  # type: ignore[method-assign]
        return app, calls

    def test_custom_repo_case_insensitive_resolution_and_zero_event_error(self) -> None:
        import ratelimit

        ratelimit.LIMITER.reset()
        with tempfile.TemporaryDirectory() as tmp:
            app, calls = self._app_with_fake_clickhouse(tmp)
            res = app.inspect_custom_repo("Anthropics/Claude-Code", scene_id="ai-ecosystem")
            self.assertEqual(res["entity"]["repo_name"], "anthropics/claude-code")
            self.assertEqual(res["entity"]["metrics"]["total_events"], 900)
            self.assertTrue(any("lower(repo_name) =" in c for c in calls))

            from server import RepoNotFoundError

            with self.assertRaises(RepoNotFoundError) as ctx:
                app.inspect_custom_repo("Nobody/Nothing-Here", scene_id="ai-ecosystem")
            self.assertIn("No GitHub activity", str(ctx.exception))

            # Over HTTP: 404 with a machine-readable code the UI can show
            handler_cls = make_handler(app)

            def post(body: dict) -> tuple[int, dict]:
                raw = json.dumps(body).encode("utf-8")
                head = (f"POST /api/entity/custom HTTP/1.1\r\nHost: x\r\nConnection: close\r\n"
                        f"Content-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n").encode()
                sock = _FakeSocket(head + raw)
                handler_cls(sock, ("127.0.0.1", 1), _DummyServer())
                resp = http.client.HTTPResponse(_FakeSocket(sock.raw_response()))
                resp.begin()
                return resp.status, json.loads(resp.read().decode("utf-8"))

            st, err = post({"repo_name": "Nobody/Nothing-Here"})
            self.assertEqual(st, 404)
            self.assertEqual(err["code"], "repo_not_found")
            st, ok = post({"repo_name": "ANTHROPICS/claude-code"})
            self.assertEqual(st, 200)
            self.assertEqual(ok["entity"]["repo_name"], "anthropics/claude-code")
            app.cache.close()

    def test_transient_clickhouse_failure_is_not_reported_as_zero_events(self) -> None:
        import ratelimit

        ratelimit.LIMITER.reset()
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._app_with_fake_clickhouse(tmp)
            orig = app.ch._execute

            def flaky(sql: str, timeout: int = 25):
                if "lower(repo_name) =" in sql:
                    raise TimeoutError("boom")
                return orig(sql, timeout)

            app.ch._execute = flaky  # type: ignore[method-assign]
            with self.assertRaises(ConnectionError):
                app.inspect_custom_repo("Anthropics/Claude-Code", scene_id="ai-ecosystem")
            app.cache.close()

    def test_scene_repos_resolve_case_insensitively_without_clickhouse_lookup(self) -> None:
        import ratelimit

        ratelimit.LIMITER.reset()
        with tempfile.TemporaryDirectory() as tmp:
            app, calls = self._app_with_fake_clickhouse(tmp)
            res = app.inspect_custom_repo("PyTorch/PyTorch", scene_id="ai-ecosystem")
            self.assertEqual(res["entity"]["repo_name"], "pytorch/pytorch")
            self.assertFalse(any("lower(repo_name) =" in c for c in calls))
            app.cache.close()


class TestCacheStoreConcurrency(unittest.TestCase):
    def test_concurrent_writers_and_readers_do_not_hang_or_fail(self) -> None:
        import threading
        from cache_store import CacheStore

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "c.db"
            a, b = CacheStore(db), CacheStore(db)  # two stores = two connections on one file
            errors: list[str] = []

            def work(i: int) -> None:
                try:
                    st = a if i % 2 else b
                    for j in range(40):
                        st.set_clickhouse(f"k{i}_{j % 4}", [i, j], "SELECT 1", 1.0)
                        self.assertIsNotNone(st.get_clickhouse(f"k{i}_{j % 4}"))
                        st.set_tavily(f"t{i}", "q", {"j": j})
                        st.stats()
                except Exception as exc:  # pragma: no cover - failure path
                    errors.append(repr(exc))

            threads = [threading.Thread(target=work, args=(i,), daemon=True) for i in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=30)
            self.assertFalse(any(t.is_alive() for t in threads), "cache writers hung")
            self.assertEqual(errors, [])
            self.assertEqual(a.stats()["clickhouse_entries"], 12 * 4)
            a.checkpoint()
            a.close()
            b.close()
            a.close()  # idempotent


if __name__ == "__main__":
    unittest.main(verbosity=2)
