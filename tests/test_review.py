import json
import threading

import pytest

from sequenceguider import review
from sequenceguider.records import Records
from sequenceguider.web import App, make_server
from tests.test_web import call

NOTES = {
    "title": "히로 개인레슨", "summary": "히로와 오초", "duration_s": 600, "video": None,
    "figure_names": {"giro": "히로", "ocho_atras": "오초 아뜨라스"},
    "sections": [{"start": 0, "end": 200, "title": "오초 설명", "figures": ["ocho_atras"]},
                 {"start": 200, "end": 600, "title": "히로", "figures": ["giro"]}],
    "key_points": [
        {"t": 30, "point": "골반을 먼저 돌린다", "detail": "상체는 파트너 쪽", "kind": "technique", "role": "follower", "quote": ""},
        {"t": 250, "point": "히로는 원의 중심을 지킨다", "detail": "", "kind": "principle", "role": "all", "quote": "center"},
        {"t": 590, "point": "끝에서 콜렉트", "detail": "", "kind": "correction", "role": "all", "quote": ""},
    ],
    "practice": [],
}


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "giro_sequenceguider"
    folder.mkdir()
    (folder / "notes.json").write_text(json.dumps(NOTES, ensure_ascii=False), encoding="utf-8")
    (folder / "lesson.json").write_text(json.dumps({"title": "히로 개인레슨", "media": [
        {"id": "main", "label": "", "src": "https://youtu.be/abcdefghijk", "dir": "", "analyze": True,
         "added_at": "2026-11-20T10:00:00"}]}, ensure_ascii=False), encoding="utf-8")
    return tmp_path


class TestSchedule:
    def test_first_answer(self):
        assert review.intervals(None) == {"again": 1, "hard": 1, "good": 3, "easy": 5}
        assert review.next_state(None, "good", "2026-11-01") == {"step": 1, "interval": 3, "ease": 2.5, "due": "2026-11-04"}
        assert review.next_state(None, "easy", "2026-11-01")["due"] == "2026-11-06"
        assert review.next_state(None, "again", "2026-11-01") == {"step": 0, "interval": 1, "ease": 2.3, "due": "2026-11-02"}

    def test_ratings_change_the_next_interval(self):
        prev = {"step": 1, "interval": 3, "ease": 2.5}
        nxt = review.intervals(prev)
        assert nxt == {"again": 1, "hard": 4, "good": 8, "easy": 10}
        assert nxt["again"] < nxt["hard"] < nxt["good"] < nxt["easy"]
        easy = review.next_state(prev, "easy", "2026-11-04")
        assert easy["ease"] == 2.65 and easy["step"] == 2 and easy["due"] == "2026-11-14"
        hard = review.next_state(prev, "hard", "2026-11-04")
        assert hard["ease"] == 2.35 and hard["interval"] == 4

    def test_easy_cards_drift_out_hard_ones_stay_close(self):
        def run(rating, n=5):
            prev, day = None, "2026-01-01"
            for _ in range(n):
                prev = review.next_state(prev, rating, day)
                day = prev["due"]
            return prev
        easy, good, hard = run("easy"), run("good"), run("hard")
        assert easy["interval"] > good["interval"] > hard["interval"]
        assert run("hard", 12)["ease"] == review.EASE_MIN  # never below the floor
        assert run("easy", 12)["interval"] == review.MAX_INTERVAL

    def test_order_holds_at_low_ease(self):
        for ivl in (1, 2, 5, 40, 300):
            n = review.intervals({"step": 3, "interval": ivl, "ease": review.EASE_MIN})
            assert n["again"] <= n["hard"] < n["good"] < n["easy"] <= review.MAX_INTERVAL or n["good"] == review.MAX_INTERVAL

    def test_reviews_saved_before_ratings(self):
        # the old ladder saved only a step: it carries on from that interval
        assert review.intervals({"step": 2, "interval": 0, "ease": 2.5})["good"] == 18  # 7 days x 2.5
        with pytest.raises(ValueError):
            review.next_state(None, "remembered", "2026-11-01")

    def test_streak(self):
        days = {"2026-11-25", "2026-11-26", "2026-11-27"}
        assert review.streak(days, "2026-11-27") == 3
        assert review.streak(days, "2026-11-28") == 3  # not yet today
        assert review.streak(days, "2026-11-29") == 0


