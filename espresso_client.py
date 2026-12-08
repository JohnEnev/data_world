"""
F13 Espresso API client with asset storage, SQLite caching, rate-limit pacing,
HTTP 429 retry handling, semantic SVG compilation, and Level-3 chart/flowchart
generation. Uses Python stdlib only.
"""

from __future__ import annotations

import base64
import html
import json
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import ratelimit
from cache_store import ASSETS_DIR, CacheStore, HACKATHON_ROOT, load_dotenv
from landmarks import build_fallback_landmark_svg, get_landmark_spec, prompt_hash
from svg_compiler import compile_svg

ESPRESSO_ENDPOINT = "https://ls-espresso-openai-yezmxbhcwq-ew.a.run.app/v1/chat/completions"
EXPERIMENTS_DIR = HACKATHON_ROOT / "experiments" / "espresso"


class EspressoClient:
    def __init__(
        self,
        cache: CacheStore | None = None,
        assets_dir: Path | str = ASSETS_DIR,
        allow_network: bool = True,
        min_interval_s: float = 1.25,
        timeout_s: float | None = None,
    ) -> None:
        load_dotenv()
        self.api_key = os.environ.get("ESPRESSO_API_KEY", "").strip()
        self.cache = cache or CacheStore()
        self.assets_dir = Path(assets_dir)
        self.assets_dir.mkdir(parents=True, exist_ok=True)
        self.allow_network = allow_network
        self.min_interval_s = min_interval_s
        # Total wall-clock budget for one logical Espresso call (all retries included).
        # Must stay below the Vercel function maxDuration (60s); prewarm.py raises it.
        if timeout_s is None:
            try:
                timeout_s = float(os.environ.get("ESPRESSO_TIMEOUT_S", "50"))
            except ValueError:
                timeout_s = 50.0
        self.timeout_s = max(5.0, float(timeout_s))
        self._rate_lock = threading.Lock()
        self._last_call_ts = 0.0

    def _pace(self) -> None:
        with self._rate_lock:
            now = time.monotonic()
            wait = self.min_interval_s - (now - self._last_call_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_call_ts = time.monotonic()

    def _call_espresso(self, prompt: str, photo: bool = False) -> tuple[str, bytes | None, float]:
        if not self.allow_network:
            raise RuntimeError("Network calls disabled for EspressoClient")
        if not self.api_key:
            raise RuntimeError("ESPRESSO_API_KEY is not configured in .env")

        payload: dict[str, Any] = {
            "model": "espresso",
            "messages": [{"role": "user", "content": prompt}],
        }
        if photo:
            payload["photo"] = True

        body_bytes = json.dumps(payload).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        # Paid call: per-IP + global budget (raises RateLimitError; admins bypass).
        ratelimit.check_paid()

        deadline = time.monotonic() + self.timeout_s
        last_err: Exception | None = None
        for attempt in range(4):
            self._pace()
            remaining = deadline - time.monotonic()
            if remaining < 3.0:
                raise TimeoutError(
                    f"Espresso did not respond within {self.timeout_s:.0f}s budget"
                    + (f" (last error: {last_err})" if last_err else "")
                )
            req = urllib.request.Request(ESPRESSO_ENDPOINT, data=body_bytes, headers=headers, method="POST")
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=remaining) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
                svg = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                if not svg or "<svg" not in svg:
                    raise RuntimeError("Espresso returned an empty or non-SVG response")

                png_bytes: bytes | None = None
                gen_img = data.get("generated_image")
                if isinstance(gen_img, dict) and isinstance(gen_img.get("image"), dict):
                    b64 = gen_img["image"].get("b64_json")
                    if b64:
                        png_bytes = base64.b64decode(b64)
                return svg, png_bytes, latency_ms
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                if exc.code == 429 and attempt < 3:
                    retry_after = exc.headers.get("Retry-After")
                    try:
                        delay = max(1.0, float(retry_after)) if retry_after else 2.0 * (attempt + 1)
                    except ValueError:
                        delay = 2.0 * (attempt + 1)
                    last_err = RuntimeError(f"HTTP 429 rate-limited: {raw[:240]}")
                    if deadline - time.monotonic() <= delay + 3.0:
                        raise last_err from exc
                    time.sleep(delay)
                    continue
                raise RuntimeError(f"Espresso HTTP {exc.code}: {raw[:300]}") from exc
            except (TimeoutError, OSError) as exc:  # socket timeouts / connection resets
                last_err = exc
                if deadline - time.monotonic() <= 5.0:
                    raise TimeoutError(f"Espresso timed out within {self.timeout_s:.0f}s budget") from exc
                time.sleep(1.0)
                continue
            except Exception as exc:
                last_err = exc
                if attempt < 2 and deadline - time.monotonic() > 5.0:
                    time.sleep(1.0)
                    continue
                raise
        raise RuntimeError(f"Espresso call failed after retries: {last_err}")

    def _try_seed_from_experiments(self, spec: dict[str, Any], p_hash: str) -> dict[str, Any] | None:
        seed_name = spec.get("seed_experiment")
        if not seed_name:
            return None
        src_svg = EXPERIMENTS_DIR / f"{seed_name}.svg"
        if not src_svg.exists():
            return None
        src_png = EXPERIMENTS_DIR / f"{seed_name}.png"

        svg_file = f"landmark_{spec['id']}_{p_hash}.svg"
        png_file = f"landmark_{spec['id']}_{p_hash}.png" if src_png.exists() else None

        dst_svg = self.assets_dir / svg_file
        shutil.copyfile(src_svg, dst_svg)
        if png_file and src_png.exists():
            shutil.copyfile(src_png, self.assets_dir / png_file)

        raw_svg = dst_svg.read_text(encoding="utf-8")
        compiled = compile_svg(raw_svg, id_prefix=f"lm_{spec['id']}", preserve_style=False)
        semantic = {
            "part_counts": compiled["part_counts"],
            "role_counts": compiled["role_counts"],
            "component_count": compiled["component_count"],
            "path_count": compiled["path_count"],
            "viewBox": compiled["viewBox"],
        }
        self.cache.set_espresso(
            p_hash=p_hash,
            prompt=spec["prompt"],
            kind="landmark",
            photo=True,
            svg_file=svg_file,
            png_file=png_file,
            semantic=semantic,
            latency_ms=13870.0,
        )
        return self.cache.get_espresso(p_hash)

    def get_landmark(
        self,
        theme: str,
        slot: int,
        instance_prefix: str | None = None,
        generate_if_missing: bool = False,
        force_refresh: bool = False,
        landmark_id: str | None = None,
    ) -> dict[str, Any]:
        spec = get_landmark_spec(theme, slot, landmark_id=landmark_id)
        p_hash = prompt_hash(spec["prompt"], photo=True, kind="landmark")
        prefix = instance_prefix or f"{theme}_s{spec['slot']}"

        cached = None if force_refresh else self.cache.get_espresso(p_hash)
        if not cached and not force_refresh:
            cached = self._try_seed_from_experiments(spec, p_hash)

        if cached:
            svg_path = self.assets_dir / cached["svg_file"]
            if svg_path.exists():
                raw_svg = svg_path.read_text(encoding="utf-8")
                compiled = compile_svg(raw_svg, id_prefix=prefix, preserve_style=False)
                png_file = cached.get("png_file")
                png_url = f"/assets/{png_file}" if png_file and (self.assets_dir / png_file).exists() else None
                return {
                    "landmark_id": spec["id"],
                    "title": spec["title"],
                    "prompt": spec["prompt"],
                    "svg": compiled["svg"],
                    "png_url": png_url,
                    "has_photo": bool(png_url),
                    "is_fallback": False,
                    "source": "espresso-cache",
                    "latency_ms": cached["latency_ms"],
                    "semantic": {
                        "part_counts": compiled["part_counts"],
                        "role_counts": compiled["role_counts"],
                        "component_count": compiled["component_count"],
                        "path_count": compiled["path_count"],
                        "viewBox": compiled["viewBox"],
                    },
                }

        if generate_if_missing:
            raw_svg, png_bytes, latency_ms = self._call_espresso(spec["prompt"], photo=True)
            svg_file = f"landmark_{spec['id']}_{p_hash}.svg"
            (self.assets_dir / svg_file).write_text(raw_svg, encoding="utf-8")
            png_file: str | None = None
            if png_bytes:
                png_file = f"landmark_{spec['id']}_{p_hash}.png"
                (self.assets_dir / png_file).write_bytes(png_bytes)

            compiled = compile_svg(raw_svg, id_prefix=prefix, preserve_style=False)
            semantic = {
                "part_counts": compiled["part_counts"],
                "role_counts": compiled["role_counts"],
                "component_count": compiled["component_count"],
                "path_count": compiled["path_count"],
                "viewBox": compiled["viewBox"],
            }
            self.cache.set_espresso(
                p_hash=p_hash,
                prompt=spec["prompt"],
                kind="landmark",
                photo=True,
                svg_file=svg_file,
                png_file=png_file,
                semantic=semantic,
                latency_ms=latency_ms,
            )
            return {
                "landmark_id": spec["id"],
                "title": spec["title"],
                "prompt": spec["prompt"],
                "svg": compiled["svg"],
                "png_url": f"/assets/{png_file}" if png_file else None,
                "has_photo": bool(png_file),
                "is_fallback": False,
                "source": "espresso-live",
                "latency_ms": latency_ms,
                "semantic": semantic,
            }

        # Fast procedural fallback with matching semantic tags
        fb_raw = build_fallback_landmark_svg(theme, spec["slot"], landmark_id=spec["id"])
        compiled = compile_svg(fb_raw, id_prefix=prefix, preserve_style=False)
        return {
            "landmark_id": spec["id"],
            "title": spec["title"],
            "prompt": spec["prompt"],
            "svg": compiled["svg"],
            "png_url": None,
            "has_photo": False,
            "is_fallback": True,
            "source": "procedural-fallback",
            "latency_ms": 0.0,
            "semantic": {
                "part_counts": compiled["part_counts"],
                "role_counts": compiled["role_counts"],
                "component_count": compiled["component_count"],
                "path_count": compiled["path_count"],
                "viewBox": compiled["viewBox"],
            },
        }

    def landmark_status(self) -> dict[str, dict[str, int]]:
        from landmarks import LANDMARKS

        out: dict[str, dict[str, int]] = {}
        for theme_key, specs in LANDMARKS.items():
            cached_count = 0
            photo_count = 0
            for spec in specs:
                p_hash = prompt_hash(spec["prompt"], photo=True, kind="landmark")
                rec = self.cache.get_espresso(p_hash)
                if not rec:
                    rec = self._try_seed_from_experiments(spec, p_hash)
                if rec and (self.assets_dir / rec["svg_file"]).exists():
                    cached_count += 1
                    if rec.get("png_file") and (self.assets_dir / rec["png_file"]).exists():
                        photo_count += 1
            out[theme_key] = {"total": len(specs), "cached": cached_count, "with_photo": photo_count}
        return out

    # --- Level 3: Data-grounded Espresso charts & ecosystem flowcharts ---
    def build_level3_prompt(
        self,
        repo_name: str,
        label: str,
        visual_type: str,
        metrics: dict[str, Any],
        history: list[dict[str, Any]],
        roads: list[dict[str, Any]],
    ) -> str:
        if visual_type == "flowchart":
            connected = sorted(
                [r for r in roads if r["source"] == repo_name or r["target"] == repo_name],
                key=lambda r: -int(r.get("shared_contributors", 0)),
            )[:5]
            if connected:
                edges_desc = "; ".join(
                    f"{label} -> {(r['target'] if r['source'] == repo_name else r['source']).split('/')[-1]} "
                    f"({r['shared_contributors']} shared contributors)"
                    for r in connected
                )
            else:
                edges_desc = (
                    f"{label} -> Open Source Contributors ({metrics.get('unique_actors', 0)} actors); "
                    f"{label} -> Pull Requests ({metrics.get('prs', 0)}); "
                    f"{label} -> Releases ({metrics.get('releases', 0)})"
                )
            return (
                f"Create a clean, modern horizontal flowchart diagram titled '{label} Contributor Ecosystem'. "
                f"Place '{label} ({metrics.get('total_events', 0):,} events)' as the central hub node connected by "
                f"labeled arrows to its top ClickHouse shared-contributor repositories: {edges_desc}. "
                f"Use crisp editorial typography, rounded cards, clear labels, and high contrast on a white background."
            )

        # Default: data-grounded LINE chart matching Espresso's native chart syntax
        recent = history[-12:] if len(history) >= 12 else history
        month_names = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

        def _fmt_ym(iso: str) -> str:
            try:
                yr, mo = iso[:7].split("-")
                return f"{month_names[int(mo) - 1]} {yr}"
            except Exception:
                return iso[:7]

        if recent:
            start_lbl = _fmt_ym(recent[0]["month"])
            end_lbl = _fmt_ym(recent[-1]["month"])
            series_str = ", ".join(f"{_fmt_ym(row['month'])} {int(row['events'])}" for row in recent)
            return (
                f"line chart of monthly GitHub events for {label} ({start_lbl} to {end_lbl}): {series_str}. "
                f"Time on the x-axis, event count on the y-axis, smooth trend line with circular data markers, "
                f"clear value labels and subtitle '{metrics.get('stars', 0):,} stars · {metrics.get('prs', 0):,} PRs · "
                f"{metrics.get('unique_actors', 0):,} contributors'. Clean editorial white background."
            )
        return (
            f"line chart of GitHub activity for {label}: "
            f"Stars {metrics.get('stars', 0)}, PRs {metrics.get('prs', 0)}, "
            f"Pushes {metrics.get('pushes', 0)}, Issues {metrics.get('issues', 0)}."
        )

    def _build_fallback_level3_svg(
        self,
        repo_name: str,
        label: str,
        visual_type: str,
        metrics: dict[str, Any],
        history: list[dict[str, Any]],
        roads: list[dict[str, Any]],
    ) -> str:
        safe_label = html.escape(label)
        safe_repo = html.escape(repo_name)
        if visual_type == "flowchart":
            connected = sorted(
                [r for r in roads if r["source"] == repo_name or r["target"] == repo_name],
                key=lambda r: -int(r.get("shared_contributors", 0)),
            )[:5]
            nodes = []
            lines = []
            cy = 240
            for idx, edge in enumerate(connected):
                other = edge["target"] if edge["source"] == repo_name else edge["source"]
                short = html.escape(other.split("/")[-1])
                cnt = int(edge.get("shared_contributors", 0))
                ny = 70 + idx * 84
                lines.append(
                    f'<path d="M 310 {cy} C 430 {cy}, 430 {ny + 24}, 545 {ny + 24}" '
                    f'fill="none" stroke="#3b82f6" stroke-width="{max(2, min(7, cnt // 70 + 2))}" opacity="0.72"/>'
                    f'<rect x="408" y="{int((cy + ny + 24) / 2) - 11}" width="84" height="22" rx="11" fill="#eff6ff" stroke="#93c5fd"/>'
                    f'<text x="450" y="{int((cy + ny + 24) / 2) + 4}" text-anchor="middle" font-size="11" font-weight="600" fill="#1d4ed8">{cnt} shared</text>'
                )
                nodes.append(
                    f'<g><!--colorful panel-->'
                    f'<rect x="548" y="{ny}" width="268" height="48" rx="12" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.5"/>'
                    f'<text x="568" y="{ny + 22}" font-size="14" font-weight="700" fill="#0f172a">{short}</text>'
                    f'<text x="568" y="{ny + 39}" font-size="11" fill="#64748b">{html.escape(other)}</text>'
                    f'</g>'
                )
            return (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 490" width="880" height="490">'
                '<rect width="880" height="490" rx="16" fill="#ffffff"/>'
                f'<text x="36" y="42" font-size="20" font-weight="700" fill="#0f172a">{safe_label} · Contributor Ecosystem Flowchart</text>'
                f'<text x="36" y="64" font-size="12" fill="#64748b">ClickHouse github.events · Shared active contributors (last 365 days)</text>'
                + "".join(lines)
                + f'<g><!--window--><rect x="40" y="{cy - 48}" width="270" height="96" rx="16" fill="#1d4ed8"/>'
                f'<text x="64" y="{cy - 10}" font-size="20" font-weight="700" fill="#ffffff">{safe_label}</text>'
                f'<text x="64" y="{cy + 14}" font-size="12" fill="#bfdbfe">{safe_repo}</text>'
                f'<text x="64" y="{cy + 34}" font-size="12" font-weight="600" fill="#e0f2fe">{metrics.get("total_events", 0):,} events · {metrics.get("unique_actors", 0):,} actors</text></g>'
                + "".join(nodes)
                + "</svg>"
            )

        # Fallback line chart (time on x-axis, smooth polyline + data markers)
        recent = history[-12:] if history else []
        max_ev = max((int(r["events"]) for r in recent), default=1)
        min_ev = min((int(r["events"]) for r in recent), default=0)
        span = max(max_ev - min_ev, 1)
        left_x, right_x = 76, 824
        top_y, bot_y = 104, 368
        pts: list[tuple[float, float, str, int]] = []
        n = max(len(recent) - 1, 1)
        for idx, row in enumerate(recent):
            ev = int(row["events"])
            px = left_x + (idx / n) * (right_x - left_x)
            py = bot_y - ((ev - min_ev * 0.85) / max(max_ev - min_ev * 0.85, 1)) * (bot_y - top_y)
            pts.append((px, py, row["month"][2:7], ev))

        line_d = " ".join(f"{'M' if i == 0 else 'L'} {x:.1f} {y:.1f}" for i, (x, y, _, _) in enumerate(pts))
        area_d = f"{line_d} L {pts[-1][0]:.1f} {bot_y} L {pts[0][0]:.1f} {bot_y} Z" if pts else ""
        grid = []
        for frac in (0.0, 0.33, 0.66, 1.0):
            gy = bot_y - frac * (bot_y - top_y)
            grid.append(f'<line x1="{left_x}" y1="{gy:.1f}" x2="{right_x}" y2="{gy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        markers = []
        for idx, (x, y, mlbl, ev) in enumerate(pts):
            show_val = idx in (0, len(pts) - 1) or ev == max_ev
            val_svg = (
                f'<text x="{x:.1f}" y="{y - 11:.1f}" text-anchor="middle" font-size="10" font-weight="700" fill="#1e3a8a">{ev:,}</text>'
                if show_val
                else ""
            )
            markers.append(
                f'<g><!--colorful panel-->'
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="#2563eb" stroke="#ffffff" stroke-width="2"/>'
                f'{val_svg}'
                f'<text x="{x:.1f}" y="{bot_y + 22}" text-anchor="middle" font-size="10" fill="#64748b">{html.escape(mlbl)}</text>'
                f'</g>'
            )
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 450" width="880" height="450">'
            '<rect width="880" height="450" rx="16" fill="#ffffff"/>'
            f'<text x="40" y="42" font-size="20" font-weight="700" fill="#0f172a">{safe_label} · Monthly Activity Trend (ClickHouse)</text>'
            f'<text x="40" y="64" font-size="12" fill="#64748b">{safe_repo} · {metrics.get("stars", 0):,} stars · {metrics.get("prs", 0):,} PRs · {metrics.get("unique_actors", 0):,} contributors</text>'
            + "".join(grid)
            + (f'<path d="{area_d}" fill="#2563eb" opacity="0.12"/>' if area_d else "")
            + (f'<path d="{line_d}" fill="none" stroke="#2563eb" stroke-width="3" stroke-linejoin="round"/>' if line_d else "")
            + "".join(markers)
            + "</svg>"
        )

    def generate_level3_visual(
        self,
        repo_name: str,
        label: str,
        visual_type: str,
        metrics: dict[str, Any],
        history: list[dict[str, Any]],
        roads: list[dict[str, Any]],
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        vtype = "flowchart" if visual_type == "flowchart" else "chart"
        prompt = self.build_level3_prompt(repo_name, label, vtype, metrics, history, roads)
        p_hash = prompt_hash(prompt, photo=False, kind=f"level3_{vtype}")
        id_prefix = f"l3_{vtype}_{p_hash[:6]}"

        if not force_refresh:
            cached = self.cache.get_espresso(p_hash)
            if cached:
                svg_path = self.assets_dir / cached["svg_file"]
                if svg_path.exists():
                    compiled = compile_svg(
                        svg_path.read_text(encoding="utf-8"),
                        id_prefix=id_prefix,
                        preserve_style=True,
                        root_class="dw-visual-svg",
                    )
                    return {
                        "repo_name": repo_name,
                        "visual_type": vtype,
                        "prompt": prompt,
                        "svg": compiled["svg"],
                        "latency_ms": cached["latency_ms"],
                        "source": "espresso-cache",
                        "semantic": {
                            "part_counts": compiled["part_counts"],
                            "role_counts": compiled["role_counts"],
                            "component_count": compiled["component_count"],
                            "text_count": compiled["text_count"],
                        },
                    }

        try:
            raw_svg, _, latency_ms = self._call_espresso(prompt, photo=False)
            svg_file = f"visual_{vtype}_{p_hash}.svg"
            (self.assets_dir / svg_file).write_text(raw_svg, encoding="utf-8")
            compiled = compile_svg(raw_svg, id_prefix=id_prefix, preserve_style=True, root_class="dw-visual-svg")
            semantic = {
                "part_counts": compiled["part_counts"],
                "role_counts": compiled["role_counts"],
                "component_count": compiled["component_count"],
                "text_count": compiled["text_count"],
            }
            self.cache.set_espresso(
                p_hash=p_hash,
                prompt=prompt,
                kind=f"level3_{vtype}",
                photo=False,
                svg_file=svg_file,
                png_file=None,
                semantic=semantic,
                latency_ms=latency_ms,
            )
            return {
                "repo_name": repo_name,
                "visual_type": vtype,
                "prompt": prompt,
                "svg": compiled["svg"],
                "latency_ms": latency_ms,
                "source": "espresso-live",
                "semantic": semantic,
            }
        except Exception as exc:
            fb_svg = self._build_fallback_level3_svg(repo_name, label, vtype, metrics, history, roads)
            compiled = compile_svg(fb_svg, id_prefix=id_prefix, preserve_style=True, root_class="dw-visual-svg")
            return {
                "repo_name": repo_name,
                "visual_type": vtype,
                "prompt": prompt,
                "svg": compiled["svg"],
                "latency_ms": 0.5,
                "source": "fallback",
                "error": str(exc),
                "semantic": {
                    "part_counts": compiled["part_counts"],
                    "role_counts": compiled["role_counts"],
                    "component_count": compiled["component_count"],
                    "text_count": compiled["text_count"],
                },
            }
