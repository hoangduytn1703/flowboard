"""Board templates: a ready-made flow (nodes + prompts + edges) per ad type.

Each ``templates/<id>.json`` is a ``board_builder`` spec plus the fields the
user fills in before it is created::

    {"id": "fashion_ad", "title": "...", "blurb": "...", "scenes": 4,
     "inputs": [{"key": "product", "label": "...", "placeholder": "...",
                 "default": "..."}],
     "character": {"charGender": "female", "charCountry": "vn", ...},
     "nodes": [...], "edges": [...]}

Every ``{{key}}`` inside node data is replaced by that input (or its
default). ``character`` is applied on top of every character node, and the
form may override it (``inputs`` whose key starts with ``char``).

``category`` ties a template to the product categories of the product
library (:data:`ANY_CATEGORY` = fits every product, never picked by
default); ``order`` sorts the list the dialog shows; ``apply_product`` puts
a saved product's photos and selling points on a rendered spec.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
_CHAR_KEYS = ("charGender", "charCountry", "charVibe", "charExtras")

#: Product categories, in the order the product form lists them.
CATEGORIES = ("fashion", "cosmetics", "food", "grocery", "home", "other")
#: Template ``category`` meaning "any product": the template is offered for
#: every category but is never the default one a product starts from.
ANY_CATEGORY = "any"
#: Key of the template node that holds the product photo.
PRODUCT_NODE = "product"
#: Extra product photos beyond the main one that become their own nodes.
MAX_EXTRA_PHOTOS = 2


@lru_cache(maxsize=1)
def _load_all() -> dict[str, dict]:
    docs = []
    for path in sorted(TEMPLATES_DIR.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        doc.setdefault("id", path.stem)
        docs.append(doc)
    # ``order`` is the position in the dialog (and which template a category
    # falls back to first); files without one go after those with it.
    for doc in docs:
        _offer_children(doc)
    docs.sort(key=lambda d: (int(d.get("order", 10**6)), d["id"]))
    return {d["id"]: d for d in docs}


#: Child models every template offers next to Nữ / Nam (children's clothes, toys, school things).
CHILD_OPTIONS = (("girl", "Bé gái"), ("boy", "Bé trai"))
#: What a child model looks like when the seller wrote nothing (replaces the template's adult "early 20s…").
CHILD_EXTRAS = "about 6-8 years old, an ordinary cheerful child, everyday child's haircut, no makeup"


def _offer_children(doc: dict) -> None:
    """Add Bé gái / Bé trai to the template's model picker (after Nữ / Nam, before the hands)."""
    for field in doc.get("inputs") or []:
        if field.get("key") != "charGender" or field.get("type") != "select":
            continue
        options = [list(o) for o in field.get("options") or []]
        have = {o[0] for o in options}
        at = next((i for i, o in enumerate(options) if str(o[0]).startswith("hands_")), len(options))
        for key, label in reversed(CHILD_OPTIONS):
            if key not in have:
                options.insert(at, [key, label])
        field["options"] = options


def list_templates() -> list[dict]:
    """What the New-project dialog shows: everything but the node graph."""
    return [
        {k: v for k, v in t.items() if k not in ("nodes", "edges")}
        for t in _load_all().values()
    ]


def get_template(template_id: str) -> dict | None:
    return _load_all().get(template_id)


def _fill(value: Any, inputs: dict[str, str]) -> Any:
    if isinstance(value, str):
        return _PLACEHOLDER.sub(lambda m: inputs.get(m.group(1), ""), value)
    if isinstance(value, list):
        return [_fill(v, inputs) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, inputs) for k, v in value.items()}
    return value


#: ``charGender`` values that mean "no person, only hands". The model picker
#: offers them next to female / male, so every template can be shot hands-only.
HANDS_GENDERS = {"hands_female": "female", "hands_male": "male"}
DEFAULT_HAND_LOOK = "beautiful, well-groomed hands with smooth skin, slim fingers and clean natural nails"
_NATIONALITY = {"vn": "Vietnamese", "kr": "Korean", "jp": "Japanese", "cn": "Chinese",
                "th": "Thai", "us": "American", "fr": "French"}




#: The "tạo Người mẫu (bước 1) → " step of the note's how-to line.
_MODEL_STEP = re.compile(r"tạo Người [^→\n]*→ ")


#: Starts the sentence hands mode appends, so it can be found and removed again.
HANDS_MARKER = "HANDS-ONLY SHOT:"


def hands_instruction(gender: str, country: str | None = None, look: str | None = None) -> str:
    """Appended to every scene and clip prompt in hands mode. The prompts are
    written around a model, so rather than rewriting each one it overrides
    them: wherever a person appears, only their hands do. ``gender`` is
    ``female`` / ``male`` or one of :data:`HANDS_GENDERS`."""
    gender = HANDS_GENDERS.get(gender, gender)
    nationality = _NATIONALITY.get(country or "vn", "")
    look = (look or "").strip() or DEFAULT_HAND_LOOK
    return (f" {HANDS_MARKER} show only {nationality} {gender} hands and forearms ({look}) handling the product, "
            "shot straight-on at the product. No face and no other part of a person is visible; wherever "
            "this prompt describes a person or model, show just their hands instead.").replace("  ", " ")


