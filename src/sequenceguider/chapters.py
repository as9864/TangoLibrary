"""Chapter clips: a long lesson cut into short move units, each with one key line and a quiz.

A 1–2 hour lesson is hard to come back to. Chapters cut it into clips of a couple
of minutes, one move or idea each (Coursera style): watch the clip, read its one
line, answer a small quiz, move on.

Two ways to make them, both from what `notes` already wrote (transcript.json with
the time of every line, notes.json with the lesson flow and key points):

    auto   no API call. The lesson flow sections are the units: long ones are cut at
           the longest pause in speech near an even split, short ones join their
           neighbour. Each clip's line is its best key point (a correction first),
           and the quiz asks which line belongs to this clip, the wrong choices being
           the lines of other clips of the same lesson.
    ai     Claude reads the transcript with the auto units as a starting point and
           returns move units with a title, one line and a quiz written from what the
           teacher actually said (`tangolibrary chapters`, or at the end of `notes`).

chapters.json (next to notes.json) holds the ai ones; without it the web page
builds the auto ones on the fly, so every lesson with notes has chapters.
"""

import hashlib
import json
import math
import re
from datetime import datetime
from pathlib import Path

MIN_LEN = 45.0  # seconds: shorter units join a neighbour
MAX_LEN = 240.0  # longer units are cut
TARGET_LEN = 150.0  # ...into pieces about this long
SNAP = 30.0  # a cut moves at most this far to land in a pause
FILE = "chapters.json"
POINT_ORDER = ("correction", "technique", "principle", "connection", "musicality", "exercise", "other")


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _seg(s) -> dict:
    return s if isinstance(s, dict) else {"start": s.start, "end": s.end, "text": s.text, "ko": s.ko}


def _first_sentence(text: str, limit: int = 90) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    m = re.match(r"(.+?[.!?。]|.+?(?:요|다)\.?)(\s|$)", text)
    out = m.group(1) if m else text
    return out if len(out) <= limit else out[: limit - 1].rstrip() + "…"


def _cut_at(segments: list[dict], ideal: float, lo: float, hi: float) -> float:
    """A time near `ideal` (within lo..hi) where nobody is talking: the start of the line after the longest pause."""
    best, best_gap = ideal, -1.0
    for a, b in zip(segments, segments[1:]):
        t = b["start"]
        if not (lo < t < hi) or abs(t - ideal) > SNAP:
            continue
        gap = b["start"] - a["end"]
        if gap > best_gap + 0.05 or (abs(gap - best_gap) <= 0.05 and abs(t - ideal) < abs(best - ideal)):
            best, best_gap = t, gap
    return round(best, 1)


