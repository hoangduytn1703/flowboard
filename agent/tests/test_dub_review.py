""""🔍 AI rà chất lượng": measured problems (no AI), the AI's fixes kept only when they are real fixes, the route."""
import json

import pytest

from flowboard.services import dub, dub_review
from flowboard.services.llm import gemini_api

CUES = [
    {"start": 0.0, "end": 2.0, "src": "我们开始吃饭吧", "text": "Chúng ta hãy tiến hành ăn cơm"},
    {"start": 2.0, "end": 3.0, "src": "这个非常非常重要的问题我们以后再慢慢讨论", "text": "Vấn đề rất rất quan trọng này chúng ta sẽ từ từ thảo luận sau nhé các bạn"},
    {"start": 3.0, "end": 5.0, "src": "地球", "text": "Trái Đất 地球"},
    {"start": 5.0, "end": 7.0, "src": "好", "text": "Được"},
    {"start": 7.0, "end": 9.0, "src": "再见", "text": "Tạm biệt"},
]
FIT = [{"i": 0, "text": "Chúng ta hãy tiến hành ăn cơm", "need": 1.05},
       {"i": 1, "text": "Vấn đề rất rất quan trọng này chúng ta sẽ từ từ thảo luận sau nhé các bạn", "need": 1.62},
       {"i": 3, "text": "Được", "silent": True},
       {"i": 4, "text": "Hẹn gặp lại", "need": 1.9}]  # line 5 was changed since that render: ignored


def fake_race(answer, seen=None):
    """gemini_api.race with one model that answers ``answer(prompt)`` (the race itself is tested in test_plan_ai)."""
    async def race(parts, accept, *, system=None, **kw):
        if seen is not None:
            seen["prompt"], seen["system"], seen["models"] = parts[0]["text"], system, kw.get("models")
        return gemini_api.RaceResult(accept(await answer(parts[0]["text"])), "gemini-3.5-flash")
    return race


def test_the_measured_checks_need_no_ai():
    lines = dub_review.lines_of(CUES, FIT, 9.0, dub_mode=True)
    found = dub_review.measure(lines, dub_mode=True, target="vi")
    kinds = {i: [n["kind"] for n in v] for i, v in found.items()}
    assert kinds[1][0] == "rushed" and "fast_sub" in kinds[1]  # sped up 1.62× and 70+ characters in one second
    assert "tràn sang câu sau" in found[1][0]["note"]  # past dub.MAX_SPEEDUP
    assert kinds[2] == ["untranslated"] and kinds[3] == ["silent"]
    assert 0 not in kinds and 4 not in kinds  # fine / measured on a text the line no longer has
    # subtitles only: no voice, so nothing about the voice
    sub = dub_review.measure(dub_review.lines_of(CUES, FIT, 9.0, dub_mode=False), dub_mode=False, target="vi")
    assert all(n["kind"] not in ("rushed", "silent") for v in sub.values() for n in v)


@pytest.mark.asyncio
async def test_the_ai_review_keeps_only_real_fixes_and_marks_rushed_lines(monkeypatch):
    seen = {}

    async def answer(prompt):
        return json.dumps({"issues": [
            {"line": 1, "kind": "literal", "note": "Dịch sát chữ: người Việt không nói 'tiến hành ăn'", "fix": "Mình ăn cơm thôi"},
            {"line": 2, "kind": "long", "note": "Dài quá", "fix": "Chuyện quan trọng này để sau mình bàn kỹ"},
            {"line": 3, "kind": "untranslated", "note": "Còn chữ Hán", "fix": "Trái Đất 地球 nhé"},  # Chinese kept: dropped
            {"line": 4, "kind": "long", "note": "x", "fix": "Được rồi, vậy thì tốt quá"},  # "shorter" but longer: dropped
            {"line": 5, "kind": "weird", "note": "", "fix": "Tạm biệt mọi người nhé"},
            {"line": 42, "kind": "meaning", "note": "out of range", "fix": "x"},
        ]})

    monkeypatch.setattr(gemini_api, "configured", lambda: True)
    monkeypatch.setattr(gemini_api, "race", fake_race(answer, seen))
    out = await dub_review.review(CUES, voice_fit=FIT, duration_s=9.0, title="Ăn cơm", language="zh", target="vi")
    assert [m for m, _ in seen["models"]] == ["gemini-3.5-flash", "gemini-3.8-flash"]  # no lite model for this
    assert "SHORTEN: voice needed 1.62x speed" in seen["prompt"] and "Vietnamese" in seen["system"]
    assert "我们开始吃饭吧 => Chúng ta hãy tiến hành ăn cơm" in seen["prompt"]
    by = {it["line"]: it for it in out["items"]}
    assert by[0]["fix"] == "Mình ăn cơm thôi" and by[0]["labels"][0] == "Dịch sát chữ, cứng"
    assert by[1]["fix"].startswith("Chuyện quan trọng") and by[1]["kinds"][:2] == ["long", "rushed"]
    assert by[2]["fix"] is None and by[2]["kinds"] == ["untranslated"]  # the measured problem stays, the bad fix goes
    assert by[3]["fix"] is None and by[3]["kinds"] == ["silent"]
    assert by[4]["kinds"] == ["unnatural"] and by[4]["notes"] == ["Chưa tự nhiên"]  # unknown kind → unnatural
    assert out["ai"] is True and out["note"] == "" and out["checked"] == 5


