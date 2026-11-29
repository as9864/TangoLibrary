import json
import threading

import pytest

from sequenceguider import daily
from sequenceguider.records import Records
from sequenceguider.web import App, make_server
from tests.test_web import call


def mins(**days):  # d27=5 -> {"2026-11-27": 5}
    return {f"2026-11-{k[1:]}": v for k, v in days.items()}


class TestStreak:
    def test_nothing_yet(self):
        s = daily.status({}, [], "2026-11-29")
        assert s["streak"] == 0 and s["freezes"] == 1 and s["goal"] == 5 and not s["met"] and not s["at_risk"]

    def test_days_in_a_row(self):
        s = daily.status(mins(d26=5, d27=6, d28=12), [], "2026-11-28")
        assert s["streak"] == 3 and s["met"] and s["left"] == 0

    def test_today_not_done_yet_doesnt_break_it(self):
        s = daily.status(mins(d26=5, d27=6, d28=2), [], "2026-11-28")
        assert s["streak"] == 2 and not s["met"] and s["left"] == 3 and s["at_risk"] and s["protected"]

    def test_a_freeze_saves_one_missed_day(self):
        s = daily.status(mins(d25=5, d26=5, d27=1, d28=5), [], "2026-11-28")
        assert s["streak"] == 3 and s["freezes"] == 0 and s["frozen_recently"] == ["2026-11-27"]
        assert [w["state"] for w in s["week"]][-4:] == ["met", "met", "frozen", "met"]

    def test_two_missed_days_with_one_freeze_break_it(self):
        s = daily.status(mins(d24=5, d25=5, d26=0, d27=0, d28=5), [], "2026-11-28")
        assert s["streak"] == 1 and s["best"] == 2

    def test_freezes_are_earned_every_7_days(self):
        m = {f"2026-11-{d:02d}": 5 for d in range(1, 15)}
        s = daily.status(m, [], "2026-11-14")
        assert s["streak"] == 14 and s["freezes"] == daily.FREEZE_MAX  # 1 + 1 (day 7) + 1 (day 14), capped at 2

    def test_goal_changes_dont_rewrite_the_past(self):
        goals = [("2026-11-01", 5), ("2026-11-28", 15)]
        s = daily.status(mins(d26=5, d27=5, d28=10), goals, "2026-11-28")
        assert s["goal"] == 15 and s["streak"] == 2 and not s["met"]
        assert daily.goal_on(goals, "2026-11-27") == 5

    def test_validation(self):
        assert daily.check_reminder("9:5") == "09:05" and daily.check_reminder("") == ""
        for bad in ("25:00", "abc"):
            with pytest.raises(ValueError):
                daily.check_reminder(bad)
        with pytest.raises(ValueError):
            daily.check_goal(0)


def test_everything_counts_toward_the_goal(tmp_path):
    r = Records(tmp_path / "r.db")
    r.add_activity("2026-11-28", 90)
    r.add_activity("2026-11-28", 30)
    r.add_session(day="2026-11-28", minutes=3, figures=[])
    r.add_practica(day="2026-11-27", minutes=120, note="밀롱가")
    assert r.minutes_by_day() == {"2026-11-28": 5.0, "2026-11-27": 120}
    with pytest.raises(ValueError):
        r.add_activity("2026-11-28", 3600)  # a tab left open can't fill a day in one go


def test_api(tmp_path):
    srv = make_server(tmp_path, port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        s = json.loads(call(base, "/api/daily?day=2026-11-28")[2])
        assert s["goal"] == 5 and s["minutes"] == 0 and s["reminder"] == "21:00"
        for _ in range(4):
            s = json.loads(call(base, "/api/activity", "POST", {"day": "2026-11-28", "seconds": 75})[2])
        assert s["met"] and s["streak"] == 1
        s = json.loads(call(base, "/api/daily", "PUT", {"day": "2026-11-28", "goal": 10, "reminder": "20:30"})[2])
        assert s["goal"] == 10 and not s["met"] and s["reminder"] == "20:30"
        assert call(base, "/api/daily", "PUT", {"goal": 500})[0] == 400
        assert call(base, "/api/activity", "POST", {"day": "2026-11-28", "seconds": 0})[0] == 400
        app = App(tmp_path)
        assert app.records.export()["activity"] == {"2026-11-28": 300}
    finally:
        srv.shutdown()
        srv.server_close()


def test_today_command(tmp_path):
    from typer.testing import CliRunner

    from sequenceguider.cli import app as cli

    r = Records(tmp_path / "records.db")
    from datetime import date, timedelta
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    r.add_session(day=yesterday, minutes=10, figures=[])
    out = CliRunner().invoke(cli, ["today", "--home", str(tmp_path)])
    assert out.exit_code == 0, out.output
    assert "연속 1일" in out.output and "프리즈 1개가 대신" in out.output