class TestCards:
    def test_cards_from_notes(self, home):
        app = App(home)
        cards = app.review_cards()
        assert [c["point"] for c in cards] == [p["point"] for p in NOTES["key_points"]]
        first, second, last = cards
        assert first["figures"] == ["ocho_atras"] and first["section"] == "오초 설명"
        assert first["start"] == 27 and first["end"] == 60  # a 30 s clip from 3 s before
        assert second["figure_names"] == {"giro": "히로"}
        assert last["end"] == 600  # never past the end of the lesson
        assert first["learned"] == "2026-11-20"
        assert len({c["id"] for c in cards}) == 3

    def test_new_cards_are_let_in_a_few_a_day(self, home):
        app = App(home)
        plan = review.plan(app.review_cards(), {}, [], [], "2026-11-28", new_per_day=2)
        assert plan["new"] == 2 and plan["waiting_new"] == 1
        # a lesson learned today is first reviewed tomorrow
        assert review.plan(app.review_cards(), {}, [], [], "2026-11-20")["queue"] == []

    def test_answer_moves_the_card(self, home):
        app = App(home)
        day = "2026-11-28"
        card = app.review(day)["queue"][0]
        assert card["next"] == {"again": 1, "hard": 1, "good": 3, "easy": 5}  # what the buttons say
        assert app.answer_review(card["id"], "good", day) == {"id": card["id"], "rating": "good", "step": 1, "interval": 3,
                                                               "ease": 2.5, "due": "2026-12-01"}
        plan = app.review(day)
        assert card["id"] not in [c["id"] for c in plan["queue"]] and plan["done_today"] == 1 and plan["streak"] == 1
        assert app.review("2026-12-01")["queue"][0]["id"] == card["id"]  # due again in 3 days
        assert app.review("2026-12-01")["queue"][0]["next"]["good"] == 8
        app.answer_review(card["id"], "again", "2026-12-01")
        saved = app.records.reviews()[card["id"]]
        assert saved["lapses"] == 1 and saved["ease"] == 2.3 and saved["due"] == "2026-12-02"
        assert [e["rating"] for e in app.records.review_log()] == ["good", "again"]
        with pytest.raises(ValueError):
            app.answer_review(card["id"], "meh", day)
        with pytest.raises(KeyError):
            app.answer_review("kp:nope", "good", day)

    def test_today_stays_the_same_all_day(self, home):
        app = App(home)
        day = "2026-11-28"
        t = app.review(day)["today"]
        assert t["start"] is not None and not t["reviewed_today"]
        app.answer_review(t["id"], "easy", day)
        again = app.review(day)["today"]
        assert again["id"] == t["id"] and again["reviewed_today"]


class TestPractica:
    def test_crud_and_validation(self, tmp_path):
        r = Records(tmp_path / "r.db")
        p = r.add_practica(day="2026-11-27", place="라 비루타", minutes=120, partners="민지, 지수",
                           items=[{"label": "히로", "figure": "giro", "feel": "confusing", "note": "축이 무너짐"},
                                  {"label": "  ", "figure": ""},  # dropped: empty
                                  {"label": "까미나따", "feel": "weird"}],  # unknown feel -> ok
                           note="음악이 빨랐다", next_time="히로 크기 줄이기")
        assert [i["label"] for i in p.items] == ["히로", "까미나따"] and p.items[1]["feel"] == "ok"
        q = r.update_practica(p.id, day="2026-11-27", items=[{"label": "히로", "figure": "giro", "feel": "good"}])
        assert q.place == "" and q.items[0]["feel"] == "good"
        with pytest.raises(ValueError):
            r.add_practica(day="2026-11-27")  # nothing written
        with pytest.raises(ValueError):
            r.add_practica(day="2026-11-27", minutes=0, note="x")
        with pytest.raises(KeyError):
            r.update_practica(999, note="x")
        assert r.delete_practica(p.id) and r.practicas() == []

    def test_confusion_until_it_goes_well(self):
        p1 = {"id": 1, "day": "2026-11-20", "items": [{"label": "히로", "figure": "giro", "feel": "confusing", "note": "축"},
                                                       {"label": "아브라소가 셈", "figure": None, "feel": "confusing", "note": ""}]}
        p2 = {"id": 2, "day": "2026-11-27", "items": [{"label": "히로", "figure": "giro", "feel": "good", "note": ""}]}
        assert [c["label"] for c in review.open_confusions([p1])] == ["히로", "아브라소가 셈"]
        assert [c["label"] for c in review.open_confusions([p2, p1])] == ["아브라소가 셈"]

    def test_confusion_pushes_related_cards_first(self, home):
        app = App(home)
        app.records.add_practica(day="2026-11-27", items=[
            {"label": "히로", "figure": "giro", "feel": "confusing", "note": "축이 무너짐"}])
        plan = app.review("2026-11-28")
        kinds = [(c["kind"], c["figures"]) for c in plan["queue"]]
        assert kinds[0] == ("practica", ["giro"])  # the confusion itself is a card
        assert kinds[1] == ("point", ["giro"])     # then the lesson's 히로 key point
        assert plan["today"]["figures"] == ["giro"] and plan["today"]["kind"] == "point"  # today's clip is about it
        assert plan["confusions"][0]["note"] == "축이 무너짐"


