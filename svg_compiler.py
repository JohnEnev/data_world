"""
Semantic SVG Compiler — The F13 Vector Superpower.

Parses Espresso SVGs preserving XML comments (e.g., <!--window-->, <!--light strip-->,
<!--colorful panel-->, <!--glass facade-->, <!--rooftop-->, <!--base plinth-->,
<!--castle wall-->, <!--torch-->, <!--flag-->), sanitizes unsafe elements/attributes,
namespaces IDs so multiple SVGs can coexist inline without collisions, and stamps
semantic data attributes + CSS classes (`dw-glow`, `dw-accent`, `dw-roof`, `dw-facade`,
`dw-base`) onto component groups for live telemetry animation and X-ray highlighting.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

FORBIDDEN_TAGS = {
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "applet",
    "audio",
    "video",
    "meta",
    "link",
    "base",
}

ROLE_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    (
        "glow",
        (
            "window",
            "light",
            "lamp",
            "lantern",
            "torch",
            "beacon",
            "glow",
            "neon",
            "screen",
            "brazier",
            "fire",
            "hearth",
            "orb",
            "crystal",
            "stained",
            "strip",
            "led",
            "skylight",
        ),
    ),
    (
        "accent",
        (
            "colorful",
            "panel",
            "flag",
            "banner",
            "pennant",
            "emblem",
            "crest",
            "trim",
            "accent",
            "stripe",
            "shield",
            "awning",
            "sign",
            "ribbon",
            "sail",
            "herald",
        ),
    ),
    (
        "roof",
        (
            "roof",
            "rooftop",
            "crown",
            "spire",
            "dome",
            "turret",
            "battlement",
            "parapet",
            "cupola",
            "canopy",
            "gable",
            "steeple",
            "chimney",
            "antenna",
            "astrolabe",
        ),
    ),
    (
        "facade",
        (
            "facade",
            "wall",
            "pillar",
            "column",
            "tower",
            "body",
            "podium",
            "stone",
            "brick",
            "arch",
            "gate",
            "door",
            "bridge",
            "frame",
            "balcony",
            "beam",
            "wing",
            "pipe",
            "fin",
            "timber",
            "keep",
        ),
    ),
    (
        "base",
        (
            "base",
            "plinth",
            "foundation",
            "ground",
            "terrace",
            "courtyard",
            "moat",
            "step",
            "stair",
            "garden",
            "tree",
            "bush",
            "grass",
            "rock",
            "shadow",
            "water",
            "wheel",
        ),
    ),
]

_DANGEROUS_URL_RE = re.compile(
    r"^\s*(?:javascript:|vbscript:|data:(?!image/(?:png|jpeg|webp);base64,)|https?://|//)",
    re.IGNORECASE,
)
_STYLE_DANGEROUS_RE = re.compile(
    r"(?:javascript\s*:|expression\s*\(|@import|url\s*\(\s*['\"]?\s*(?:https?:|//|javascript:|data:text))",
    re.IGNORECASE,
)
_URL_ID_REF_RE = re.compile(r"url\(\s*#([A-Za-z0-9_.:-]+)\s*\)")


def _local_tag(tag: Any) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def classify_semantic_part(comment_text: str) -> tuple[str, str]:
    """Return (normalized_part, semantic_role) for an Espresso XML comment."""
    normalized = " ".join(comment_text.strip().lower().split())
    if not normalized:
        return "", "detail"
    for role, keywords in ROLE_KEYWORDS:
        for kw in keywords:
            if kw in normalized:
                return normalized, role
    return normalized, "detail"


def _add_classes(elem: ET.Element, new_classes: list[str]) -> None:
    existing = elem.attrib.get("class", "").split()
    for cls in new_classes:
        if cls and cls not in existing:
            existing.append(cls)
    if existing:
        elem.attrib["class"] = " ".join(existing)


def _extract_svg_fragment(raw_text: str) -> str:
    """Handle cases where an API wraps SVG in markdown fences or surrounding text."""
    text = raw_text.strip()
    if "<svg" in text and "</svg>" in text:
        start = text.index("<svg")
        end = text.rindex("</svg>") + len("</svg>")
        return text[start:end]
    return text


def _sanitize_style_text(css_text: str) -> str:
    # Remove any dangerous declarations or @import rules
    cleaned = re.sub(r"@import[^;]*;?", "", css_text, flags=re.IGNORECASE)
    cleaned = re.sub(r"expression\s*\([^)]*\)", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"url\s*\(\s*['\"]?\s*(?:https?:|//|javascript:)[^)]*\)", "none", cleaned, flags=re.IGNORECASE)
    return cleaned


def compile_svg(
    raw_svg: str,
    id_prefix: str = "dw",
    preserve_style: bool = False,
    root_class: str = "dw-landmark-svg",
) -> dict[str, Any]:
    """
    Sanitize and semantically compile an Espresso SVG string.

    Returns a dictionary containing:
      - svg: compiled, sanitized SVG string
      - viewBox, width, height
      - part_counts: dict[str, int]
      - role_counts: dict[str, int]
      - component_count: int
      - path_count: int
      - text_count: int
      - sanitized_removed: int
    """
    fragment = _extract_svg_fragment(raw_svg)
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(fragment, parser=parser)

    if _local_tag(root.tag) != "svg":
        raise ValueError("Root element is not <svg>")

    safe_prefix = re.sub(r"[^A-Za-z0-9_-]", "_", id_prefix).strip("_") or "dw"
    sanitized_removed = 0
    part_counts: dict[str, int] = {}
    role_counts: dict[str, int] = {
        "glow": 0,
        "accent": 0,
        "roof": 0,
        "facade": 0,
        "base": 0,
        "detail": 0,
    }

    # Step 1: Recursive sanitization + semantic comment extraction
    def walk(elem: ET.Element, parent: ET.Element | None = None) -> None:
        nonlocal sanitized_removed

        # Sanitize attributes on elem
        for attr_key in list(elem.attrib.keys()):
            attr_local = _local_tag(attr_key)
            attr_val = elem.attrib[attr_key]

            if attr_local.startswith("on"):
                del elem.attrib[attr_key]
                sanitized_removed += 1
                continue

            if attr_local in ("href", "src", "action", "formaction"):
                if _DANGEROUS_URL_RE.match(attr_val):
                    del elem.attrib[attr_key]
                    sanitized_removed += 1
                    continue

            if attr_local == "style":
                if _STYLE_DANGEROUS_RE.search(attr_val):
                    elem.attrib[attr_key] = _sanitize_style_text(attr_val)
                    sanitized_removed += 1

        # Inspect children: remove forbidden tags, extract comments, recurse
        found_comment: str | None = None
        for child in list(elem):
            if child.tag is ET.Comment:
                comment_txt = (child.text or "").strip()
                if comment_txt and not found_comment:
                    found_comment = comment_txt
                elem.remove(child)
                continue

            child_local = _local_tag(child.tag)
            if child_local in FORBIDDEN_TAGS:
                elem.remove(child)
                sanitized_removed += 1
                continue

            if child_local == "style":
                if preserve_style:
                    child.text = _sanitize_style_text(child.text or "")
                else:
                    elem.remove(child)
                    sanitized_removed += 1
                continue

            walk(child, elem)

        if found_comment:
            part_name, role = classify_semantic_part(found_comment)
            if part_name:
                part_counts[part_name] = part_counts.get(part_name, 0) + 1
                role_counts[role] = role_counts.get(role, 0) + 1

                # Tag exactly ONE DOM element per semantic component (the parent component-* wrapper
                # when present, otherwise elem) so chip counts match highlighted DOM counts 1:1.
                target_elem = elem
                if parent is not None and _local_tag(parent.tag) == "g":
                    pid = parent.attrib.get("id", "")
                    if (
                        pid.startswith("component-") or "data-component-id" in parent.attrib
                    ) and "data-semantic-part" not in parent.attrib:
                        target_elem = parent

                target_elem.attrib["data-semantic-part"] = part_name
                target_elem.attrib["data-semantic-role"] = role
                _add_classes(target_elem, ["dw-part", f"dw-{role}"])

    walk(root, None)

    # Step 2: Namespace IDs so multiple inline SVGs never collide in the DOM
    id_map: dict[str, str] = {}
    for elem in root.iter():
        if "id" in elem.attrib and elem.attrib["id"]:
            old_id = elem.attrib["id"]
            new_id = f"{safe_prefix}__{old_id}"
            id_map[old_id] = new_id
            elem.attrib["id"] = new_id

    if id_map:
        for elem in root.iter():
            for attr_key, attr_val in list(elem.attrib.items()):
                attr_local = _local_tag(attr_key)
                if attr_local == "href" and attr_val.startswith("#"):
                    ref = attr_val[1:]
                    if ref in id_map:
                        elem.attrib[attr_key] = f"#{id_map[ref]}"
                elif "url(#" in attr_val:
                    def _replace_ref(match: re.Match[str]) -> str:
                        ref = match.group(1)
                        return f"url(#{id_map.get(ref, ref)})"
                    elem.attrib[attr_key] = _URL_ID_REF_RE.sub(_replace_ref, attr_val)
            if _local_tag(elem.tag) == "style" and elem.text:
                def _replace_css_ref(match: re.Match[str]) -> str:
                    ref = match.group(1)
                    return f"url(#{id_map.get(ref, ref)})"
                elem.text = _URL_ID_REF_RE.sub(_replace_css_ref, elem.text)

    # Step 3: Normalize root <svg> attributes for crisp responsive rendering
    view_box = root.attrib.get("viewBox")
    width = root.attrib.get("width", "1024")
    height = root.attrib.get("height", "688")
    if not view_box:
        w_num = re.sub(r"[^0-9.]", "", width) or "1024"
        h_num = re.sub(r"[^0-9.]", "", height) or "688"
        view_box = f"0 0 {w_num} {h_num}"
        root.attrib["viewBox"] = view_box

    root.attrib["width"] = "100%"
    root.attrib["height"] = "100%"
    root.attrib.setdefault("preserveAspectRatio", "xMidYMid meet")
    _add_classes(root, [root_class])

    # Step 4: Gather structural telemetry
    component_count = 0
    path_count = 0
    text_count = 0
    for elem in root.iter():
        t = _local_tag(elem.tag)
        if t == "g" and ("data-component-id" in elem.attrib or "data-semantic-part" in elem.attrib):
            component_count += 1
        elif t == "path":
            path_count += 1
        elif t == "text":
            text_count += 1

    compiled_str = ET.tostring(root, encoding="unicode", method="xml")

    return {
        "svg": compiled_str,
        "viewBox": view_box,
        "width": width,
        "height": height,
        "part_counts": dict(sorted(part_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
        "role_counts": role_counts,
        "component_count": component_count,
        "path_count": path_count,
        "text_count": text_count,
        "sanitized_removed": sanitized_removed,
    }
