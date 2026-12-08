"""
Scene specifications, 3-level rabbit-hole hierarchy, isometric placement coordinates,
and re-exported landmark prompts & fallback snapshot helpers.
"""

from __future__ import annotations

import zlib

import json
from pathlib import Path
from typing import Any

from landmarks import LANDMARKS, THEMES, all_landmark_specs, build_fallback_landmark_svg, get_landmark_spec, prompt_hash

BASE_DIR = Path(__file__).resolve().parent
FALLBACK_DATA_PATH = BASE_DIR / "fallback_data.json"

# Isometric stage coordinate slots on a 1280 x 780 canvas.
# Carefully staggered in depth (y ascending = back-to-front painter's order) so
# landmarks never occlude one another and roads have graceful sightlines.
ISO_SLOTS: list[dict[str, int]] = [
    {"x": 640, "y": 235},  # 0: North Crown (central flagship)
    {"x": 355, "y": 320},  # 1: Northwest Plaza
    {"x": 925, "y": 320},  # 2: Northeast Plaza
    {"x": 270, "y": 495},  # 3: Southwest District
    {"x": 640, "y": 540},  # 4: South Central Square
    {"x": 1005, "y": 495}, # 5: Southeast District
    # Extra slots for user-added custom GitHub repos
    {"x": 455, "y": 645},  # 6: Custom South-West
    {"x": 825, "y": 645},  # 7: Custom South-East
    {"x": 640, "y": 140},  # 8: Custom Far-North
]

# Repo aliases in ClickHouse github.events (e.g., llama.cpp migrated orgs in 2025)
REPO_ALIASES: dict[str, list[str]] = {
    "ggml-org/llama.cpp": ["ggml-org/llama.cpp", "ggerganov/llama.cpp"],
}

SCENE_ALIASES: dict[str, str] = {
    "pytorch-inference": "inference-stack",
    "databases": "database-ecosystem",
    "database-kingdom": "database-ecosystem",
}

ROOT_WORLDS: list[str] = ["ai-ecosystem", "database-ecosystem"]