def test_api(home):
    srv = make_server(home, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        status, _, body = call(base, "/api/practicas", "POST", {"day": "2026-11-27", "place": "쁘락", "items": [
            {"label": "히로", "figure": "giro", "feel": "confusing"}], "next_time": "히로 작게"})
        assert status == 201
        pid = json.loads(body)["id"]
        assert call(base, "/api/practicas", "POST", {"day": "x", "note": "a"})[0] == 400
        plan = json.loads(call(base, "/api/review?day=2026-11-28")[2])
        assert plan["queue"][0]["kind"] == "practica"
        status, _, body = call(base, "/api/review", "POST", {"card_id": plan["queue"][0]["id"], "remembered": True, "day": "2026-11-28"})
        assert status == 200 and json.loads(body)["step"] == 1 and json.loads(body)["rating"] == "good"  # old clients
        card = json.loads(call(base, "/api/review?day=2026-11-28")[2])["queue"][0]
        status, _, body = call(base, "/api/review", "POST", {"card_id": card["id"], "rating": "easy", "day": "2026-11-28"})
        assert status == 200 and json.loads(body)["due"] == "2026-12-03"
        assert call(base, "/api/review", "POST", {"card_id": card["id"], "rating": "wow", "day": "2026-11-28"})[0] == 400
        assert call(base, "/api/practicas/" + str(pid), "PUT", {"day": "2026-11-27", "items": [
            {"label": "히로", "figure": "giro", "feel": "good"}]})[0] == 200
        plan = json.loads(call(base, "/api/review?day=2026-11-28")[2])
        assert plan["confusions"] == []
        figs = json.loads(call(base, "/api/figures")[2])
        assert any(f["figure"] == "giro" for f in figs)
        export = json.loads(call(base, "/api/export")[2])
        assert export["practicas"] and export["review_log"]
        assert call(base, "/api/practicas/" + str(pid), "DELETE")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_old_records_db_gets_the_new_columns(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "r.db")
    db.executescript("""CREATE TABLE reviews (card_id TEXT PRIMARY KEY, lesson TEXT, step INTEGER NOT NULL, due TEXT NOT NULL,
                        first_at TEXT NOT NULL, last_at TEXT NOT NULL, lapses INTEGER NOT NULL DEFAULT 0);
                        CREATE TABLE review_log (id INTEGER PRIMARY KEY AUTOINCREMENT, card_id TEXT NOT NULL, day TEXT NOT NULL,
                        remembered INTEGER NOT NULL);
                        INSERT INTO reviews VALUES ('kp:a', 'a', 2, '2026-11-30', '2026-11-01', '2026-11-23', 0);""")
    db.commit()
    db.close()
    r = Records(tmp_path / "r.db")
    assert r.reviews()["kp:a"]["interval"] == 0 and r.reviews()["kp:a"]["ease"] == 2.5
    r.save_review("kp:a", lesson="a", day="2026-11-30", rating="good", **review.next_state(r.reviews()["kp:a"], "good", "2026-11-30"))
    assert r.reviews()["kp:a"]["interval"] == 18
