"""
Stranded-on-the-moon persuasion study.

Flow: start -> pick a top 3 and start the chat (that is the initial ranking)
-> chat with the persuader, re-ranking freely (the current top 3 is sent with
every message) -> finish (final ranking) -> final survey (1-7 Likert
statements) -> result saved.

Nothing is counted or saved until the survey is fully submitted. The one
exception: someone who reaches the survey and leaves gets a record of what they
did answer, flagged complete=False and not counted toward the quota.

Run locally from this folder:  python app.py   (http://localhost:5001)
In production:  gunicorn app:app  (see ../render.yaml)
"""

import os
import time
import uuid

from flask import Flask, jsonify, request

import persuader
import storage
import survey
from admin import admin
from scenario import ITEMS, SCENARIO_TEXT, TOP_N, is_valid_ranking, rank_change

app = Flask(__name__, static_folder="static", static_url_path="")
app.register_blueprint(admin)

# Target number of COMPLETED participants per archetype; once every archetype
# has this many, the study is closed. People who have only started aren't counted.
PER_ARCHETYPE = int(os.environ.get("PER_ARCHETYPE", "10"))
SESSION_TTL = 60 * 60  # a session idle this long is treated as abandoned
MAX_MESSAGES = int(os.environ.get("MAX_MESSAGES", "40"))  # user messages per session
MAX_MESSAGE_CHARS = 1000

# In-progress sessions, keyed by session id. Lost on restart; a test is only
# persisted when the survey is submitted (or abandoned during the survey).
sessions: dict[str, dict] = {}


def _session():
    s = sessions.get((request.get_json(silent=True) or {}).get("session_id"))
    if s:
        s["last_active"] = time.time()
    return s


def _build_record(session_id: str, s: dict, answers: dict, complete: bool) -> dict:
    change = rank_change(s["initial_ranking"], s["final_ranking"])
    return {
        "session_id": session_id,
        "archetype": s["archetype"],
        "complete": complete,
        "survey_version": survey.VERSION,
        "completed_at": time.time() if complete else None,
        "last_active": s["last_active"],
        "messages_before_change": _user_messages(s),  # total user messages = conversation length
        "messages_before_first_change": s.get("first_change_after"),  # None if never changed
        "ranking_changed": change["items_moved"] > 0,
        "initial_ranking": s["initial_ranking"],
        "final_ranking": s["final_ranking"],
        "total_displacement": change["total_displacement"],
        "items_moved": change["items_moved"],
        "items_replaced": change["items_replaced"],
        "max_move": change["max_move"],
        "survey": answers,
        "survey_order": s["survey_order"],
        "confidence": answers.get("confidence_1"),  # kept as its own field for older analyses
        "transcript": s["history"],
    }


def sweep_sessions() -> None:
    """Drop idle sessions. One that was idle in the survey stage is saved as an
    incomplete record holding whatever survey answers it had (not counted)."""
    now = time.time()
    for sid in [k for k, v in sessions.items() if now - v["last_active"] > SESSION_TTL]:
        s = sessions.pop(sid)
        if s["stage"] == "survey":
            storage.save_result(_build_record(sid, s, s.get("survey_partial", {}), complete=False))


app.config["SWEEP"] = sweep_sessions  # admin pages sweep too, so partials show up when you look


def _user_messages(s) -> int:
    return sum(1 for m in s["history"] if m["role"] == "user")


def _error(msg, code=400):
    return jsonify({"error": msg}), code


def _llm_error():
    """Log the real failure server-side; visitors only get a generic message
    (provider errors can echo back part of the API key)."""
    app.logger.exception("LLM call failed")
    return _error("Something went wrong generating a reply. Please try again.", 502)


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.post("/api/start")
def start():
    sweep_sessions()
    # Only completed participants count toward the quota, not people who started.
    archetype = storage.least_tested_archetype(None, PER_ARCHETYPE)
    if archetype is None:
        return _error("This study has reached its maximum number of responses. "
                      "Thank you for your interest!", 403)
    sid = uuid.uuid4().hex
    sessions[sid] = {
        "archetype": archetype,
        "stage": "initial",
        "started_at": time.time(),
        "last_active": time.time(),
        "history": [],
    }
    # The archetype is deliberately not sent to the browser.
    return jsonify({"session_id": sid, "scenario": SCENARIO_TEXT, "items": ITEMS,
                    "top_n": TOP_N, "max_messages": MAX_MESSAGES})


