"""
Tavily API client for data-anchored, concise "Why is it trending?" engineering briefings
with SQLite caching, HTML stripping, bullet formatting, and offline fallbacks.
Uses Python stdlib only.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

import ratelimit
from cache_store import CacheStore, load_dotenv

TAVILY_ENDPOINT = "https://api.tavily.com/search"

_TAG_RE = re.compile(r"<[^>]+>")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WS_RE = re.compile(r"\s+")
_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_FILLER_RE = re.compile(
    r"\b(?:market\s+size|cagr|billion\s+by\s+20\d\d|market\s+share|forecast\s+period|industry\s+report|"
    r"global\s+market|projected\s+to\s+grow|compound\s+annual)\b",
    re.IGNORECASE,
)

FALLBACK_BULLETS: dict[str, list[str]] = {
    "pytorch/pytorch": [
        "torch.compile, FlexAttention, and FP8/FP4 kernel support drive steady core PR and commit velocity.",
        "Tight co-development with Triton and vLLM keeps PyTorch as the default compiler and training foundation.",
        "Active release cycles target Blackwell/Hopper optimizations and distributed FSDP2 scaling.",
    ],
    "huggingface/transformers": [
        "Day-zero implementations of new open-weight LLMs and vision-language models anchor high PR and star volume.",
        "Continuous modularization of attention backends, quantization hooks, and serving integrations drives contributor growth.",
        "Acts as the central hub connecting Diffusers, PEFT, Accelerate, and production inference engines.",
    ],
    "vllm-project/vllm": [
        "V1 engine rewrite, PagedAttention KV-cache improvements, and speculative decoding fueled surging PR velocity.",
        "Rapid day-one support for frontier open models and multimodal serving attracts contributors across PyTorch and SGLang.",
        "Enterprise GPU deployment and disaggregated prefill-decode work sustain strong momentum.",
    ],
    "ggml-org/llama.cpp": [
        "Migration to the ggml-org umbrella plus rapid GGUF quantization and new model architectures drove sustained activity.",
        "Cross-hardware backend improvements (Apple Silicon Metal, CUDA, Vulkan, SYCL, CPU) keep commit cadence high.",
        "Serves as the core local inference engine shared by Ollama and desktop AI runtimes.",
    ],
    "tensorflow/tensorflow": [
        "Maintains large-scale enterprise production pipelines, XLA compiler updates, and LiteRT mobile/edge deployments.",
        "Steady maintenance commits and security releases reflect a mature, stabilized contributor footprint.",
    ],
    "langchain-ai/langchain": [
        "Shift toward LangGraph stateful multi-agent workflows and structured tool-calling drove major package updates.",
        "Ecosystem integrations across LLM providers, MCP tools, and observability keep PR and issue traffic active.",
    ],
    "huggingface/diffusers": [
        "Rapid pipeline additions for Flux, Wan, and video diffusion models with LoRA and quantization support.",
        "Shared maintainer overlap with Transformers keeps multimodal generative tooling tightly aligned.",
    ],
    "huggingface/datasets": [
        "Streaming Apache Arrow/Parquet loaders and Hub dataset viewer upgrades power large-scale LLM pretraining and evals.",
        "Maintains high contributor overlap with Transformers and Tokenizers.",
    ],
    "huggingface/tokenizers": [
        "High-throughput Rust BPE/Unigram tokenization updates support expanding multilingual LLM vocabularies.",
        "Core dependency across Hugging Face libraries and production serving engines.",
    ],
    "huggingface/accelerate": [
        "Simplifies multi-GPU FSDP2, DeepSpeed, and mixed-precision training launches with minimal code changes.",
        "Closely co-maintained alongside Transformers and PEFT.",
    ],
    "huggingface/peft": [
        "Parameter-efficient fine-tuning (LoRA, QLoRA, DoRA, adapter merging) remains the default path for adapting open models.",
        "Frequent compatibility updates track new Transformers model architectures and quantization formats.",
    ],
    "ollama/ollama": [
        "One-command local model execution, structured JSON outputs, and multimodal vision support drove massive star growth.",
        "Shares deep low-level runtime overlap with llama.cpp for local GPU/CPU acceleration.",
    ],
    "sgl-project/sglang": [
        "RadixAttention prefix caching, constrained decoding, and disaggregated serving drove explosive contributor growth.",
        "Heavy contributor overlap with vLLM, PyTorch, and Triton accelerates kernel and model-serving parity.",
    ],
    "triton-lang/triton": [
        "Python-native GPU kernel compiler powering fused attention, FP8 ops, and PyTorch Inductor codegen.",
        "Core compiler infrastructure shared across PyTorch, vLLM, and SGLang engineering teams.",
    ],
    "ClickHouse/ClickHouse": [
        "Major releases expanded JSON type performance, Iceberg/Delta Lakehouse integration, parallel replicas, and vector search.",
        "High-velocity C++ engineering cadence maintains sub-second OLAP execution across multi-billion-row datasets.",
        "Deep ecosystem overlap with DuckDB, Apache Kafka, and Redis around streaming ingestion and analytical SQL.",
    ],
    "duckdb/duckdb": [
        "Rapid adoption of embedded vectorized SQL for Parquet, Iceberg, Arrow, and local AI/data workflows.",
        "Frequent extension ecosystem updates and SQL compatibility milestones keep community PRs and stars climbing.",
    ],
    "supabase/supabase": [
        "Expansions across Postgres branching, pgvector AI search, Realtime broadcast, and Edge Functions fuel developer adoption.",
        "Strong contributor overlap with core PostgreSQL and modern full-stack data tooling.",
    ],
    "postgres/postgres": [
        "PostgreSQL 17/18 engineering milestones deliver asynchronous I/O, vacuum speedups, JSON_TABLE, and logical replication improvements.",
        "Serves as the rock-solid transactional relational foundation beneath Supabase and modern cloud databases.",
    ],
    "redis/redis": [
        "Redis 8 milestones integrate vector sets, JSON, time-series, and probabilistic structures alongside core in-memory speed.",
        "Widely paired with ClickHouse and Kafka for low-latency caching and real-time feature serving.",
    ],
    "apache/kafka": [
        "KRaft-only Kafka 4.0 milestones remove ZooKeeper dependencies while introducing next-generation consumer group protocols and queues.",
        "Remains the dominant distributed event-streaming backbone feeding ClickHouse and real-time analytics pipelines.",
    ],
}


def clean_text(raw: str) -> str:
    """Decode HTML entities, strip any HTML tags or markdown links, and normalize whitespace."""
    if not raw:
        return ""
    # Unescape twice in case upstream double-encoded entities (e.g. &amp;lt;b&amp;gt;)
    text = html.unescape(html.unescape(str(raw)))
    text = _TAG_RE.sub(" ", text)
    text = _MD_LINK_RE.sub(r"\1", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = _WS_RE.sub(" ", text).strip()
    return text


def _trim_bullet(text: str, max_len: int = 165) -> str:
    cleaned = clean_text(text).lstrip("-•*0123456789.) ").strip()
    if len(cleaned) <= max_len:
        return cleaned
    cut = cleaned[: max_len - 1].rsplit(" ", 1)[0].rstrip(",;:")
    return cut + "…"


def extract_concise_bullets(
    answer: str,
    results: list[dict[str, Any]],
    repo_name: str,
    label: str,
    metrics: dict[str, Any] | None = None,
    peak_month: str | None = None,
    latest_month: str | None = None,
) -> list[str]:
    candidates: list[str] = []

    clean_ans = clean_text(answer)
    if clean_ans:
        for sent in _SENT_SPLIT_RE.split(clean_ans):
            s = sent.strip()
            if len(s) >= 28 and not _FILLER_RE.search(s):
                candidates.append(s)

    for item in results:
        snip = clean_text(item.get("snippet", ""))
        if not snip:
            continue
        for sent in _SENT_SPLIT_RE.split(snip):
            s = sent.strip()
            if len(s) >= 32 and not _FILLER_RE.search(s):
                candidates.append(s)
                break

    # Deduplicate near-identical bullets while preserving order
    bullets: list[str] = []
    seen_prefixes: set[str] = set()
    for c in candidates:
        b = _trim_bullet(c)
        key = b[:42].lower()
        if key in seen_prefixes or len(b) < 24:
            continue
        seen_prefixes.add(key)
        bullets.append(b)
        if len(bullets) >= 3:
            break

    if not bullets:
        fb = FALLBACK_BULLETS.get(repo_name)
        if fb:
            bullets = list(fb[:3])
        else:
            m = metrics or {}
            growth_pct = round(float(m.get("growth_ratio", 0.0)) * 100.0, 1)
            bullets = [
                f"{label} ({repo_name}) logged {int(m.get('total_events', 0)):,} GitHub events "
                f"and {int(m.get('unique_actors', 0)):,} unique contributors over the 12-month window.",
                f"Recent complete-month momentum (Mar–May 2026 vs Dec–Feb 2026): {growth_pct:+.1f}%"
                + (f", peaking in {peak_month}." if peak_month else "."),
            ]
    elif len(bullets) < 3 and peak_month:
        m = metrics or {}
        if m.get("total_events"):
            growth_pct = round(float(m.get("growth_ratio", 0.0)) * 100.0, 1)
            bullets.append(
                f"ClickHouse telemetry: {int(m['total_events']):,} events (Jun 2025–May 2026), "
                f"peaking in {peak_month} ({growth_pct:+.1f}% Mar–May vs Dec–Feb)."
            )

    return bullets[:3]


class TavilyClient:
    def __init__(self, cache: CacheStore | None = None, allow_network: bool = True) -> None:
        load_dotenv()
        self.api_key = os.environ.get("TAVILY_API_KEY", "").strip()
        self.cache = cache or CacheStore()
        self.allow_network = allow_network

    def build_query(self, repo_name: str, peak_month: str | None = None, latest_month: str | None = None) -> str:
        months = [m for m in (peak_month, latest_month) if m]
        month_clause = " ".join(dict.fromkeys(months)) if months else "2026"
        return (
            f"{repo_name} GitHub major releases engineering milestones notable updates "
            f"{month_clause}"
        )

    def explain_repo(
        self,
        repo_name: str,
        label: str,
        metrics: dict[str, Any] | None = None,
        peak_month: str | None = None,
        latest_month: str | None = None,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        query = self.build_query(repo_name, peak_month=peak_month, latest_month=latest_month)
        cache_key = "tavily_v3:" + hashlib.sha256(f"{repo_name.lower()}|{peak_month or ''}".encode("utf-8")).hexdigest()[:16]

        if not force_refresh:
            cached = self.cache.get_tavily(cache_key)
            if cached:
                return {**cached, "source": "cache"}

        gate_err: str | None = None
        if self.allow_network and self.api_key:
            try:
                ratelimit.check_paid()
            except ratelimit.RateLimitError as exc:
                gate_err = str(exc)
        if gate_err:
            err_msg = gate_err
        elif self.allow_network and self.api_key:
            payload = {
                "api_key": self.api_key,
                "query": query,
                "search_depth": "basic",
                "include_answer": True,
                "max_results": 4,
            }
            req = urllib.request.Request(
                TAVILY_ENDPOINT,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            t0 = time.monotonic()
            try:
                with urllib.request.urlopen(req, timeout=25) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
                results = [
                    {
                        "title": clean_text(item.get("title", "")) or str(item.get("url", "")),
                        "url": str(item.get("url", "")),
                        "snippet": clean_text(item.get("content", ""))[:220],
                    }
                    for item in (body.get("results") or [])[:4]
                ]
                raw_answer = clean_text(body.get("answer") or "")
                bullets = extract_concise_bullets(
                    answer=raw_answer,
                    results=results,
                    repo_name=repo_name,
                    label=label,
                    metrics=metrics,
                    peak_month=peak_month,
                    latest_month=latest_month,
                )
                out = {
                    "repo_name": repo_name,
                    "label": label,
                    "query": query,
                    "peak_month": peak_month,
                    "latest_month": latest_month,
                    "bullets": bullets,
                    "answer": " ".join(bullets),
                    "results": results,
                    "elapsed_ms": elapsed_ms,
                    "source": "tavily",
                }
                self.cache.set_tavily(cache_key, query, out)
                return out
            except Exception as exc:
                err_msg = str(exc)
            else:
                err_msg = None
        else:
            err_msg = "Offline mode or TAVILY_API_KEY not set"

        bullets = extract_concise_bullets(
            answer="",
            results=[],
            repo_name=repo_name,
            label=label,
            metrics=metrics,
            peak_month=peak_month,
            latest_month=latest_month,
        )
        return {
            "repo_name": repo_name,
            "label": label,
            "query": query,
            "peak_month": peak_month,
            "latest_month": latest_month,
            "bullets": bullets,
            "answer": " ".join(bullets),
            "results": [
                {
                    "title": f"{repo_name} Releases & Changelog",
                    "url": f"https://github.com/{repo_name}/releases",
                    "snippet": "Official GitHub releases, engineering updates, and contributor pull requests.",
                }
            ],
            "elapsed_ms": 0.2,
            "source": "fallback",
            "note": err_msg,
        }