def strip_hands(prompt: str) -> str:
    """``prompt`` without a hands-mode sentence, if one was appended."""
    i = prompt.find(HANDS_MARKER)
    return prompt if i < 0 else prompt[:i].rstrip()


def with_hands(prompt: str, gender: str, country: str | None = None, look: str | None = None) -> str:
    """``prompt`` ending in exactly one hands-mode sentence (replacing an older one)."""
    return strip_hands(prompt) + hands_instruction(gender, country, look)


def _hands_instruction(values: dict[str, str]) -> str:
    return hands_instruction(values["charGender"], values.get("charCountry"), values.get("handLook"))


def render(template: dict, inputs: dict[str, str] | None) -> dict:
    """The template's board spec with placeholders and character picks applied."""
    given = {k: str(v).strip() for k, v in (inputs or {}).items() if v is not None}
    values = {i["key"]: given.get(i["key"]) or str(i.get("default") or "")
              for i in template.get("inputs", [])}
    values.update({k: v for k, v in given.items() if k not in values})

    character = dict(template.get("character") or {})
    for key in _CHAR_KEYS:
        if values.get(key):
            character[key] = values[key]

    hands = values.get("charGender") in HANDS_GENDERS
    hands_text = _hands_instruction(values) if hands else ""
    from flowboard.services import clip_style

    child = values.get("charGender") in clip_style.CHILD_GENDERS
    child_text = clip_style.child_instruction(values["charGender"], values.get("charCountry")) if child else ""
    if child and not given.get("charExtras"):
        character["charExtras"] = CHILD_EXTRAS   # the template's "early 20s…" describes an adult
        character["charVibe"] = "casual"
    nodes = []
    dropped: set[str] = set()
    for n in template.get("nodes", []):
        if hands and n.get("type") == "character":
            dropped.add(str(n.get("key")))  # no person: no model to generate or reference
            continue
        data = _fill(dict(n.get("data") or {}), values)
        if n.get("type") == "character":
            data = {**character, **data}
        elif hands and n.get("type") in ("image", "video") and data.get("prompt"):
            data["prompt"] = str(data["prompt"]).rstrip() + hands_text
        elif child and n.get("type") in ("image", "video") and data.get("prompt"):
            data["prompt"] = str(data["prompt"]).rstrip() + child_text
        elif hands and n.get("type") == "note" and data.get("prompt"):
            # The how-to line names a model step that does not exist here.
            data["prompt"] = (_MODEL_STEP.sub("", str(data["prompt"])).rstrip()
                              + "\nChế độ chỉ quay bàn tay: không có người mẫu, không lộ mặt.")
        nodes.append({**n, "data": data})
    edges = [e for e in template.get("edges", []) if not (set(_edge_pair(e)) & dropped)]
    return {"nodes": nodes, "edges": edges}


def template_for_category(category: str) -> str | None:
    """The template a product of ``category`` starts from by default: the
    first (by ``order``) made for that category. Templates for
    :data:`ANY_CATEGORY` are never the default."""
    if not category or category == ANY_CATEGORY:
        return None
    for t in _load_all().values():
        if t.get("category") == category:
            return t["id"]
    return None


def templates_for_category(category: str | None) -> list[dict]:
    """The templates the dialog should put first for a product of
    ``category``: its own ones, then the ones for any category."""
    listed = list_templates()
    own = [t for t in listed if category and t.get("category") == category]
    return own + [t for t in listed if t.get("category") == ANY_CATEGORY]


_OPTIONS = re.compile(r"\b(colou?rs?|variants?|sizes?|shades?|versions?)\b", re.I)
_OFFERED = re.compile(r"\b(options?|available|comes? in|choices?|choose|variants?|set variants?)\b", re.I)


def visual_description(text: str) -> str:
    """``text`` without the sentences that list colour / size options or
    variants ("It comes in three colour options: cream, red and pink") — in
    an image prompt such a list makes Flow draw another colour than the
    seller's photo (18/11: a pink bag came out cream in 2 of 4 scenes)."""
    text = (text or "").strip()
    if not text:
        return ""
    kept = [s for s in re.split(r"(?<=[.!?])\s+", text) if not (_OPTIONS.search(s) and _OFFERED.search(s))]
    return " ".join(kept).strip() or text