SCENES: dict[str, dict[str, Any]] = {
    "ai-ecosystem": {
        "id": "ai-ecosystem",
        "title": "AI Ecosystem",
        "subtitle": "Open-source AI infrastructure ranked by live ClickHouse GitHub telemetry",
        "level": 1,
        "parent_scene": None,
        "parent_repo": None,
        "breadcrumbs": [
            {"scene_id": "ai-ecosystem", "label": "AI Ecosystem"},
        ],
        "entities": [
            {
                "repo_name": "pytorch/pytorch",
                "label": "PyTorch",
                "role": "Core Training Framework",
                "landmark_slot": 0,
                "iso_slot": 0,
                "child_scene": "inference-stack",
                "child_label": "Inference Stack",
                "tagline": "Foundational tensor & compiler engine powering modern AI",
            },
            {
                "repo_name": "huggingface/transformers",
                "label": "Hugging Face",
                "role": "Model Hub & Transformers",
                "landmark_slot": 1,
                "iso_slot": 1,
                "child_scene": "huggingface",
                "child_label": "Hugging Face District",
                "tagline": "Universal model architecture library and open-weight hub",
            },
            {
                "repo_name": "vllm-project/vllm",
                "label": "vLLM",
                "role": "High-Throughput Serving",
                "landmark_slot": 2,
                "iso_slot": 2,
                "child_scene": "inference-stack",
                "child_label": "Inference Stack",
                "tagline": "PagedAttention serving engine for production LLMs",
            },
            {
                "repo_name": "ggml-org/llama.cpp",
                "label": "llama.cpp",
                "role": "Edge & Local Inference",
                "landmark_slot": 3,
                "iso_slot": 3,
                "child_scene": "inference-stack",
                "child_label": "Inference Stack",
                "tagline": "C/C++ quantized inference across laptops, CPUs, and GPUs",
            },
            {
                "repo_name": "tensorflow/tensorflow",
                "label": "TensorFlow",
                "role": "Production ML Platform",
                "landmark_slot": 4,
                "iso_slot": 4,
                "child_scene": None,
                "child_label": None,
                "tagline": "End-to-end production machine learning & edge deployment",
            },
            {
                "repo_name": "langchain-ai/langchain",
                "label": "LangChain",
                "role": "Agent Orchestration",
                "landmark_slot": 5,
                "iso_slot": 5,
                "child_scene": None,
                "child_label": None,
                "tagline": "Composable chains, tool calling, and agentic workflows",
            },
        ],
    },
    "huggingface": {
        "id": "huggingface",
        "title": "Hugging Face",
        "subtitle": "Inside the Hugging Face open-source model & data neighborhood",
        "level": 2,
        "parent_scene": "ai-ecosystem",
        "parent_repo": "huggingface/transformers",
        "breadcrumbs": [
            {"scene_id": "ai-ecosystem", "label": "AI Ecosystem"},
            {"scene_id": "huggingface", "label": "Hugging Face"},
        ],
        "entities": [
            {
                "repo_name": "huggingface/transformers",
                "label": "Transformers",
                "role": "Core Model Architecture",
                "landmark_slot": 1,
                "iso_slot": 0,
                "child_scene": None,
                "child_label": None,
                "tagline": "State-of-the-art pretrained vision, language, and audio models",
            },
            {
                "repo_name": "huggingface/diffusers",
                "label": "Diffusers",
                "role": "Generative Diffusion",
                "landmark_slot": 2,
                "iso_slot": 1,
                "child_scene": None,
                "child_label": None,
                "tagline": "Modular diffusion pipelines for image, video, and 3D synthesis",
            },
            {
                "repo_name": "huggingface/datasets",
                "label": "Datasets",
                "role": "Streaming Data Engine",
                "landmark_slot": 3,
                "iso_slot": 2,
                "child_scene": None,
                "child_label": None,
                "tagline": "Zero-copy Apache Arrow datasets and streaming evaluation",
            },
            {
                "repo_name": "huggingface/tokenizers",
                "label": "Tokenizers",
                "role": "Rust Fast Tokenization",
                "landmark_slot": 4,
                "iso_slot": 3,
                "child_scene": None,
                "child_label": None,
                "tagline": "Ultra-fast Rust BPE and WordPiece tokenizers for LLMs",
            },
            {
                "repo_name": "huggingface/accelerate",
                "label": "Accelerate",
                "role": "Distributed Launch",
                "landmark_slot": 0,
                "iso_slot": 4,
                "child_scene": None,
                "child_label": None,
                "tagline": "Seamless multi-GPU, TPU, FSDP, and DeepSpeed orchestration",
            },
            {
                "repo_name": "huggingface/peft",
                "label": "PEFT",
                "role": "LoRA & Fine-Tuning",
                "landmark_slot": 5,
                "iso_slot": 5,
                "child_scene": None,
                "child_label": None,
                "tagline": "Parameter-efficient fine-tuning with LoRA, QLoRA, and adapters",
            },
        ],
    },
    "inference-stack": {
        "id": "inference-stack",
        "title": "Inference Stack",
        "subtitle": "Inside the PyTorch, kernel compiler, and high-speed LLM serving stack",
        "level": 2,
        "parent_scene": "ai-ecosystem",
        "parent_repo": "pytorch/pytorch",
        "breadcrumbs": [
            {"scene_id": "ai-ecosystem", "label": "AI Ecosystem"},
            {"scene_id": "inference-stack", "label": "Inference Stack"},
        ],
        "entities": [
            {
                "repo_name": "pytorch/pytorch",
                "label": "PyTorch",
                "role": "Tensor & Compiler Core",
                "landmark_slot": 0,
                "iso_slot": 0,
                "child_scene": None,
                "child_label": None,
                "tagline": "torch.compile, autograd, and distributed GPU execution",
            },
            {
                "repo_name": "vllm-project/vllm",
                "label": "vLLM",
                "role": "PagedAttention Engine",
                "landmark_slot": 2,
                "iso_slot": 1,
                "position_override": {"x": 370, "y": 292},
                "child_scene": None,
                "child_label": None,
                "tagline": "High-throughput KV-cache paging and speculative decoding",
            },
            {
                "repo_name": "ggml-org/llama.cpp",
                "label": "llama.cpp",
                "role": "GGUF Local Runtime",
                "landmark_slot": 3,
                "iso_slot": 2,
                "child_scene": None,
                "child_label": None,
                "tagline": "Portable quantized model inference from Apple Silicon to CUDA",
            },
            {
                "repo_name": "ollama/ollama",
                "label": "Ollama",
                "role": "Local Model Runner",
                "landmark_slot": 1,
                "iso_slot": 3,
                "position_override": {"x": 244, "y": 518},
                "child_scene": None,
                "child_label": None,
                "tagline": "One-command developer runtime for local open-weight models",
            },
            {
                "repo_name": "sgl-project/sglang",
                "label": "SGLang",
                "role": "RadixAttention Serving",
                "landmark_slot": 5,
                "iso_slot": 4,
                "child_scene": None,
                "child_label": None,
                "tagline": "Structured generation runtime with prefix-sharing RadixAttention",
            },
            {
                "repo_name": "triton-lang/triton",
                "label": "Triton",
                "role": "GPU Kernel Compiler",
                "landmark_slot": 4,
                "iso_slot": 5,
                "child_scene": None,
                "child_label": None,
                "tagline": "Python-native GPU language for fused attention and custom ops",
            },
        ],
    },
    "database-ecosystem": {
        "id": "database-ecosystem",
        "title": "Database Kingdom",
        "subtitle": "Open-source data infrastructure · ClickHouse, Postgres, DuckDB, Redis, Kafka & Supabase",
        "level": 1,
        "parent_scene": None,
        "parent_repo": None,
        "breadcrumbs": [
            {"scene_id": "database-ecosystem", "label": "Database Kingdom"},
        ],
        "entities": [
            {
                "repo_name": "ClickHouse/ClickHouse",
                "label": "ClickHouse",
                "role": "Real-Time OLAP Engine",
                "landmark_slot": 6,
                "landmark_id_city": "db_clickhouse_city",
                "landmark_id_medieval": "db_clickhouse_medieval",
                "iso_slot": 0,
                "child_scene": None,
                "child_label": None,
                "tagline": "Column-oriented SQL engine powering sub-second analytics over billions of rows",
            },
            {
                "repo_name": "duckdb/duckdb",
                "label": "DuckDB",
                "role": "In-Process Analytics",
                "landmark_slot": 3,
                "iso_slot": 1,
                "child_scene": None,
                "child_label": None,
                "tagline": "Embedded vectorized OLAP database for local Parquet, Iceberg, and Arrow",
            },
            {
                "repo_name": "supabase/supabase",
                "label": "Supabase",
                "role": "Open Postgres Platform",
                "landmark_slot": 5,
                "iso_slot": 2,
                "child_scene": None,
                "child_label": None,
                "tagline": "Developer-first Postgres backend with Auth, Realtime, Edge Functions, and pgvector",
            },
            {
                "repo_name": "postgres/postgres",
                "label": "PostgreSQL",
                "role": "Relational Foundation",
                "landmark_slot": 2,
                "iso_slot": 3,
                "child_scene": None,
                "child_label": None,
                "tagline": "Official GitHub read-only mirror (commits only; PRs & discussions live on pgsql-hackers)",
            },
            {
                "repo_name": "redis/redis",
                "label": "Redis",
                "role": "In-Memory Data Store",
                "landmark_slot": 4,
                "iso_slot": 4,
                "child_scene": None,
                "child_label": None,
                "tagline": "Ultra-low-latency in-memory cache, streams, and vector search engine",
            },
            {
                "repo_name": "apache/kafka",
                "label": "Apache Kafka",
                "role": "Distributed Streaming",
                "landmark_slot": 1,
                "iso_slot": 5,
                "child_scene": None,
                "child_label": None,
                "tagline": "High-throughput event streaming backbone for real-time data pipelines",
            },
        ],
    },
}


