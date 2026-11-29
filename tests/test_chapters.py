"""Chapter clips: auto units from the lesson flow, Claude's chapters (faked), the web API and the CLI."""

import json
import threading
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from sequenceguider import chapters as C
from sequenceguider.cli import app as cli
from sequenceguider.figures import FigureLibrary
from sequenceguider.web import App, make_server
from tests.test_web import call

LIB = FigureLibrary.load()


def transcript(duration=1200):
    """A line every 8 s, with a 5 s pause at 330 s (a natural place to cut the long section)."""
    segs, t, i = [], 2.0, 0
    while t < duration - 5:
        segs.append({"start": t, "end": t + 6, "text": f"Línea número {i}, el eje y la pierna.", "ko": f"{i}번째 줄, 축과 다리 이야기예요.", "speaker": ""})
        t += 8 if abs(t - 322) > 4 else 13
        i += 1
    return {"language": "es", "duration_s": duration, "whisper_model": "turbo", "speakers": [], "segments": segs}


NOTES = {
    "title": "오초와 히로", "summary": "", "duration_s": 1200, "role": "follower",
    "figure_names": {"ocho_atras": "오초 아뜨라스", "giro": "히로"},
    "sections": [
        {"start": 0, "end": 60, "title": "워밍업", "summary": "걷기로 몸을 풀었다.", "figures": []},
        {"start": 60, "end": 700, "title": "오초 아뜨라스", "summary": "피벗을 길게 연습했다.", "figures": ["ocho_atras"]},
        {"start": 700, "end": 730, "title": "물 마시기", "summary": "", "figures": []},
        {"start": 730, "end": 1200, "title": "히로", "summary": "히로의 중심을 지켰다.", "figures": ["giro"]},
    ],
    "key_points": [
        {"t": 90, "point": "피벗 전에 축을 먼저 세운다", "detail": "골반이 먼저 돌면 안 돼요", "kind": "principle", "role": "follower", "quote": ""},
        {"t": 95, "point": "무릎을 살짝 굽힌 채 피벗", "detail": "", "kind": "correction", "role": "follower", "quote": ""},
        {"t": 400, "point": "오초의 크기는 리더가 정한다", "detail": "", "kind": "technique", "role": "all", "quote": ""},
        {"t": 800, "point": "히로는 원의 중심을 지킨다", "detail": "", "kind": "principle", "role": "all", "quote": ""},
        {"t": 1100, "point": "끝에서 콜렉트", "detail": "", "kind": "correction", "role": "all", "quote": ""},
    ],
}


def test_units_cut_long_sections_and_join_short_ones():
    tr = transcript()
    us = C.units(NOTES, tr["segments"], 1200)
    lengths = [u["end"] - u["start"] for u in us]
    assert all(C.MIN_LEN <= x <= C.MAX_LEN + C.MIN_LEN for x in lengths), lengths
    assert us[0]["start"] == 0 and us[-1]["end"] == 1200
    assert all(a["end"] == b["start"] for a, b in zip(us, us[1:]))  # no gaps, no overlaps
    ocho = [u for u in us if u["title"].startswith("오초 아뜨라스")]
    assert len(ocho) == 6 and ocho[0]["title"] == "오초 아뜨라스 (1/6)" and ocho[-1]["title"] == "오초 아뜨라스 (6/6)"
    starts = [u["start"] for u in us]
    assert 399.0 in starts  # a key point (said from 399 s) starts its own clip
    lines = {x["start"] for x in tr["segments"]}
    assert all(t in lines or t in (0, 60, 730) for t in starts)  # every cut is where a line starts, never mid-sentence
    assert not any(u["title"] == "물 마시기" for u in us)  # 30 s break joined its neighbour


def test_each_clip_has_one_line_and_a_quiz():
    chs = C.build(NOTES, transcript()["segments"], 1200)
    first_ocho = next(c for c in chs if "오초" in c["title"])
    assert first_ocho["point"] == "무릎을 살짝 굽힌 채 피벗"  # the correction over the principle
    assert first_ocho["figure_names"] == {"ocho_atras": "오초 아뜨라스"}
    assert chs[0]["point"] == "걷기로 몸을 풀었다."  # no key point: the section summary
    no_point = [c for c in chs if not c["key_points"]]
    assert all(c["point"] for c in chs) and no_point  # some clips fall back to the summary or a transcript line
    with_quiz = [c for c in chs if c["quiz"]]
    assert [c["point"] for c in with_quiz] == ["무릎을 살짝 굽힌 채 피벗", "오초의 크기는 리더가 정한다",
                                               "히로는 원의 중심을 지킨다", "끝에서 콜렉트"]  # only clips with a key point
    for c in with_quiz:
        q = c["quiz"]
        assert q["choices"][q["answer"]] == c["point"] and len(set(q["choices"])) == len(q["choices"]) <= 4
        assert not {k["point"] for k in c["key_points"]} & (set(q["choices"]) - {c["point"]})  # no right answer among the wrong ones
    assert len({c["id"] for c in chs}) == len(chs)
    assert C.build(NOTES, transcript()["segments"], 1200) == chs  # same lesson, same chapters and quiz order


def test_lesson_without_sections_is_still_cut():
    notes = {"duration_s": 600, "key_points": [], "sections": []}
    chs = C.build(notes, transcript(600)["segments"], 600)
    assert len(chs) >= 3 and all(c["point"] for c in chs)


class FakeClaude:
    def __init__(self, out):
        self.out, self.requests = out, []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kw):
        self.requests.append(kw)
        msg = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(self.out))])
        return nullcontext(SimpleNamespace(get_final_message=lambda: msg))


