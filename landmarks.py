"""
Single-object isometric landmark prompts (12 total: 6 city + 6 medieval) for F13 Espresso
plus clean procedural isometric SVG fallbacks with semantic XML comments so the UI works
before `prewarm.py` runs.
"""

from __future__ import annotations

import hashlib
from typing import Any

THEMES: dict[str, dict[str, Any]] = {
    "city": {
        "id": "city",
        "name": "Modern Tech City",
        "short_name": "Tech City",
        "entity_noun": "Tower",
        "road_noun": "Data Highway",
        "subtitle": "Architectural telemetry city built from F13 Espresso landmarks",
        "accent": "#2563eb",
    },
    "medieval": {
        "id": "medieval",
        "name": "Medieval Kingdom",
        "short_name": "Medieval Kingdom",
        "entity_noun": "Stronghold",
        "road_noun": "Trade Route",
        "subtitle": "Cartographic AI kingdom of castles, guilds, and trade routes",
        "accent": "#b45309",
    },
}

LANDMARKS: dict[str, list[dict[str, Any]]] = {
    "city": [
        {
            "slot": 0,
            "id": "city_skyscraper",
            "title": "Glass Skyscraper",
            "prompt": "an isometric colorful futuristic glass skyscraper tower",
            "seed_experiment": "test5_single_landmark",
            "palette": ("#1e5a8a", "#38bdf8", "#7dd3fc", "#f59e0b", "#0f3d63"),
            "shape": "skyscraper",
        },
        {
            "slot": 1,
            "id": "city_hub_dome",
            "title": "Innovation Dome",
            "prompt": "an isometric modern sunlit geodesic innovation hub dome with warm amber glass panels and solar rings",
            "palette": ("#b45309", "#f59e0b", "#fde68a", "#0ea5e9", "#78350f"),
            "shape": "dome",
        },
        {
            "slot": 2,
            "id": "city_datacenter",
            "title": "Compute Spire",
            "prompt": "an isometric sleek high-tech supercomputer data center tower with glowing cyan cooling fins and rooftop antenna",
            "palette": ("#0f766e", "#14b8a6", "#5eead4", "#38bdf8", "#115e59"),
            "shape": "datacenter",
        },
        {
            "slot": 3,
            "id": "city_foundry",
            "title": "Edge Workshop Lab",
            "prompt": "an isometric compact industrial-modern tech workshop lab building with copper pipes, rooftop skylight and glowing windows",
            "palette": ("#9a3412", "#ea580c", "#fdba74", "#22d3ee", "#7c2d12"),
            "shape": "foundry",
        },
        {
            "slot": 4,
            "id": "city_terraced_hq",
            "title": "Terraced Campus HQ",
            "prompt": "an isometric terraced architectural headquarters building with stepped green rooftop gardens and blue glass facade",
            "palette": ("#1d4ed8", "#3b82f6", "#93c5fd", "#22c55e", "#1e3a8a"),
            "shape": "terraced",
        },
        {
            "slot": 5,
            "id": "city_relay_spire",
            "title": "Modular Relay Spire",
            "prompt": "an isometric modular futuristic communications spire building with illuminated purple bridge walkways and glowing beacon",
            "palette": ("#6d28d9", "#8b5cf6", "#c4b5fd", "#ec4899", "#4c1d95"),
            "shape": "spire",
        },
        {
            "slot": 6,
            "id": "db_clickhouse_city",
            "title": "ClickHouse Analytical Tower",
            "prompt": "an isometric iconic bright yellow and matte obsidian high-tech analytical tower skyscraper with glowing golden vertical light strips",
            "palette": ("#18181b", "#27272a", "#fde047", "#facc15", "#09090b"),
            "shape": "skyscraper",
        },
    ],
    "medieval": [
        {
            "slot": 0,
            "id": "medieval_citadel",
            "title": "Grand Citadel",
            "prompt": "an isometric medieval stone grand citadel castle keep with tall spires, glowing arched windows and crimson banners",
            "palette": ("#64748b", "#94a3b8", "#cbd5e1", "#dc2626", "#475569"),
            "shape": "citadel",
        },
        {
            "slot": 1,
            "id": "medieval_guild_hall",
            "title": "Grand Guild Hall",
            "prompt": "an isometric medieval timber-framed grand guild hall with golden steeply pitched roof, warm lantern windows and market flags",
            "palette": ("#92400e", "#d97706", "#fcd34d", "#b91c1c", "#78350f"),
            "shape": "guild",
        },
        {
            "slot": 2,
            "id": "medieval_observatory",
            "title": "Arcane Observatory",
            "prompt": "an isometric medieval arcane stone observatory tower with copper astrolabe dome, glowing stained glass windows and blue pennant",
            "palette": ("#1e40af", "#3b82f6", "#93c5fd", "#0d9488", "#1e3a8a"),
            "shape": "observatory",
        },
        {
            "slot": 3,
            "id": "medieval_forge",
            "title": "Foundry Keep",
            "prompt": "an isometric medieval stone blacksmith foundry workshop with glowing furnace chimney, waterwheel and warm torchlight",
            "palette": ("#57534e", "#78716c", "#d6d3d1", "#ea580c", "#44403c"),
            "shape": "forge",
        },
        {
            "slot": 4,
            "id": "medieval_abbey",
            "title": "Fortified Abbey",
            "prompt": "an isometric medieval fortified abbey library with cloistered courtyard, terracotta tiled roof and golden spire",
            "palette": ("#9a3412", "#c2410c", "#fed7aa", "#ca8a04", "#7c2d12"),
            "shape": "abbey",
        },
        {
            "slot": 5,
            "id": "medieval_watchtower",
            "title": "Gatehouse Watchtower",
            "prompt": "an isometric medieval stone gatehouse watchtower with wooden drawbridge, glowing braziers and emerald heraldic flags",
            "palette": ("#3f6212", "#65a30d", "#bef264", "#059669", "#365314"),
            "shape": "watchtower",
        },
        {
            "slot": 6,
            "id": "db_clickhouse_medieval",
            "title": "ClickHouse Golden Citadel",
            "prompt": "an isometric grand medieval golden-bannered citadel fortress keep with yellow sandstone turrets and glowing beacon",
            "palette": ("#78350f", "#ca8a04", "#fde047", "#eab308", "#451a03"),
            "shape": "citadel",
        },
    ],
}


