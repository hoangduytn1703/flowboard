""""🔍 AI rà chất lượng" in the editor (1/12) — optional: it runs only when the button is pressed, never on its own,
and nothing is saved until the seller takes a suggestion (one undo step) and exports again.

The free Google translation (the default) keeps the words but often sounds like a machine: word for word, calqued
from Chinese, the wrong particle, "anh / em / bạn" mixed up. Two checks, shown together line by line:

* :func:`measure` — no AI: what the last render saw. A line the voice had to speed up a lot (``need``, from
  ``Job.voice_fit``), a line left silent (the voice could not read it), a subtitle with more characters per second
  than a viewer reads, source words left untranslated.
* :func:`review` — one AI pass per ~120 lines (the free Gemini key pool; the AI picked in Settings when no key):
  the lines that read wrong (meaning, too literal, unnatural, forms of address, a term rendered two ways, too long
  for its time) with a whole better line each. Lines measured as rushed are sent marked SHORTEN.
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

#: Lines per AI call, and calls at once.
BATCH_LINES = 120
PARALLEL = 3
#: asked at the same time, the first good answer wins (one model busy with 503s no longer holds the check up); no
#: "lite" model here — its rewrites are too plain for a translation review
RACE_MODELS = [("gemini-3.5-flash", "low"), ("gemini-3.8-flash", "low")]
RACE_DEADLINE_S = 75.0
#: the AI picked in Settings, when Gemini could not answer
BACKUP_TIMEOUT_S = 240.0
MAX_ISSUES = 600
#: a voice that had to be sped up this much sounds rushed (the dub caps the speed-up at dub.MAX_SPEEDUP)
RUSHED = 1.3
#: subtitle characters per second over which a viewer cannot keep up (Vietnamese counts its marks as letters:
#: 17 flagged half the lines of a normal video, 20 keeps the real ones)
FAST_CPS = 20.0

KINDS: dict[str, str] = {
    "meaning": "Sai nghĩa",
    "literal": "Dịch sát chữ, cứng",
    "unnatural": "Chưa tự nhiên",
    "pronoun": "Xưng hô lệch",
    "term": "Thuật ngữ / tên không thống nhất",
    "long": "Dài quá so với thời gian",
    "untranslated": "Còn chữ chưa dịch",
    # measured, not from the AI
    "rushed": "Giọng phải đọc nhanh",
    "silent": "Giọng không đọc được",
    "fast_sub": "Phụ đề đọc không kịp",
}
#: what each kind is about: the translation (fixed by a better line) or the voice / timing
TRANSLATION_KINDS = ("meaning", "literal", "unnatural", "pronoun", "term", "long", "untranslated")

LANG_NAMES = {"vi": "Vietnamese", "en": "English", "zh": "Simplified Chinese", "ja": "Japanese", "ko": "Korean",
              "th": "Thai", "id": "Indonesian", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese",
              "ru": "Russian"}

_SYSTEM = (
    "You are a senior subtitle and dubbing editor whose mother tongue is {lang}. The lines below were machine-translated "
    "(free Google Translate) into {lang} from speech recognition of a short video, then {use}. Find the lines a native "
    "{lang} viewer would find wrong or awkward, and write a better line for each.\n"
    "Report a line ONLY for a real problem, with one kind:\n"
    "- meaning: says something different from the source (mistranslation, wrong subject, a negation or a number lost).\n"
    "- literal: word for word / calqued from the source language, stiff word order, Sino-Vietnamese or bookish words a "
    "normal speaker would not say — it sounds like a machine.\n"
    "- unnatural: grammatical but not how a {lang} narrator talks (wrong particle or register, repeated words, clumsy).\n"
    "- pronoun: forms of address that do not match the rest of the video or the speaker.\n"
    "- term: the same term or name rendered differently from the other lines.\n"
    "- long: too long for its time — every line marked SHORTEN, or one over its word budget: say the same in fewer words.\n"
    "- untranslated: source-language words left in the line.\n"
    "fix = the WHOLE new line in {lang}, natural spoken {lang} of a confident narrator. Keep the meaning and the facts of "
    "the source line exactly (numbers, names, units); never merge, split or move content between lines (a sentence may "
    "run over two lines — keep each half in its line); keep proper names as they are unless they are wrong; stay within "
    "the line's word budget when one is given, and never make a line longer than it is unless its meaning was lost.\n"
    "note = one short sentence IN VIETNAMESE saying what is wrong (e.g. \"Dịch sát chữ: người Việt không nói "
    "'tiến hành ăn'\").\n"
    "Do not list lines that are fine; no rewrites of taste. Use the title and the neighbouring lines for context. "
    "Output ONLY the JSON object."
)

_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "issues": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "line": {"type": "INTEGER"}, "kind": {"type": "STRING"}, "note": {"type": "STRING"},
            "fix": {"type": "STRING"}}, "required": ["line", "kind", "note", "fix"]}},
    },
    "required": ["issues"],
}


class ReviewError(RuntimeError):
    pass


@dataclass
class Line:
    start: float
    end: float
    src: str
    text: str
    #: seconds the line may be spoken in (its slot + the pause after it)
    window: float = 0.0
    #: the voice's natural length / window at the last render (None = not measured, or the line changed since)
    need: Optional[float] = None
    silent: bool = False


def _clean(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def lines_of(cues: list[dict], voice_fit: list[dict], duration_s: float, *, dub_mode: bool) -> list[Line]:
    """The editor's lines with the time each may be spoken in and, for a dubbed video, how the voice met them last
    time (an entry only counts while the line still has the text it had then)."""
    out: list[Line] = []
    for c in cues:
        try:
            start, end = float(c.get("start") or 0), float(c.get("end") or 0)
        except (TypeError, ValueError):
            start = end = 0.0
        out.append(Line(start=start, end=max(start, end), src=_clean(c.get("src")), text=_clean(c.get("text"))))
    for i, ln in enumerate(out):
        nxt = out[i + 1].start if i + 1 < len(out) else (duration_s or ln.end)
        ln.window = max(0.4, max(ln.end, nxt) - ln.start)
    if dub_mode:
        for v in voice_fit or []:
            try:
                i = int(v.get("i"))
            except (TypeError, ValueError, AttributeError):
                continue
            if 0 <= i < len(out) and _clean(v.get("text")) == out[i].text and out[i].text:
                if v.get("silent"):
                    out[i].silent = True
                elif isinstance(v.get("need"), (int, float)):
                    out[i].need = float(v["need"])
    return out


def word_budget(ln: Line) -> int:
    from flowboard.services.dub import WORDS_PER_SECOND

    return max(2, int(ln.window * WORDS_PER_SECOND))


def measure(lines: list[Line], *, dub_mode: bool, target: str) -> dict[int, list[dict]]:
    """``{line index: [{kind, note}]}`` found without any AI."""
    from flowboard.services.dub import MAX_SPEEDUP
    from flowboard.services.free_translate import CJK

    found: dict[int, list[dict]] = {}
    for i, ln in enumerate(lines):
        notes: list[dict] = []
        if not ln.text:
            continue
        if dub_mode and ln.silent:
            notes.append({"kind": "silent", "note": "Giọng không đọc được câu này nên đang để im — sửa chữ rồi Xuất lại."})
        elif dub_mode and ln.need and ln.need >= RUSHED:
            late = " — vẫn không vừa, giọng tràn sang câu sau" if ln.need > MAX_SPEEDUP else ""
            notes.append({"kind": "rushed", "note": f"Giọng phải đọc nhanh {ln.need:.2f}× mới vừa chỗ{late}; câu ngắn lại sẽ nghe tự nhiên hơn."})
        span = max(0.1, ln.end - ln.start)
        cps = len(ln.text) / span
        if cps > FAST_CPS and len(ln.text) > 12:
            notes.append({"kind": "fast_sub", "note": f"Phụ đề {cps:.0f} ký tự/giây (người xem đọc kịp khoảng {FAST_CPS:.0f})."})
        if target in ("vi", "en", "id", "es", "fr", "de", "pt", "ru", "th") and CJK.search(ln.text):
            notes.append({"kind": "untranslated", "note": "Còn chữ Hán / Nhật / Hàn chưa dịch trong câu."})
        if notes:
            found[i] = notes
    return found


def _fix_ok(old: str, new: str, kind: str, target: str) -> bool:
    """A suggestion is kept only when it is a fix: not the same line, no source characters put back in, not grown far
    past the line, and shorter when shortening was the point (the word budget is only a guide in the prompt — a
    shorter line helps even when it still cannot fit a very short slot)."""
    from flowboard.services.free_translate import CJK

    if not new or new == old:
        return False
    if target not in ("zh", "ja", "ko") and CJK.search(new):
        return False
    if len(new) > max(len(old) * 1.6 + 20, 40):
        return False
    if kind == "long" and len(new) >= len(old):
        return False
    return True


def _parse(raw: Any, start: int, count: int, lines: list[Line], *, target: str) -> dict[int, dict]:
    if not isinstance(raw, dict):
        raise ReviewError("câu trả lời của AI không đúng dạng")
    out: dict[int, dict] = {}
    for it in raw.get("issues") or []:
        if not isinstance(it, dict):
            continue
        try:
            i = int(it.get("line")) - 1
        except (TypeError, ValueError):
            continue
        if not (start <= i < start + count) or i >= len(lines) or not lines[i].text:
            continue
        kind = str(it.get("kind") or "").strip().lower()
        if kind not in TRANSLATION_KINDS:
            kind = "unnatural"
        fix = _clean(it.get("fix"))
        note = _clean(it.get("note"))[:220] or KINDS[kind]
        if not _fix_ok(lines[i].text, fix, kind, target):
            logger.info("dub_review: line %d fix dropped (%s): %r → %r", i + 1, kind, lines[i].text, fix)
            continue
        if i not in out:  # the first issue of a line wins (one fix per line)
            out[i] = {"kind": kind, "note": note, "fix": fix}
    return out


def _rows(lines: list[Line], start: int, end: int, *, dub_mode: bool) -> list[str]:
    rows = []
    for i in range(start, end):
        ln = lines[i]
        tags = [f"{ln.start:.1f}-{ln.end:.1f}s"]
        if dub_mode:
            tags.append(f"<= {word_budget(ln)} words")
            if ln.need and ln.need >= RUSHED:
                tags.append(f"SHORTEN: voice needed {ln.need:.2f}x speed")
        else:
            tags.append(f"<= {int(max(0.1, ln.end - ln.start) * FAST_CPS)} characters")
        rows.append(f"{i + 1}. [{', '.join(tags)}] {ln.src or '-'} => {ln.text or '(empty)'}")
    return rows


_JSON_ONLY = ("\n\nAnswer with this JSON only: {\"issues\": [{\"line\": 1, \"kind\": \"literal\", \"note\": \"...\", "
              "\"fix\": \"...\"}]}")


async def _ask(prompt: str, system: str, accept: Callable[[str], Any]) -> Any:
    """The free Gemini key pool first (two models at once, the first answer ``accept`` takes). When Google is overloaded
    and neither answers, the AI picked in Settings (Claude CLI…) tries once — and with no Gemini key it is the one asked."""
    from flowboard.services.llm import gemini_api, run_llm
    from flowboard.services.llm.registry import picked_ai

    if gemini_api.configured():
        try:
            won = await gemini_api.race([gemini_api.text_part(prompt)], accept, system=system, response_schema=_SCHEMA,
                                        models=RACE_MODELS, deadline_s=RACE_DEADLINE_S)
            return won.value
        except Exception as exc:  # noqa: BLE001 — the backup below says the same when it is not there
            if not await picked_ai("auto_prompt"):
                raise
            logger.info("dub_review: Gemini gave no answer (%s) — the AI picked in Settings tries", exc)
            text = await run_llm("auto_prompt", prompt + _JSON_ONLY, system_prompt=system, timeout=BACKUP_TIMEOUT_S,
                                 effort="low", gemini_backup=False)
            return accept(text)
    return accept(await run_llm("auto_prompt", prompt + _JSON_ONLY, system_prompt=system, timeout=BACKUP_TIMEOUT_S))


async def review(cues: list[dict], *, voice_fit: list[dict], duration_s: float, title: str = "", language: str = "",
                 target: str = "vi", dub_mode: bool = True,
                 progress: Optional[Callable[[int, int], None]] = None) -> dict[str, Any]:
    """→ ``{items: [{line, kinds, labels, notes, fix, text, src}], checked, ai, note}`` — every line with something
    to look at, in order. ``ai`` False = only the measured problems (the AI part failed: ``note`` says why)."""
    from flowboard.services.llm import gemini_api

    lines = lines_of(cues, voice_fit, duration_s, dub_mode=dub_mode)
    if not any(ln.text for ln in lines):
        raise ReviewError("video này chưa có câu nào để rà")
    found = measure(lines, dub_mode=dub_mode, target=target)
    lang = LANG_NAMES.get(target, "Vietnamese")
    use = "read aloud by a Vietnamese text-to-speech voice in the time each line has" if dub_mode else "shown as subtitles"
    system = _SYSTEM.format(lang=lang, use=use)
    starts = list(range(0, len(lines), BATCH_LINES))
    sem = asyncio.Semaphore(PARALLEL)
    fixes: dict[int, dict] = {}
    errors: list[str] = []
    done = 0

    async def one(start: int) -> None:
        nonlocal done
        end = min(len(lines), start + BATCH_LINES)
        prompt = (f"Video title: {title or '-'}\nSource language: {language or 'unknown'}\nTarget language: {lang}\n"
                  f"LINES (number. [time, limit] source => {lang}), {end - start} of {len(lines)}:\n"
                  + "\n".join(_rows(lines, start, end, dub_mode=dub_mode)))
        def accept(text: str) -> dict[int, dict]:  # a bad answer (not JSON / not the shape) lets the other model win
            try:
                return _parse(gemini_api.parse_json(text), start, end - start, lines, target=target)
            except ReviewError as exc:
                raise ValueError(str(exc)) from exc

        async with sem:
            try:
                fixes.update(await _ask(prompt, system, accept))
            except Exception as exc:  # noqa: BLE001 — one part failing leaves the others (and the measured checks)
                logger.warning("dub_review: lines %d+ failed: %s", start + 1, exc)
                errors.append(str(exc)[:200])
        done += 1
        if progress:
            progress(done, len(starts))

    await asyncio.gather(*(one(s) for s in starts))
    items: list[dict] = []
    for i in sorted(set(found) | set(fixes)):
        kinds = [n["kind"] for n in found.get(i, [])]
        notes = [n["note"] for n in found.get(i, [])]
        fix = None
        if i in fixes:
            kinds.insert(0, fixes[i]["kind"])
            notes.insert(0, fixes[i]["note"])
            fix = fixes[i]["fix"]
        items.append({"line": i, "kinds": kinds, "labels": [KINDS.get(k, k) for k in kinds], "notes": notes, "fix": fix,
                      "text": lines[i].text, "src": lines[i].src})
        if len(items) >= MAX_ISSUES:
            break
    ai_ok = len(errors) < len(starts)
    note = ""
    if errors:
        note = (f"AI không rà được {len(errors)}/{len(starts)} phần ({errors[0]})" if ai_ok
                else f"AI không rà được ({errors[0]}) — chỉ còn các lỗi đo được")
    return {"items": items, "checked": len(lines), "ai": ai_ok, "note": note}