@pytest.mark.asyncio
async def test_when_the_ai_fails_the_measured_problems_still_come_back(monkeypatch):
    async def broken(prompt):
        raise gemini_api.GeminiAPIError("quota")

    monkeypatch.setattr(gemini_api, "configured", lambda: True)
    monkeypatch.setattr(gemini_api, "race", fake_race(broken))
    out = await dub_review.review(CUES, voice_fit=FIT, duration_s=9.0, target="vi")
    assert out["ai"] is False and "AI không rà được" in out["note"]
    assert [it["line"] for it in out["items"]] == [1, 2, 3] and all(it["fix"] is None for it in out["items"])


def test_the_review_route_reads_the_editors_lines(client, monkeypatch):
    async def answer(prompt):
        return json.dumps({"issues": [{"line": 1, "kind": "literal", "note": "Cứng", "fix": "Ăn cơm thôi"}]})

    monkeypatch.setattr(gemini_api, "configured", lambda: True)
    monkeypatch.setattr(gemini_api, "race", fake_race(answer))
    job = dub.Job(id="ab12cd34ef56", url=None, source_media_id="m", status="done", duration_s=4.0, mode="sub", sub_lang="vi")
    job.segments = [dub.Segment(0.0, 2.0, "吃饭", "Tiến hành ăn cơm"), dub.Segment(2.0, 4.0, "好", "Được")]
    dub.JOBS[job.id] = job
    try:
        r = client.post(f"/api/dub/jobs/{job.id}/review", json={})
        assert r.status_code == 200, r.text
        assert r.json()["items"][0]["fix"] == "Ăn cơm thôi"
        # the editor's own lines (a line split in two, not exported yet)
        r = client.post(f"/api/dub/jobs/{job.id}/review", json={"cues": [
            {"start": 0, "end": 1, "src": "吃", "text": "Tiến hành"}, {"start": 1, "end": 2, "src": "饭", "text": "ăn cơm"},
            {"start": 2, "end": 4, "src": "好", "text": "Được"}]})
        assert r.status_code == 200 and r.json()["checked"] == 3
        # subtitles in the source language: nothing translated to look at
        r = client.post(f"/api/dub/jobs/{job.id}/review", json={"lang": "orig"})
        assert r.status_code == 400 and "lời gốc" in r.json()["detail"]
    finally:
        dub.JOBS.pop(job.id, None)


@pytest.mark.asyncio
async def test_when_gemini_is_overloaded_the_ai_picked_in_settings_answers(monkeypatch):
    import flowboard.services.llm as llm
    from flowboard.services.llm import registry

    async def busy(prompt):
        raise gemini_api.GeminiAPIError("Gemini đang quá tải")

    asked = {}

    async def picked(feature, **kw):
        return "claude"

    async def run_llm(feature, prompt, **kw):
        asked.update(feature=feature, gemini_backup=kw.get("gemini_backup"))
        return json.dumps({"issues": [{"line": 1, "kind": "literal", "note": "Cứng", "fix": "Mình ăn cơm thôi"}]})

    monkeypatch.setattr(gemini_api, "configured", lambda: True)
    monkeypatch.setattr(gemini_api, "race", fake_race(busy))
    monkeypatch.setattr(registry, "picked_ai", picked)
    monkeypatch.setattr(llm, "run_llm", run_llm)
    out = await dub_review.review(CUES, voice_fit=FIT, duration_s=9.0, target="vi")
    assert out["ai"] is True and asked == {"feature": "auto_prompt", "gemini_backup": False}
    assert out["items"][0]["fix"] == "Mình ăn cơm thôi"