def units(notes: dict, segments: list, duration: float) -> list[dict]:
    """Move units [{start, end, title, summary, figures}] from the lesson flow, cut to clip size."""
    segs = sorted((_seg(s) for s in segments), key=lambda s: s["start"])
    duration = duration or notes.get("duration_s") or (segs[-1]["end"] if segs else 0)
    starts = sorted(float(p.get("t") or 0) for p in notes.get("key_points") or [])
    base = []
    for s in sorted(notes.get("sections") or [], key=lambda s: s.get("start", 0)):
        start, end = max(0.0, float(s.get("start", 0))), min(float(s.get("end", 0)), duration or 1e9)
        if base and start < base[-1]["end"]:
            start = base[-1]["end"]
        if end - start >= 1:
            base.append({"start": start, "end": end, "title": s.get("title", ""), "summary": s.get("summary", ""),
                         "figures": list(s.get("figures") or [])})
    if not base and segs:
        base = [{"start": max(0.0, segs[0]["start"]), "end": duration or segs[-1]["end"], "title": "", "summary": "", "figures": []}]

    out = []
    for u in base:
        # a key point starts a new clip: one idea per clip
        cuts = [u["start"]]
        for t in starts:
            line = max((x["start"] for x in segs if x["start"] <= t + 0.5), default=t)
            if cuts[-1] + MIN_LEN <= line <= u["end"] - MIN_LEN:
                cuts.append(round(line, 1))
        cuts.append(u["end"])
        # then pieces that are still long are cut at pauses
        pieces = []
        for a, b in zip(cuts, cuts[1:]):
            n = math.ceil((b - a) / TARGET_LEN) if b - a > MAX_LEN else 1
            inner = [a]
            for i in range(1, n):
                inner.append(_cut_at(segs, a + (b - a) * i / n, inner[-1] + MIN_LEN, b - MIN_LEN))
            pieces += list(zip(inner, inner[1:] + [b]))
        for a, b in pieces:
            out.append({**u, "start": round(a, 1), "end": round(b, 1), "figures": list(u["figures"]), "part_of": len(base) and id(u)})

    merged: list[dict] = []
    for u in out:
        if merged and (u["end"] - u["start"] < MIN_LEN or merged[-1]["end"] - merged[-1]["start"] < MIN_LEN) \
                and u["end"] - merged[-1]["start"] <= MAX_LEN + MIN_LEN:
            prev = merged[-1]
            prev["end"] = u["end"]
            prev["figures"] += [k for k in u["figures"] if k not in prev["figures"]]
            prev["summary"] = prev["summary"] or u["summary"]
            prev["title"] = prev["title"] or u["title"]
            prev["part_of"] = prev["part_of"] if prev["title"] else u["part_of"]
        else:
            merged.append(dict(u))
    # number the clips of one section: 오초 아뜨라스 (1/3), (2/3), (3/3)
    for u in merged:
        same = [x for x in merged if x["part_of"] == u["part_of"]]
        if len(same) > 1 and u["title"]:
            u["title"] = f"{u['title']} ({same.index(u) + 1}/{len(same)})"
    for u in merged:
        u.pop("part_of")
    return merged


def _chapter_id(start: float) -> str:
    return "c" + hashlib.sha1(f"{round(start)}".encode()).hexdigest()[:8]


def _best_point(points: list[dict]) -> dict | None:
    if not points:
        return None
    return min(points, key=lambda p: (POINT_ORDER.index(p.get("kind")) if p.get("kind") in POINT_ORDER else 99, p["t"]))


def _line_in(segs: list[dict], start: float, end: float) -> str:
    for s in segs:
        if start <= s["start"] < end and len((s.get("ko") or s["text"]).strip()) > 12:
            return _first_sentence(s.get("ko") or s["text"])
    return ""


def auto_quiz(chapters: list[dict], i: int) -> dict | None:
    """'Which of these did the teacher say in this clip?': the clip's key point among key points of
    other clips. Only for a clip whose line is a key point: a summary or a transcript line makes a poor quiz."""
    c = chapters[i]
    right = c["point"]
    if not right or not c.get("from_point", True):
        return None
    mine = {p["point"] for p in c.get("key_points") or []} | {right}
    others = []
    for j in sorted(range(len(chapters)), key=lambda j: (abs(j - i) <= 1, abs(j - i))):  # far clips first: less alike
        for p in [chapters[j]["point"]] + [k["point"] for k in chapters[j].get("key_points") or []]:
            if j != i and p and chapters[j].get("from_point", True) and p not in mine and p not in others:
                others.append(p)
    if len(others) < 2:
        return None
    wrong = others[:3]
    seed = int(chapters[i]["id"][1:], 16)
    pos = seed % (len(wrong) + 1)
    choices = wrong[:pos] + [right] + wrong[pos:]
    return {"question": "이 클립에서 강사가 말한 것은 어느 것일까요?", "choices": choices, "answer": pos,
            "explain": chapters[i].get("detail") or "", "kind": "auto"}


