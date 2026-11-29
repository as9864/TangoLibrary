"""Today's goal, the streak, and streak freezes (Duolingo style).

The goal is a few minutes of learning a day (5 to start). What counts:

    activity   seconds the web page saw the learner study: a review card, a clip,
               lesson notes with the video playing (records.py `activity`)
    sessions   practice logged on the 기록 tab (minutes)
    practicas  minutes at a practica (쁘락)

The streak is the number of days in a row the goal was met. A missed day breaks
it, unless a freeze is left: the freeze is used up for that day and the streak
carries on (a frozen day doesn't add to it). One freeze to start, one more for
every 7 goal days in a row, at most FREEZE_MAX in hand.

Nothing about the streak is stored: it is worked out again from the minutes of
each day every time, so practice logged late for an earlier day still counts and
gives back a freeze that day had used. Only the goal (with the day it was set, so
changing it doesn't rewrite the past) and the reminder time are stored.
"""

from datetime import date, timedelta

GOAL_DEFAULT = 5  # minutes
GOAL_CHOICES = (3, 5, 10, 15, 20, 30)
FREEZE_START, FREEZE_MAX, FREEZE_EVERY = 1, 2, 7
REMINDER_DEFAULT = "21:00"


def _days(first: str, last: str):
    d, end = date.fromisoformat(first), date.fromisoformat(last)
    while d <= end:
        yield d.isoformat()
        d += timedelta(days=1)


def goal_on(goals: list[tuple[str, int]], day: str) -> int:
    """The goal in force on `day`: the last one set on or before it. `goals` are (day, minutes), any order."""
    past = [g for g in sorted(goals) if g[0] <= day]
    return past[-1][1] if past else (sorted(goals)[0][1] if goals else GOAL_DEFAULT)


def walk(minutes: dict[str, float], goals: list[tuple[str, int]], today: str) -> dict:
    """Go through every day from the first one with any learning up to yesterday, then look at today.

    minutes: day -> minutes learned. Returns the streak (today counted once its goal is met),
    the freezes left, how each day went (met / frozen / missed) and the best streak."""
    learned = sorted(d for d, m in minutes.items() if m > 0 and d <= today)
    out = {"streak": 0, "best": 0, "freezes": FREEZE_START, "days": {}, "earned": [], "used": []}
    if not learned:
        return out
    run, freezes, best, days = 0, FREEZE_START, 0, {}
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    for d in _days(learned[0], yesterday) if learned[0] <= yesterday else ():
        if minutes.get(d, 0) >= goal_on(goals, d):
            run += 1
            days[d] = "met"
            if run % FREEZE_EVERY == 0 and freezes < FREEZE_MAX:
                freezes += 1
                out["earned"].append(d)
        elif run and freezes:
            freezes -= 1
            days[d] = "frozen"
            out["used"].append(d)
        else:
            run = 0
            days[d] = "missed"
        best = max(best, run)
    met_today = minutes.get(today, 0) >= goal_on(goals, today)
    if met_today:
        run += 1
        days[today] = "met"
        if run % FREEZE_EVERY == 0 and freezes < FREEZE_MAX:
            freezes += 1
            out["earned"].append(today)
    out.update(streak=run, best=max(best, run), freezes=freezes, days=days)
    return out


def status(minutes: dict[str, float], goals: list[tuple[str, int]], today: str, *, reminder: str = REMINDER_DEFAULT) -> dict:
    """What the page shows: today's progress, the streak, freezes, and the last 7 days."""
    w = walk(minutes, goals, today)
    goal = goal_on(goals, today)
    done = round(minutes.get(today, 0), 1)
    met = done >= goal
    week = []
    for d in _days((date.fromisoformat(today) - timedelta(days=6)).isoformat(), today):
        week.append({"day": d, "minutes": round(minutes.get(d, 0), 1), "goal": goal_on(goals, d),
                     "state": w["days"].get(d, "today" if d == today else "none")})
    # the streak before today is what a missed today would break
    before = w["streak"] - (1 if met else 0)
    return {"day": today, "goal": goal, "minutes": done, "left": max(0.0, round(goal - done, 1)), "met": met,
            "streak": w["streak"], "best": w["best"], "freezes": w["freezes"], "freeze_max": FREEZE_MAX,
            "freeze_every": FREEZE_EVERY, "frozen_recently": [d for d in w["used"] if d >= week[0]["day"]],
            "at_risk": not met and before > 0, "protected": not met and before > 0 and w["freezes"] > 0,
            "reminder": reminder, "week": week, "choices": list(GOAL_CHOICES)}


def check_goal(minutes) -> int:
    m = int(minutes)
    if not 1 <= m <= 120:
        raise ValueError("하루 목표는 1분에서 120분 사이여야 합니다")
    return m


def check_reminder(value: str) -> str:
    """'HH:MM', or '' for no reminder."""
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        h, m = (int(x) for x in value.split(":"))
    except ValueError:
        raise ValueError("알림 시간은 21:00처럼 적어 주세요") from None
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError("알림 시간은 00:00에서 23:59 사이여야 합니다")
    return f"{h:02d}:{m:02d}"
