"""Dub editor 29/12: "Giãn / thu video" — the video itself wider / taller than its own shape, each side on its own and
in a chosen direction; the text and the subtitles, drawn on the output frame afterwards, keep their shape."""
from __future__ import annotations

import shutil
import subprocess

import pytest

from flowboard.services import dub, dub_remotion

NEED_FFMPEG = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _st(**kw):
    return dub.normalize_stretch(kw)


def test_the_setting_is_normalized_and_an_untouched_video_has_none():
    assert dub.normalize_layout(None)["stretch"] is None
    assert _st(w=1, h=1.004, ay="up") is None and dub.normalize_stretch("x") is None
    assert _st(h=1.3) == {"w": 1.0, "h": 1.3, "ax": "both", "ay": "both"}
    assert _st(h=9, w=0.1, ax="left", ay="down") == {"w": 0.5, "h": 3.0, "ax": "left", "ay": "down"}
    assert _st(h=1.2, ax="up", ay="left") == {"w": 1.0, "h": 1.2, "ax": "both", "ay": "both"}


def test_a_template_keeps_it_and_the_export_knows_there_is_something_to_draw(tmp_path):
    look = dub.normalize_look_preset({"layout": {"stretch": {"h": 1.4, "ay": "up"}}})
    assert look["layout"]["stretch"] == {"w": 1.0, "h": 1.4, "ax": "both", "ay": "up"}
    job = dub.Job(id="s1", url=None, source_media_id="m", sub_lang="none")
    assert not dub.has_picture_layers(job)
    dub.apply_look(job, look)
    assert job.layout["stretch"]["h"] == 1.4 and dub.has_picture_layers(job)
    spec = dub_remotion.build_spec(src=tmp_path / "a.mp4", out=tmp_path / "b.mp4", cues=[], layout=job.layout, style="rm_box",
                                   width=720, height=1280, duration_s=1)
    assert spec["props"]["layout"]["stretch"]["ay"] == "up"


@pytest.mark.parametrize("ay,top,bottom", [("both", 0.3, 0.7), ("up", 0.2, 0.6), ("down", 0.4, 0.8)])
def test_it_grows_the_way_that_was_picked(ay, top, bottom):
    # a 1000×200 video in the middle of a 1000×1000 frame lies at 400–600; twice as tall
    canvas = dub.normalize_canvas({"aspect": "1:1", "fit": "black"})
    part, (x, y, w, h) = dub.stretched_place(1000, 200, 1000, 1000, canvas, _st(h=2, ay=ay))
    assert part == (0, 0, 1000, 200) and (x, w) == (0, 1000)
    assert (y / 1000, (y + h) / 1000) == (top, bottom)


def test_what_goes_past_the_frame_is_cut_from_the_source():
    # no format: twice as tall fills the frame with the middle half, or with the half next to the edge that stays
    assert dub.stretched_place(640, 360, 640, 360, None, _st(h=2)) == ((0, 90, 640, 180), (0, 0, 640, 360))
    assert dub.stretched_place(640, 360, 640, 360, None, _st(h=2, ay="up")) == ((0, 180, 640, 180), (0, 0, 640, 360))
    assert dub.stretched_place(640, 360, 640, 360, None, _st(h=2, ay="down")) == ((0, 0, 640, 180), (0, 0, 640, 360))
    # covering a format, half as wide: more of the source shows and it still covers
    canvas = dub.normalize_canvas({"aspect": "1:1", "fit": "crop"})
    assert dub.stretched_place(400, 200, 200, 200, canvas, _st(w=0.5)) == ((0, 0, 400, 200), (0, 0, 200, 200))
    # nothing changes for a video that is not stretched
    assert dub.canvas_filter(None, 640, 360, 640, 360) == ""


def _frame(video, at=0.5):
    from PIL import Image

    out = video.with_suffix(".png")
    subprocess.run([shutil.which("ffmpeg"), "-y", "-v", "error", "-ss", str(at), "-i", str(video), "-frames:v", "1", str(out)], check=True)
    return Image.open(out).convert("RGB")


def _rows(img, test):
    """First and last row whose middle pixel passes ``test``."""
    hit = [y for y in range(img.height) if test(img.getpixel((img.width // 2, y)))]
    return (hit[0], hit[-1]) if hit else None


@NEED_FFMPEG
@pytest.mark.parametrize("fit", ["blur", "black", "color", "grid", "crop", None])
@pytest.mark.parametrize("fps", [None, "10"])
def test_the_picture_is_stretched_and_the_text_on_it_is_not(tmp_path, fit, fps):
    ffmpeg = shutil.which("ffmpeg")
    src = tmp_path / "src.mp4"
    subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=red:size=320x180:rate=10:duration=1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)], check=True)
    title = {"role": "text", "text": "HHHH", "x": 0.5, "y": 0.5, "size": 2, "color": "#00ff00"}

    def render(stretch, name):
        lay = {"texts": [title], "stretch": stretch, **({"canvas": {"aspect": "9:16", "fit": fit}} if fit else {})}
        w, h = dub.canvas_size(320, 180, lay)
        ass = dub.write_sub_ass([], tmp_path / f"{name}.ass", width=w, height=h, style="outline", layout=lay, total_s=1)
        graph = dub.video_filter(ass, w, h, lay, source=(320, 180), fps=fps)
        out = tmp_path / f"{name}.mp4"
        subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(src), "-filter_complex", graph, "-map", "[v]", "-t", "1",
                        "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", str(out)], check=True)
        img = _frame(out)
        assert img.size == (w, h)
        return img

    plain, tall = render(None, "plain"), render({"h": 1.5, "ay": "down"}, "tall")
    text = lambda p: p[1] > 150 and p[0] < 110  # noqa: E731
    count = lambda im: sum(1 for y in range(im.height) for x in range(im.width) if text(im.getpixel((x, y))))  # noqa: E731
    assert count(plain) > 30 and abs(count(plain) - count(tall)) <= count(plain) * 0.12  # the same letters
    if fit in ("black", "color", "grid"):
        red = lambda p: p[0] > 200 and p[1] < 60  # noqa: E731
        (a0, a1), (b0, b1) = _rows(plain, red), _rows(tall, red)
        assert abs(a0 - b0) <= 2  # the top edge stays
        assert abs((b1 - b0) - (a1 - a0) * 1.5) <= 4