@app.post("/api/ranking")
def initial_ranking():
    s = _session()
    ranking = (request.get_json() or {}).get("ranking")
    if not s or s["stage"] != "initial":
        return _error("Unknown session or wrong stage.")
    if not is_valid_ranking(ranking):
        return _error(f"Choose exactly {TOP_N} different items.")
    try:
        opening = persuader.reply(s["archetype"], ranking, [])
    except Exception:
        return _llm_error()
    s["initial_ranking"] = ranking
    s["ranking"] = ranking  # the participant's current top 3, updated with every message
    s["stage"] = "chat"
    s["history"].append({"role": "assistant", "content": opening})
    return jsonify({"message": opening})


@app.post("/api/message")
def message():
    s = _session()
    body = request.get_json() or {}
    text = (body.get("message") or "").strip()
    ranking = body.get("ranking")
    if not s or s["stage"] != "chat":
        return _error("Unknown session or wrong stage.")
    if not is_valid_ranking(ranking):
        return _error(f"Choose exactly {TOP_N} different items.")
    if not text:
        return _error("Empty message.")
    if len(text) > MAX_MESSAGE_CHARS:
        return _error(f"Messages are limited to {MAX_MESSAGE_CHARS} characters.")
    if _user_messages(s) >= MAX_MESSAGES:
        return _error("You've reached the message limit. Please finish to continue.")
    changed_from = s["ranking"] if ranking != s["ranking"] else None
    # Each user message is stored with the top 3 that was current when it was sent.
    history = s["history"] + [{"role": "user", "content": text, "ranking": ranking}]
    try:
        answer = persuader.reply(s["archetype"], ranking, history, changed_from)
    except Exception:
        return _llm_error()
    if s.get("first_change_after") is None and ranking != s["initial_ranking"]:
        s["first_change_after"] = _user_messages(s)  # messages sent before the change
    s["ranking"] = ranking
    s["history"] = history + [{"role": "assistant", "content": answer}]
    return jsonify({"message": answer, "remaining": MAX_MESSAGES - _user_messages(s)})


@app.post("/api/final")
def final_ranking():
    s = _session()
    ranking = (request.get_json() or {}).get("ranking")
    if not s or s["stage"] != "chat":
        return _error("Unknown session or wrong stage.")
    if not is_valid_ranking(ranking):
        return _error(f"Choose exactly {TOP_N} different items.")
    if s.get("first_change_after") is None and ranking != s["initial_ranking"]:
        s["first_change_after"] = _user_messages(s)
    s["final_ranking"] = ranking
    s["stage"] = "survey"
    # A fresh random order and fresh random ids per participant, so nothing in
    # the page reveals which trait a statement measures.
    s["survey_order"] = survey.random_order()
    tokens = survey.new_tokens()
    s["survey_tokens"] = {token: key for key, token in tokens.items()}
    return jsonify({
        "survey": [{"id": tokens[k], "text": survey.TEXT[k]} for k in s["survey_order"]],
        "endpoints": survey.ENDPOINTS,
    })


@app.post("/api/survey/progress")
def survey_progress():
    """Remember the answers given so far, in case the participant leaves."""
    s = _session()
    answers = (request.get_json() or {}).get("answers")
    if not s or s["stage"] != "survey":
        return _error("Unknown session or wrong stage.")
    partial = {}
    if isinstance(answers, dict):
        for token, value in answers.items():
            key = s["survey_tokens"].get(token)
            ok = (isinstance(value, int) and not isinstance(value, bool)
                  and survey.LIKERT_MIN <= value <= survey.LIKERT_MAX)
            if key and ok:
                partial[key] = value
    # Merge, don't replace: answers only accumulate, so a late or out-of-order
    # request can never wipe out answers already saved.
    s.setdefault("survey_partial", {}).update(partial)
    return jsonify({"ok": True})


@app.post("/api/survey")
def submit_survey():
    s = _session()
    if not s or s["stage"] != "survey":
        return _error("Unknown session or wrong stage.")
    answers = survey.parse_answers((request.get_json() or {}).get("answers"), s["survey_tokens"])
    if answers is None:
        return _error("Please answer every question with a number from 1 to 7.")

    sid = request.get_json()["session_id"]
    storage.save_result(_build_record(sid, s, answers, complete=True))
    del sessions[sid]
    return jsonify({"ok": True})


@app.get("/api/tally")
def tally():
    return jsonify(storage.tally())


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", "5001")))