def product_inputs(template: dict, product: dict, inputs: dict[str, str] | None) -> dict[str, str]:
    """``inputs`` with the product's text filled in where the user left a gap.

    The product description replaces the ``product`` field only while that
    field is empty or still the template default — a phrase the user typed
    in the dialog wins. The same goes for ``price`` (templates that read
    the price aloud default it to a filler like "hạt dẻ").
    """
    out = {k: v for k, v in (inputs or {}).items() if v is not None}
    defaults = {i["key"]: str(i.get("default") or "") for i in template.get("inputs", [])}
    default = defaults.get("product", "")
    typed = str(out.get("product") or "").strip()
    if not typed or typed == default:
        out["product"] = visual_description(product.get("description") or "") or product.get("name") or default
    out.setdefault("product_name", product.get("name") or "")
    typed_price = str(out.get("price") or "").strip()
    if product.get("price") and (not typed_price or typed_price == defaults.get("price", "")):
        out["price"] = product["price"]
    out.setdefault("price", product.get("price") or "")
    out.setdefault("selling_points", product.get("selling_points") or "")
    return out


def _script_footer(product: dict) -> str:
    lines = [f"Sản phẩm: {product.get('name') or ''}"
             + (f" — {product['price']}" if product.get("price") else "")]
    points = [p.strip(" -•\t") for p in (product.get("selling_points") or "").splitlines()]
    points = [p for p in points if p]
    if points:
        lines.append("Điểm bán:")
        lines.extend(f"- {p}" for p in points)
    if product.get("link"):
        lines.append(f"Link: {product['link']}")
    return "\n".join(lines)


def apply_product(spec: dict, product: dict) -> dict:
    """Put ``product``'s photos on the spec's product node(s) and its selling
    points under the script note.

    The main photo fills the ``product`` node (status done, so the board
    opens ready to Generate scenes); up to ``MAX_EXTRA_PHOTOS`` more photos
    become extra visual_asset nodes wired to the same scenes, so Flow sees
    the item from every angle the user saved. ``aiBrief`` carries the
    description, which auto-prompt reads instead of running vision.
    """
    nodes = [dict(n) for n in spec["nodes"]]
    edges = list(spec["edges"])
    media_ids = [m for m in (product.get("media_ids") or []) if m]
    name = product.get("name") or ""
    brief = visual_description(product.get("description") or "") or name
    by_key = {n["key"]: n for n in nodes}

    def photo_data(media_id: str, title: str) -> dict:
        data = {"title": title, "mediaId": media_id, "mediaIds": [media_id],
                "variantCount": 1, "aiBrief": brief, "productId": product.get("id")}
        if product.get("aspect_ratio"):
            data["aspectRatio"] = product["aspect_ratio"]
        return data

    main = by_key.get(PRODUCT_NODE)
    if main is not None and main.get("type") == "visual_asset":
        if media_ids:
            main["data"] = {**main["data"], **photo_data(media_ids[0], f"Sản phẩm — {name}")}
            main["status"] = "done"
        else:
            main["data"] = {**main["data"], "title": f"Sản phẩm — {name} (upload ảnh thật)",
                            "aiBrief": brief, "productId": product.get("id")}
        targets = [b for a, b in (_edge_pair(e) for e in edges) if a == PRODUCT_NODE]
        for i, media_id in enumerate(media_ids[1:1 + MAX_EXTRA_PHOTOS], start=2):
            key = f"{PRODUCT_NODE}_{i}"
            nodes.append({"key": key, "type": "visual_asset", "status": "done",
                          "data": photo_data(media_id, f"Sản phẩm — {name} (ảnh {i})")})
            edges.extend([key, t] for t in targets)

    script = by_key.get("script")
    if script is not None and script.get("type") == "note":
        prompt = str(script["data"].get("prompt") or "").rstrip()
        # The note is Vietnamese; its title took the English description that
        # filled {{product}} ("Quảng cáo a navy blue oversized t-shirt…"). The
        # product's name is what belongs there.
        if name and brief != name:
            prompt = prompt.replace(brief, name)
        script["data"] = {**script["data"], "prompt": f"{prompt}\n\n{_script_footer(product)}".strip()}
    return {"nodes": nodes, "edges": edges}


def voiceless_spec(spec: dict) -> dict:
    """``spec`` as a "🔇 Không lời" clip: no voice line on any scene, and the
    script note says so instead of explaining the voice-over."""
    from flowboard.services.clip_style import NOTE_VOICE, NOTE_VOICELESS

    nodes = []
    for n in spec["nodes"]:
        data = dict(n.get("data") or {})
        if n.get("type") == "video" and data.get("narration"):
            data["narration"] = ""
        elif n.get("type") == "note" and data.get("prompt"):
            note = str(data["prompt"])
            data["prompt"] = (note.replace(NOTE_VOICE, NOTE_VOICELESS) if NOTE_VOICE in note
                              else note.rstrip() + "\n" + NOTE_VOICELESS)
        nodes.append({**n, "data": data})
    return {**spec, "nodes": nodes}


def _edge_pair(edge: Any) -> tuple[str, str]:
    if isinstance(edge, dict):
        return str(edge.get("from")), str(edge.get("to"))
    return str(edge[0]), str(edge[1])