AI = {"chapters": [
    {"start": 62, "end": 250, "title": "피벗 준비", "point": "축 먼저, 피벗은 그다음", "detail": "골반이 먼저 돌면 축이 무너져요",
     "figures": ["ocho_atras", "nope"],
     "quiz": {"question": "피벗 전에 먼저 할 것은?", "choices": ["축 세우기", "골반 돌리기", "발 모으기"], "answer": 0, "explain": "축이 먼저"}},
    {"start": 240, "end": 700, "title": "오초 크기", "point": "크기는 리더가", "detail": "",
     "figures": [], "quiz": {"question": "?", "choices": ["a", "a"], "answer": 5, "explain": ""}},  # broken quiz
    {"start": 750, "end": 760, "title": "너무 짧음", "point": "x", "detail": "", "figures": [],
     "quiz": {"question": "q", "choices": ["a", "b"], "answer": 0, "explain": ""}},
    {"start": 800, "end": 9999, "title": "히로 중심", "point": "원의 중심을 지킨다", "detail": "", "figures": ["giro"],
     "quiz": {"question": "히로에서 지킬 것은?", "choices": ["중심", "속도", "음악", "시선"], "answer": 0, "explain": ""}},
]}


def test_claude_chapters_are_cleaned():
    claude = FakeClaude(AI)
    chs = C.make(transcript()["segments"], NOTES, 1200, LIB, claude, role="follower")
    assert [c["title"] for c in chs] == ["피벗 준비", "오초 크기", "히로 중심"]  # the 10 s one is dropped
    assert chs[1]["start"] == 250  # no overlap with the one before
    assert chs[2]["end"] == 1200  # clamped into the video
    assert chs[0]["figures"] == ["ocho_atras"] and chs[0]["quiz"]["kind"] == "ai"
    assert chs[1]["quiz"]["kind"] == "auto"  # the broken quiz falls back to "which line is this clip's"
    assert chs[0]["key_points"][0]["point"] == "피벗 전에 축을 먼저 세운다"
    req = claude.requests[0]
    assert "팔로워" in req["system"] and "자동으로 나눈 구간" in req["messages"][0]["content"]


def test_claude_returning_nothing_is_an_error():
    with pytest.raises(Exception, match="챕터"):
        C.make(transcript()["segments"], NOTES, 1200, LIB, FakeClaude({"chapters": []}))


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "ocho_sequenceguider"
    folder.mkdir()
    (folder / "notes.json").write_text(json.dumps(NOTES, ensure_ascii=False), encoding="utf-8")
    (folder / "transcript.json").write_text(json.dumps(transcript(), ensure_ascii=False), encoding="utf-8")
    (folder / "lesson.json").write_text(json.dumps({"title": "오초와 히로", "media": [
        {"id": "main", "label": "", "src": "https://youtu.be/abcdefghijk", "dir": "", "analyze": False}]}), encoding="utf-8")
    return tmp_path


def test_api_and_quiz(home):
    srv = make_server(home, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        status, _, body = call(base, "/api/lessons/ocho_sequenceguider/media/main/chapters")
        data = json.loads(body)
        assert status == 200 and data["source"] == "auto" and data["results"] == {}
        c = data["chapters"][1]
        wrong = (c["quiz"]["answer"] + 1) % len(c["quiz"]["choices"])
        r = json.loads(call(base, "/api/chapters/quiz", "POST", {"lesson": "ocho_sequenceguider", "media": "main",
                                                                 "chapter": c["id"], "choice": wrong, "day": "2026-11-29"})[2])
        assert r == {"chapter": c["id"], "correct": False, "answer": c["quiz"]["answer"], "explain": c["quiz"]["explain"]}
        r = json.loads(call(base, "/api/chapters/quiz", "POST", {"lesson": "ocho_sequenceguider", "media": "main",
                                                                 "chapter": c["id"], "choice": c["quiz"]["answer"], "day": "2026-11-29"})[2])
        assert r["correct"]
        results = json.loads(call(base, "/api/lessons/ocho_sequenceguider/media/main/chapters")[2])["results"]
        assert results[c["id"]] == {"correct": True, "day": "2026-11-29", "tries": 2}
        assert call(base, "/api/chapters/quiz", "POST", {"lesson": "ocho_sequenceguider", "media": "main", "chapter": "nope", "choice": 0})[0] == 400
        assert call(base, "/api/lessons/ocho_sequenceguider/media/zzz/chapters")[0] in (400, 404)
    finally:
        srv.shutdown()
        srv.server_close()


def test_saved_chapters_win_over_auto(home):
    folder = home / "ocho_sequenceguider"
    C.save(folder, C.clean(AI, 1200, list(LIB.figures), []), "ai", "m")
    data = App(home).chapters("ocho_sequenceguider", "main")
    assert data["source"] == "ai" and data["chapters"][0]["title"] == "피벗 준비"


def test_cli(home, monkeypatch):
    folder = home / "ocho_sequenceguider"
    out = CliRunner().invoke(cli, ["chapters", str(folder), "--auto"])
    assert out.exit_code == 0, out.output
    assert json.loads((folder / "chapters.json").read_text(encoding="utf-8"))["source"] == "auto"
    import sequenceguider.notes as N
    monkeypatch.setattr(N, "make_client", lambda: FakeClaude(AI))
    out = CliRunner().invoke(cli, ["chapters", str(folder)])
    assert out.exit_code == 0, out.output
    assert "피벗 준비" in out.output
    assert json.loads((folder / "chapters.json").read_text(encoding="utf-8"))["source"] == "ai"
    monkeypatch.setattr(N, "make_client", lambda: (_ for _ in ()).throw(RuntimeError("no key")))
    assert CliRunner().invoke(cli, ["chapters", str(folder)]).exit_code == 1
    assert CliRunner().invoke(cli, ["chapters", str(home)]).exit_code == 1  # not a lesson with notes