def build(notes: dict, segments: list, duration: float = 0) -> list[dict]:
    """The auto chapters of one lesson."""
    segs = sorted((_seg(s) for s in segments), key=lambda s: s["start"])
    kp = sorted(notes.get("key_points") or [], key=lambda p: float(p.get("t") or 0))
    names = notes.get("figure_names") or {}
    chapters = []
    for u in units(notes, segs, duration):
        inside = [p for p in kp if u["start"] <= float(p.get("t") or 0) < u["end"]]
        best = _best_point(inside)
        point = (best or {}).get("point") or _first_sentence(u["summary"]) or _line_in(segs, u["start"], u["end"])
        chapters.append({"from_point": best is not None,
            "id": _chapter_id(u["start"]), "start": u["start"], "end": u["end"],
            "title": u["title"] or (point[:30] if point else ""), "point": point,
            "detail": (best or {}).get("detail", ""), "kind": (best or {}).get("kind", ""), "role": (best or {}).get("role", "all"),
            "figures": u["figures"], "figure_names": {k: names.get(k, k) for k in u["figures"]},
            "key_points": [{"t": p["t"], "point": p["point"]} for p in inside],
        })
    for i, c in enumerate(chapters):
        c["quiz"] = auto_quiz(chapters, i)
    return chapters


# ---------------------------------------------------------------- Claude

def _schema(figure_keys: list[str]) -> dict:
    s, t = {"type": "string"}, {"type": "number"}
    return {
        "type": "object",
        "properties": {"chapters": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "start": t, "end": t, "title": s, "point": s, "detail": s,
                "figures": {"type": "array", "items": {"type": "string", "enum": figure_keys}},
                "quiz": {"type": "object", "properties": {
                    "question": s, "choices": {"type": "array", "items": s}, "answer": {"type": "integer"}, "explain": s},
                    "required": ["question", "choices", "answer", "explain"], "additionalProperties": False},
            },
            "required": ["start", "end", "title", "point", "detail", "figures", "quiz"], "additionalProperties": False}}},
        "required": ["chapters"], "additionalProperties": False,
    }


def _system(figures: str, role: str) -> str:
    who = {"leader": "리더", "follower": "팔로워"}.get(role)
    focus = f"\n- 이 학생은 {who}입니다. 퀴즈와 요점은 {who} 입장에서." if who else ""
    return f"""당신은 탱고 강사의 조교입니다. 긴 탱고 레슨 영상을, 학생이 하나씩 보며 익힐 수 있는 짧은 챕터 클립으로 나눕니다.

자막은 "[시:분:초 | 초] 내용" 형식이고 기계로 받아 적어 오류가 있습니다. 참고용으로 자동으로 나눈 구간도 함께 드립니다.

만들 것 (chapters, 시간 순서):
- 챕터 하나 = 동작 하나 또는 생각 하나. 보통 1~4분. 시연·설명·연습이 한 동작에 대한 것이면 한 챕터로.
  워밍업 잡담, 음악만 나오는 구간, 쉬는 시간은 빼도 됩니다.
- start/end: 초. 서로 겹치지 않게. 말이 시작하는 곳에서 시작하세요.
- title: 짧은 이름 (예: "오초 아뜨라스 피벗", "아브라소 높이 교정")
- point: 이 클립에서 꼭 가져갈 한 줄 (한 문장)
- detail: 그 이유나 방법을 1~2문장
- figures: 다룬 피구라 키 (목록에 없으면 비움)
- quiz: 클립을 보고 나서 푸는 객관식 하나. 강사가 실제로 말한 내용으로만 만들고, 외워서가 아니라 이해해야 풀 수 있게.
  choices는 3~4개, 그럴듯한 오답을 넣고, answer는 정답의 위치(0부터), explain은 왜 정답인지 한두 문장.

규칙:
- 자막에 실제로 있는 내용만. 모든 글은 한국어. 탱고 용어는 한국 탱고 커뮤니티 표기로.
- 피구라 키 목록: {figures}{focus}"""


