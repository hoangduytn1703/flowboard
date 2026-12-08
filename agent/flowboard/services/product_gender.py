"""Who a product is for — men, women, or both — and the check that keeps a
clip's model from contradicting it (a men's shirt worn by a woman).

``Product.gender`` is one of ``male`` / ``female`` / ``unisex`` / ``""``
(unknown: nothing is enforced). It is guessed from the name and
description when the user leaves it empty, filled by Gemini when a product
is read from a link, and can always be set by hand.
"""
from __future__ import annotations

import re
from typing import Optional

GENDERS = ("male", "female", "unisex")
LABEL = {"male": "nam", "female": "nữ", "unisex": "nam và nữ"}

# "nam" is also the second half of "Việt Nam" / "miền Nam": those go first.
_NOT_MALE = re.compile(r"việt\s*nam|viet\s*nam|miền\s*nam|mien\s*nam|hàng\s*vn|made\s+in\s+vietnam", re.I)
_UNISEX = re.compile(r"\bunisex\b|nam\s*(?:[/&,+-]|và|va|hoặc)?\s*nữ\b|nữ\s*(?:[/&,+-]|và)?\s*nam\b|\bcặp\s*đôi\b|\bcouple\b|\bmen\s*(?:&|and)\s*women\b", re.I)
_MALE = re.compile(r"\b(?:nam|men|man|male|mens|bé\s*trai|con\s*trai|bố|ba\s+mặc|for\s+him)\b", re.I)
_FEMALE = re.compile(r"\b(?:nữ|women|woman|female|womens|ladies|bé\s*gái|con\s*gái|mẹ\s*bầu|bầu|váy|đầm|bikini|for\s+her)\b", re.I)


def guess(*texts: Optional[str]) -> str:
    """Best guess from free text; ``""`` when the text says nothing."""
    text = _NOT_MALE.sub(" ", " ".join(t or "" for t in texts))
    if _UNISEX.search(text):
        return "unisex"
    male, female = bool(_MALE.search(text)), bool(_FEMALE.search(text))
    if male and female:
        return "unisex"
    return "male" if male else "female" if female else ""




#: A child model counts as its gender for "is this men's / women's".
CHILD_MODELS = {"girl": "female", "boy": "male"}
_KIDS = re.compile(
    r"trẻ\s*em|tre\s*em|thiếu\s*nhi|nhi\s*đồng|bé\s*(?:gái|trai|yêu|sơ\s*sinh)|(?:cho|của)\s+bé\b|em\s*bé|sơ\s*sinh|"
    r"\b(?:kids?|children|child|toddlers?|baby|babies|infants?|boys?|girls?)\b|"
    r"\b(?:\d|1[0-2])\s*(?:-|–|đến)\s*(?:\d|1[0-4])\s*tuổi",   # "3-8 tuổi", never "18-25 tuổi"
    re.I)
_NOT_KIDS = re.compile(r"mẹ\s*và\s*bé|hot\s*girl|girl\s*boss|boy\s*friend|baby\s*(?:doll|tee|pink|blue)", re.I)
#: Maternity things talk about "bé" all the time and are worn by the mother.
_MATERNITY = re.compile(r"\bbầu\b|maternity|pregnan", re.I)


def for_kids(product: Optional[dict]) -> bool:
    """Whether the product reads as made for children (name, description, notes)."""
    p = product or {}
    text = " ".join(str(p.get(k) or "") for k in ("name", "description", "notes"))
    if _MATERNITY.search(text):
        return False
    return bool(_KIDS.search(_NOT_KIDS.sub(" ", text)))


def model_gender(char_gender: Optional[str]) -> Optional[str]:
    """``female`` / ``male`` for a model pick, hands and children included; None = no person."""
    g = (char_gender or "").removeprefix("hands_")
    g = CHILD_MODELS.get(g, g)
    return g if g in ("female", "male") else None


def mismatch(product: Optional[dict], char_gender: Optional[str]) -> Optional[str]:
    """A suggestion — never a refusal (18/11, the seller decides) — when the
    model is not of the gender a men's / women's product is made for."""
    if char_gender in ("female", "male") and for_kids(product):
        name = (product or {}).get("name") or "Sản phẩm này"
        return f"\"{name}\" là đồ trẻ em — nên chọn người mẫu Bé gái / Bé trai (hoặc chỉ quay bàn tay)."
    target = (product or {}).get("gender") or ""
    picked = model_gender(char_gender)
    if target in ("male", "female") and picked and picked != target:
        name = (product or {}).get("name") or "Sản phẩm này"
        return f"\"{name}\" là đồ dành cho {LABEL[target]} — nên chọn người mẫu {LABEL[target]}."
    return None


def for_product(product: Optional[dict], char_gender: Optional[str]) -> Optional[str]:
    """A DEFAULT pick (nobody chose it: the template's default, the AI's
    suggestion) moved to the product's gender, hands kept; anything else
    unchanged. An explicit pick of the seller is never passed through here."""
    if not mismatch(product, char_gender):
        return char_gender
    if char_gender in ("female", "male") and for_kids(product):
        # A children's product: the adult default becomes a child of the product's gender (or of the default's).
        target = (product or {}).get("gender") or ""
        return {"female": "girl", "male": "boy"}.get(target if target in ("female", "male") else char_gender, "girl")
    target = (product or {})["gender"]
    return f"hands_{target}" if str(char_gender or "").startswith("hands_") else target