def resolve_scene_id(scene_id: str) -> str:
    canonical = SCENE_ALIASES.get(scene_id, scene_id)
    if canonical not in SCENES:
        raise KeyError(f"Unknown scene_id: {scene_id}")
    return canonical


def get_scene_spec(scene_id: str) -> dict[str, Any]:
    return SCENES[resolve_scene_id(scene_id)]


def all_unique_repos() -> list[str]:
    seen: list[str] = []
    for scene in SCENES.values():
        for entity in scene["entities"]:
            r = entity["repo_name"]
            if r not in seen:
                seen.append(r)
    return seen


def find_entity_meta(repo_name: str) -> dict[str, Any]:
    for scene in SCENES.values():
        for entity in scene["entities"]:
            if entity["repo_name"].lower() == repo_name.lower():
                return dict(entity)
    short = repo_name.split("/")[-1]
    return {
        "repo_name": repo_name,
        "label": short,
        "role": "Custom GitHub Repository",
        "landmark_slot": zlib.crc32(repo_name.encode("utf-8")) % 6,
        "iso_slot": 6,
        "child_scene": None,
        "child_label": None,
        "tagline": f"Live ClickHouse telemetry for {repo_name}",
    }


def load_fallback_snapshot() -> dict[str, Any]:
    if FALLBACK_DATA_PATH.exists():
        return json.loads(FALLBACK_DATA_PATH.read_text(encoding="utf-8"))
    return {"repos": {}, "roads": {}, "history": {}}


__all__ = [
    "BASE_DIR",
    "FALLBACK_DATA_PATH",
    "ISO_SLOTS",
    "LANDMARKS",
    "REPO_ALIASES",
    "ROOT_WORLDS",
    "SCENES",
    "SCENE_ALIASES",
    "THEMES",
    "all_landmark_specs",
    "all_unique_repos",
    "build_fallback_landmark_svg",
    "find_entity_meta",
    "get_landmark_spec",
    "get_scene_spec",
    "load_fallback_snapshot",
    "prompt_hash",
    "resolve_scene_id",
]