def clean(raw: dict, duration: float, figure_keys: list[str], fallback: list[dict]) -> list[dict]:
    """Clamp and order Claude's chapters; a quiz that doesn't hold together falls back to the auto quiz."""
    known = set(figure_keys)
    out = []
    for c in sorted(raw.get("chapters") or [], key=lambda c: float(c.get("start") or 0)):
        try:
            start, end = float(c.get("start")), float(c.get("end"))
        except (TypeError, ValueError):
            continue
        start, end = max(0.0, start), min(end, duration) if duration else end
        if out and start < out[-1]["end"]:
            start = out[-1]["end"]
        point = str(c.get("point") or "").strip()
        if end - start < 15 or not point:
            continue
        q = c.get("quiz") or {}
        choices = [str(x).strip() for x in q.get("choices") or [] if str(x).strip()]
        quiz = None
        if 2 <= len(choices) <= 5 and isinstance(q.get("answer"), int) and 0 <= q["answer"] < len(choices) \
                and str(q.get("question") or "").strip() and len(set(choices)) == len(choices):
            quiz = {"question": str(q["question"]).strip(), "choices": choices, "answer": q["answer"],
                    "explain": str(q.get("explain") or "").strip(), "kind": "ai"}
        figures = [k for k in c.get("figures") or [] if k in known]
        out.append({"id": _chapter_id(start), "start": round(start, 1), "end": round(end, 1),
                    "title": str(c.get("title") or "").strip() or point[:30], "point": point,
                    "detail": str(c.get("detail") or "").strip(), "kind": "", "role": "all",
                    "figures": figures, "quiz": quiz})
    if not out:
        return fallback
    for i, c in enumerate(out):
        if c["quiz"] is None:
            c["quiz"] = auto_quiz(out, i)
    return out


def make(segments: list, notes: dict, duration: float, library, client, *, role: str = "all", model: str | None = None) -> list[dict]:
    """Chapters written by Claude from the transcript."""
    from sequenceguider import notes as N

    base = build(notes, segments, duration)
    keys = list(library.figures)
    hint = "\n".join(f"- {N.fmt_ts(u['start'])}~{N.fmt_ts(u['end'])} ({u['start']:.0f}~{u['end']:.0f}초) {u['title']}" for u in base)
    figures = ", ".join(f"{k}({f.name_ko})" for k, f in library.figures.items())
    raw = N.ask_json(client, system=_system(figures, role), schema=_schema(keys), effort="high", model=model or N.MODEL,
                     max_tokens=32000,
                     prompt=f"레슨 길이 {N.fmt_ts(duration)}.\n\n자동으로 나눈 구간:\n{hint or '(없음)'}\n\n"
                            f"자막:\n\n{N._transcript_text([N.Segment(**{k: s[k] for k in ('start', 'end', 'text')}) for s in map(_seg, segments)])}")
    chapters = clean(raw, duration, keys, base)
    if chapters is base:
        raise N.NotesError("Claude가 챕터를 돌려주지 않았습니다.")
    names = {k: f.name_ko for k, f in library.figures.items()}
    kp = notes.get("key_points") or []
    for c in chapters:
        c["figure_names"] = {k: names.get(k, k) for k in c["figures"]}
        c["key_points"] = [{"t": p["t"], "point": p["point"]} for p in kp if c["start"] <= float(p.get("t") or 0) < c["end"]]
    return chapters


# ---------------------------------------------------------------- files

def save(folder: Path, chapters: list[dict], source: str, model: str | None = None) -> Path:
    path = folder / FILE
    data = {"version": 1, "source": source, "model": model, "generated_at": datetime.now().isoformat(timespec="seconds"),
            "chapters": chapters}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load(folder: Path) -> dict | None:
    """chapters.json if Claude made them, else auto chapters from notes.json + transcript.json. None without notes."""
    saved = _read(folder / FILE)
    if saved and saved.get("chapters"):
        return saved
    notes = _read(folder / "notes.json")
    if not notes:
        return None
    tr = _read(folder / "transcript.json") or {}
    chapters = build(notes, tr.get("segments") or [], float(notes.get("duration_s") or tr.get("duration_s") or 0))
    return {"version": 1, "source": "auto", "model": None, "generated_at": None, "chapters": chapters}
