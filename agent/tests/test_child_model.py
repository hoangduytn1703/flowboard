"""Child models (Bé gái / Bé trai) for children's products.

Measured on Flow 6/12: a dressed child alone came out 3 of 3, a mother next
to her child came out when nobody touched the child, and the same still was
dropped 2 of 2 when the motion had the mother straighten the child's top. So
the model can be a child, and every writer of scenes is told to keep hands
off the child and the clothes.
"""
from __future__ import annotations

from flowboard.services import clip_style, product_gender, script_tailor, templates


def test_every_template_offers_a_girl_and_a_boy_between_the_adults_and_the_hands():
    for t in templates.list_templates():
        field = next(i for i in t["inputs"] if i["key"] == "charGender")
        keys = [o[0] for o in field["options"]]
        assert "girl" in keys and "boy" in keys, t["id"]
        assert keys.index("girl") < keys.index("hands_female"), t["id"]
        assert keys.count("girl") == 1  # loading twice must not double them


def test_a_child_model_replaces_the_adult_look_and_marks_every_scene():
    spec = templates.render(templates.get_template("fashion_ad"), {"charGender": "girl", "charCountry": "vn"})
    model = next(n for n in spec["nodes"] if n["type"] == "character")
    assert model["data"]["charGender"] == "girl"
    assert "6-8 years" in model["data"]["charExtras"] and "20s" not in model["data"]["charExtras"]
    shots = [n for n in spec["nodes"] if n["type"] in ("image", "video")]
    assert shots and all(clip_style.CHILD_MARKER in n["data"]["prompt"] for n in shots)
    assert all("Vietnamese girl" in n["data"]["prompt"] for n in shots)
    # an adult model's clip carries no such sentence
    adult = templates.render(templates.get_template("fashion_ad"), {"charGender": "female"})
    assert not any(clip_style.CHILD_MARKER in str(n["data"].get("prompt")) for n in adult["nodes"])


def test_the_scene_writer_is_told_who_the_child_is_and_what_never_happens():
    line = clip_style.person_line("boy", "vn")
    assert "Vietnamese boy" in line and "never an adult" in line and "he / his" in line
    assert "an adult's hand on the child" in line and "fully dressed" in line and "WEARS the item" in line
    assert "REQUIRED: the child is IN the picture" in line   # 6/12: the writer made all 4 scenes a flat-lay
    assert "she / her" in clip_style.person_line("girl", "vn")
    # adults are as before
    assert clip_style.person_line("female", "vn") == "PERSON: the model is a Vietnamese woman — write she / her."
    # the plans written from a link / a reference video know about children's products too
    from flowboard.services import reference_video

    assert "CHILDREN'S PRODUCTS" in reference_video.plan_rules(False)


def test_the_rewrite_keeps_the_child_sentence_at_the_end_of_both_prompts(monkeypatch):
    import asyncio
    import json

    tail = clip_style.child_instruction("girl", "vn")
    scenes = [{"title": "Cảnh 1", "image_prompt": "Old still." + tail, "video_prompt": "Old motion." + tail, "voice": "cũ"}]
    seen: dict = {}

    async def fake_llm(feature, prompt, **kw):
        seen["prompt"] = prompt
        return json.dumps([{"image_prompt": "A girl in the yellow T-shirt holds a ball.",
                            "video_prompt": "0-3s: she bounces the ball. Audio: a bounce.", "voice": "Áo mềm lắm nè"}])

    monkeypatch.setattr(script_tailor, "run_llm", fake_llm)
    product = {"name": "Áo thun bé gái", "description": "yellow cotton T-shirt for girls", "category": "fashion",
               "selling_points": "", "notes": "", "price": "", "media_ids": []}
    out = asyncio.run(script_tailor.tailor_scenes(scenes, product, person=clip_style.person_line("girl", "vn")))
    # the rewrite says who is in each picture, so only the guard is put back — never "show the child instead"
    assert out[0]["image_prompt"].rstrip().endswith(clip_style.CHILD_GUARD)
    assert out[0]["video_prompt"].rstrip().endswith(clip_style.CHILD_GUARD)
    assert "show the child instead" not in out[0]["image_prompt"]
    again = asyncio.run(script_tailor.tailor_scenes(
        [{"title": "Cảnh 1", "image_prompt": out[0]["image_prompt"], "video_prompt": out[0]["video_prompt"], "voice": ""}],
        product, person=clip_style.person_line("girl", "vn")))
    assert again[0]["video_prompt"].count(clip_style.CHILD_MARKER) == 1   # a second rewrite does not stack it
    assert clip_style.CHILD_MARKER not in seen["prompt"].split("SCENES")[-1] or "Old still." in seen["prompt"]
    assert "CHILD MODEL RULES" in seen["prompt"]


def test_a_childrens_product_is_recognised_and_moves_the_default_model_to_a_child():
    kids = [
        {"name": "Bộ đồ bé gái áo thun in vịt + quần short jean"},
        {"name": "Áo khoác trẻ em chống nắng", "gender": ""},
        {"name": "Kids cotton pajama set", "description": "soft pajamas for children 3-8 years"},
        {"name": "Giày thể thao cho bé 4-10 tuổi"},
    ]
    assert all(product_gender.for_kids(p) for p in kids)
    grown = [
        {"name": "Đầm bầu công sở", "notes": "mẹ bầu mặc thoải mái, tốt cho em bé"},
        {"name": "Áo baby tee nữ form ôm"},
        {"name": "Váy hot girl dự tiệc"},
        {"name": "Áo sơ mi nam công sở", "notes": "phù hợp 18-25 tuổi"},
        {"name": "Gối chữ U cho mẹ và bé"},
    ]
    assert not any(product_gender.for_kids(p) for p in grown)

    girl = {"name": "Váy công chúa bé gái", "gender": "female"}
    assert product_gender.for_product(girl, "female") == "girl"
    assert product_gender.for_product({"name": "Áo thun bé trai", "gender": "male"}, "female") == "boy"
    assert product_gender.for_product({"name": "Áo khoác trẻ em", "gender": ""}, "male") == "boy"
    assert "Bé gái / Bé trai" in (product_gender.mismatch(girl, "female") or "")
    # a child model is never "the wrong gender", hands stay hands, and a pick of the seller is theirs
    assert product_gender.mismatch(girl, "girl") is None
    assert product_gender.for_product(girl, "hands_female") == "hands_female"
    assert product_gender.model_gender("boy") == "male"


def test_the_product_row_says_it_is_for_children(client):
    r = client.post("/api/products", json={"name": "Bộ đồ bé gái mùa hè", "category": "fashion"})
    assert r.status_code == 200, r.text
    assert r.json()["for_kids"] is True
    r = client.post("/api/products", json={"name": "Áo sơ mi nữ công sở", "category": "fashion"})
    assert r.json()["for_kids"] is False