def prompt_hash(prompt: str, photo: bool = True, kind: str = "landmark") -> str:
    key = f"{kind}|photo={int(photo)}|{prompt.strip()}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def get_landmark_spec(theme: str, slot: int, landmark_id: str | None = None) -> dict[str, Any]:
    theme_key = theme if theme in LANDMARKS else "city"
    items = LANDMARKS[theme_key]
    if landmark_id:
        for item in items:
            if item["id"] == landmark_id:
                return item
    return items[slot % len(items)]


def all_landmark_specs() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for theme_key, items in LANDMARKS.items():
        for item in items:
            result.append({**item, "theme": theme_key})
    return result


def build_fallback_landmark_svg(theme: str, slot: int, landmark_id: str | None = None) -> str:
    """
    Generates a crisp architectural isometric SVG fallback aligned to Espresso's
    1024x688 viewBox and containing identical semantic XML comments so the
    Semantic SVG Compiler tags windows, accents, roofs, facades, and plinths.
    """
    spec = get_landmark_spec(theme, slot, landmark_id=landmark_id)
    dark, mid, light, accent, base = spec["palette"]
    shape = spec["shape"]
    is_medieval = theme == "medieval"

    # Common isometric base plinth centered at (512, 540)
    parts: list[str] = [
        '<svg xmlns="http://www.w3.org/2000/svg" version="1.0" width="1024" height="688" '
        'viewBox="0 0 1024 688" preserveAspectRatio="xMidYMid meet">',
        # Base plinth
        f'<g id="component-1" data-component-id="1"><g><!--base plinth-->'
        f'<path d="M512 456 L706 548 L512 642 L318 548 Z" fill="{base}" opacity="0.92"/>'
        f'</g></g>',
        f'<g id="component-2" data-component-id="2"><g><!--base plinth-->'
        f'<path d="M318 548 L512 642 L512 668 L318 574 Z" fill="{dark}"/>'
        f'<path d="M706 548 L512 642 L512 668 L706 574 Z" fill="{base}"/>'
        f'</g></g>',
    ]

    # Heights & silhouette variations per slot
    height_map = {
        "skyscraper": 370,
        "dome": 225,
        "datacenter": 320,
        "foundry": 215,
        "terraced": 285,
        "spire": 345,
        "citadel": 340,
        "guild": 230,
        "observatory": 310,
        "forge": 215,
        "abbey": 265,
        "watchtower": 300,
    }
    h = height_map.get(shape, 280)
    top_y = 540 - h
    w_half = 132 if shape in ("dome", "guild", "abbey", "foundry", "forge") else 108
    d_y = int(w_half * 0.52)

    lx = 512 - w_half
    rx = 512 + w_half
    mid_y = 540 + d_y
    side_y = 540

    facade_comment = "castle wall" if is_medieval else "glass facade"
    glow_comment = "torch" if is_medieval else "window"
    accent_comment = "flag" if is_medieval else "colorful panel"

    # Left & Right main isometric walls
    parts.append(
        f'<g id="component-3" data-component-id="3"><g><!--{facade_comment}-->'
        f'<path d="M{lx} {side_y} L512 {mid_y} L512 {mid_y - h} L{lx} {side_y - h} Z" fill="{mid}"/>'
        f'</g></g>'
    )
    parts.append(
        f'<g id="component-4" data-component-id="4"><g><!--{facade_comment}-->'
        f'<path d="M{rx} {side_y} L512 {mid_y} L512 {mid_y - h} L{rx} {side_y - h} Z" fill="{dark}"/>'
        f'</g></g>'
    )

    # Rooftop / Dome / Battlements
    if shape in ("dome", "observatory"):
        parts.append(
            f'<g id="component-5" data-component-id="5"><g><!--rooftop-->'
            f'<path d="M{lx} {side_y - h} Q512 {top_y - 125} {rx} {side_y - h} '
            f'L512 {mid_y - h} Z" fill="{light}"/>'
            f'<ellipse cx="512" cy="{side_y - h}" rx="{w_half - 10}" ry="{d_y - 6}" fill="{light}" opacity="0.88"/>'
            f'</g></g>'
        )
    elif shape in ("guild", "abbey", "foundry", "forge"):
        parts.append(
            f'<g id="component-5" data-component-id="5"><g><!--rooftop-->'
            f'<path d="M{lx - 10} {side_y - h + 6} L512 {top_y - 78} L512 {mid_y - h + 6} Z" fill="{accent}"/>'
            f'<path d="M{rx + 10} {side_y - h + 6} L512 {top_y - 78} L512 {mid_y - h + 6} Z" fill="{light}"/>'
            f'</g></g>'
        )
    else:
        parts.append(
            f'<g id="component-5" data-component-id="5"><g><!--rooftop-->'
            f'<path d="M512 {side_y - h - d_y} L{rx} {side_y - h} L512 {mid_y - h} L{lx} {side_y - h} Z" fill="{light}"/>'
            f'</g></g>'
        )
        # Crown spire or battlements
        if is_medieval:
            parts.append(
                f'<g id="component-6" data-component-id="6"><g><!--rooftop structure-->'
                f'<path d="M474 {side_y - h - 10} L512 {top_y - 98} L550 {side_y - h - 10} Z" fill="{accent}"/>'
                f'</g></g>'
            )
        else:
            parts.append(
                f'<g id="component-6" data-component-id="6"><g><!--rooftop structure-->'
                f'<path d="M468 {side_y - h - 10} L512 {side_y - h - 34} L556 {side_y - h - 10} L512 {side_y - h + 14} Z" fill="{accent}"/>'
                f'<path d="M509 {side_y - h - 18} L515 {side_y - h - 18} L513 {top_y - 84} L511 {top_y - 84} Z" fill="{light}"/>'
                f'</g></g>'
            )

    # Light strip along podium rim
    parts.append(
        f'<g id="component-7" data-component-id="7"><g><!--light strip-->'
        f'<path d="M{lx - 6} {side_y + 4} L512 {mid_y + 6} L{rx + 6} {side_y + 4} '
        f'L{rx + 6} {side_y + 15} L512 {mid_y + 17} L{lx - 6} {side_y + 15} Z" fill="#fef08a"/>'
        f'</g></g>'
    )

    # Accent vertical panels or medieval banners/flags
    parts.append(
        f'<g id="component-8" data-component-id="8"><g><!--{accent_comment}-->'
        f'<path d="M{lx + 18} {side_y - h + 26} L{lx + 40} {side_y - h + 38} '
        f'L{lx + 40} {side_y - 26} L{lx + 18} {side_y - 38} Z" fill="{accent}"/>'
        f'</g></g>'
    )
    parts.append(
        f'<g id="component-9" data-component-id="9"><g><!--{accent_comment}-->'
        f'<path d="M{rx - 18} {side_y - h + 26} L{rx - 40} {side_y - h + 38} '
        f'L{rx - 40} {side_y - 26} L{rx - 18} {side_y - 38} Z" fill="{accent}"/>'
        f'</g></g>'
    )

    # Repeating glowing window rows on left and right facades
    cid = 10
    rows = max(3, min(7, h // 48))
    step = (h - 60) / rows
    for r in range(rows):
        wy = int(side_y - h + 36 + r * step)
        # Left facade window band
        parts.append(
            f'<g id="component-{cid}" data-component-id="{cid}"><g><!--{glow_comment}-->'
            f'<path d="M{lx + 50} {wy + 18} L{512 - 16} {wy + d_y - 8} '
            f'L{512 - 16} {wy + d_y + 10} L{lx + 50} {wy + 36} Z" fill="{light}"/>'
            f'</g></g>'
        )
        cid += 1
        # Right facade window band
        parts.append(
            f'<g id="component-{cid}" data-component-id="{cid}"><g><!--{glow_comment}-->'
            f'<path d="M{512 + 16} {wy + d_y - 8} L{rx - 50} {wy + 18} '
            f'L{rx - 50} {wy + 36} L{512 + 16} {wy + d_y + 10} Z" fill="#fef3c7"/>'
            f'</g></g>'
        )
        cid += 1

    parts.append("</svg>")
    return "\n".join(parts)
