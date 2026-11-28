"""ThinkWise AI - Flask backend (REST API + static single-page frontend)."""
import os
import secrets
import time
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash


def load_env():
    f = Path(__file__).with_name(".env")
    if f.exists():
        for line in f.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env()

import database as db  # noqa: E402
import engine  # noqa: E402
import llm  # noqa: E402
from knowledge import TOPICS  # noqa: E402

app = Flask(__name__, static_folder="static", static_url_path="")
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
TEACHER_CODE = os.getenv("TEACHER_CODE", "teacher123")
db.init_db()


# ------------------------------------------------------------------ helpers
def login_required(role=None):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            uid = session.get("uid")
            user = db.q("SELECT id,username,name,role FROM users WHERE id=?", (uid,), one=True) if uid else None
            if not user:
                return jsonify(error="Please log in."), 401
            if role and user["role"] != role:
                return jsonify(error="Teachers only."), 403
            request.user = user
            return fn(*a, **kw)
        return wrapper
    return deco


def own_conv(cid):
    c = db.q("SELECT * FROM conversations WHERE id=? AND user_id=?", (cid, request.user["id"]), one=True)
    return c


def conv_payload(c):
    c = dict(c)
    c["mastery"] = db.conv_mastery(c)
    c["topic_name"] = TOPICS[c["topic"]]["name"] if c["topic"] in TOPICS else ("Custom question" if c["topic"] else None)
    return c


def apply_turn(c, result):
    """Persist a tutor reply + state changes, return the fresh conversation row."""
    upd = result.get("upd", {})
    if upd:
        cols = ", ".join(f"{k}=?" for k in upd)
        db.run(f"UPDATE conversations SET {cols}, updated=? WHERE id=?", (*upd.values(), time.time(), c["id"]))
    for m in result.get("misconceptions", []):
        db.run("INSERT INTO misconceptions(user_id,conv_id,topic,key,label,created) VALUES(?,?,?,?,?,?)",
               (c["user_id"], c["id"], upd.get("topic") or c["topic"], m["key"], m["label"], time.time()))
    fresh = db.q("SELECT * FROM conversations WHERE id=?", (c["id"],), one=True)
    db.add_message(c["id"], "tutor", result["reply"],
                   {"kind": result.get("kind"), "source": result.get("source"), "hint_level": fresh["hint_level"],
                    "misconceptions": [m["label"] for m in result.get("misconceptions", [])]})
    return fresh


def seen_misc(cid):
    return {r["key"] for r in db.q("SELECT key FROM misconceptions WHERE conv_id=?", (cid,))}


# --------------------------------------------------------------------- auth
@app.post("/api/register")
def register():
    d = request.get_json(force=True)
    username = (d.get("username") or "").strip().lower()
    name = (d.get("name") or "").strip()
    pw = d.get("password") or ""
    role = "teacher" if d.get("role") == "teacher" else "student"
    if not (3 <= len(username) <= 30) or not username.replace("_", "").replace(".", "").isalnum():
        return jsonify(error="Username must be 3-30 letters/numbers."), 400
    if len(pw) < 6:
        return jsonify(error="Password must be at least 6 characters."), 400
    if not name:
        return jsonify(error="Please enter your name."), 400
    if role == "teacher" and d.get("teacher_code") != TEACHER_CODE:
        return jsonify(error="Invalid teacher access code."), 403
    if db.q("SELECT 1 FROM users WHERE username=?", (username,), one=True):
        return jsonify(error="That username is taken."), 409
    uid = db.run("INSERT INTO users(username,name,pw_hash,role,created) VALUES(?,?,?,?,?)",
                 (username, name, generate_password_hash(pw), role, time.time()))
    session["uid"] = uid
    return jsonify(user=dict(id=uid, username=username, name=name, role=role))


@app.post("/api/login")
def login():
    d = request.get_json(force=True)
    u = db.q("SELECT * FROM users WHERE username=?", ((d.get("username") or "").strip().lower(),), one=True)
    if not u or not check_password_hash(u["pw_hash"], d.get("password") or ""):
        return jsonify(error="Wrong username or password."), 401
    session["uid"] = u["id"]
    return jsonify(user=dict(id=u["id"], username=u["username"], name=u["name"], role=u["role"]))


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    uid = session.get("uid")
    u = db.q("SELECT id,username,name,role FROM users WHERE id=?", (uid,), one=True) if uid else None
    return jsonify(user=u, llm=llm.status())


@app.get("/api/topics")
def topics():
    return jsonify(topics=[dict(id=k, name=v["name"], icon=v["icon"], blurb=v["blurb"], steps=len(v["steps"]))
                           for k, v in TOPICS.items()])


# ------------------------------------------------------------ conversations
@app.get("/api/conversations")
@login_required()
def list_convs():
    rows = db.q("SELECT * FROM conversations WHERE user_id=? ORDER BY updated DESC LIMIT 50", (request.user["id"],))
    return jsonify(conversations=[conv_payload(c) for c in rows])


@app.post("/api/conversations")
@login_required()
def new_conv():
    d = request.get_json(force=True)
    mode = "direct" if d.get("mode") == "direct" else "socratic"
    topic = d.get("topic") if d.get("topic") in TOPICS else None
    title = TOPICS[topic]["name"] if topic else "New conversation"
    now = time.time()
    cid = db.run("""INSERT INTO conversations(user_id,topic,mode,title,step,steps_total,created,updated)
                    VALUES(?,?,?,?,?,?,?,?)""",
                 (request.user["id"], topic, mode, title, 0, len(TOPICS[topic]["steps"]) if topic and mode == "socratic" else 0, now, now))
    c = db.q("SELECT * FROM conversations WHERE id=?", (cid,), one=True)
    if topic:
        if mode == "socratic":
            apply_turn(c, dict(reply=engine.opening(topic), kind="start", source="offline"))
        else:
            apply_turn(c, dict(reply=f"**Direct mode** — ask me anything about **{TOPICS[topic]['name']}** and I’ll explain it outright.",
                               kind="start", source="offline"))
    else:
        apply_turn(c, dict(reply=("Hi! 👋 What would you like to understand today? Pick a topic or type a question.\n\n"
                                  if mode == "socratic" else
                                  "**Direct mode** — I’ll answer your questions straight. What would you like to know?"),
                           kind="start", source="offline"))
    c = db.q("SELECT * FROM conversations WHERE id=?", (cid,), one=True)
    return jsonify(conversation=conv_payload(c), messages=db.get_messages(cid))


@app.get("/api/conversations/<int:cid>")
@login_required()
def get_conv(cid):
    c = own_conv(cid)
    if not c:
        return jsonify(error="Not found"), 404
    return jsonify(conversation=conv_payload(c), messages=db.get_messages(cid))


@app.delete("/api/conversations/<int:cid>")
@login_required()
def del_conv(cid):
    if not own_conv(cid):
        return jsonify(error="Not found"), 404
    db.run("DELETE FROM messages WHERE conv_id=?", (cid,))
    db.run("DELETE FROM misconceptions WHERE conv_id=?", (cid,))
    db.run("DELETE FROM conversations WHERE id=?", (cid,))
    return jsonify(ok=True)


@app.post("/api/conversations/<int:cid>/message")
@login_required()
def message(cid):
    c = own_conv(cid)
    if not c:
        return jsonify(error="Not found"), 404
    d = request.get_json(force=True)
    text = (d.get("text") or "").strip()[:2000]
    action = d.get("action")
    if not text and action != "hint":
        return jsonify(error="Empty message"), 400
    if action == "hint" and c["mode"] == "direct":
        return jsonify(error="Hints are only used in Socratic mode."), 400

    history = db.get_messages(cid)
    if text:
        db.add_message(cid, "student", text, {"kind": "quiz_answer" if c["quiz_state"] == "asked" else "answer"})

    # ---- retention-check answer
    if c["quiz_state"] == "asked":
        score, feedback = engine.grade_quiz(c, history, text)
        upd = {"quiz_state": "done"}
        if score is not None:
            upd["quiz_score"] = score
        fresh = apply_turn(c, dict(reply=feedback, upd=upd, kind="quiz_result", source="offline"))
        return jsonify(conversation=conv_payload(fresh), reply=feedback, kind="quiz_result", ask_rating=True)

    # ---- normal tutoring turn
    if c["mode"] == "direct":
        res = engine.direct_turn(c, history, text)
    else:
        res = engine.socratic_turn(c, history, text, action, seen_misc(cid))
    if not c["topic"] and res["upd"].get("topic") and c["title"] == "New conversation":
        t = res["upd"]["topic"]
        res["upd"]["title"] = TOPICS[t]["name"] if t in TOPICS else (text[:48] or "Custom question")
    if c["title"] == "New conversation" and "title" not in res["upd"] and res["upd"].get("topic") == "general":
        res["upd"]["title"] = text[:48]
    fresh = apply_turn(c, res)
    return jsonify(conversation=conv_payload(fresh), reply=res["reply"], kind=res["kind"],
                   source=res["source"], misconceptions=[m["label"] for m in res["misconceptions"]])


@app.post("/api/conversations/<int:cid>/quiz")
@login_required()
def start_quiz(cid):
    c = own_conv(cid)
    if not c:
        return jsonify(error="Not found"), 404
    if c["quiz_state"] in ("asked", "done"):
        return jsonify(error="Retention check already taken for this chat."), 400
    if not c["topic"]:
        return jsonify(error="Choose a topic first."), 400
    question, src = engine.quiz_question(c, db.get_messages(cid))
    if not question:
        return jsonify(error="No retention check available for this custom topic right now."), 400
    db.run("UPDATE conversations SET quiz_state='asked' WHERE id=?", (cid,))
    c["quiz_state"] = "asked"
    db.add_message(cid, "tutor", question, {"kind": "quiz", "source": src})
    return jsonify(conversation=conv_payload(db.q("SELECT * FROM conversations WHERE id=?", (cid,), one=True)),
                   reply=question, kind="quiz")


@app.post("/api/conversations/<int:cid>/confidence")
@login_required()
def confidence(cid):
    c = own_conv(cid)
    if not c:
        return jsonify(error="Not found"), 404
    v = int(request.get_json(force=True).get("confidence", 0))
    if not 1 <= v <= 5:
        return jsonify(error="1-5 please"), 400
    db.run("UPDATE conversations SET confidence=? WHERE id=?", (v, cid))
    return jsonify(ok=True)


# ----------------------------------------------------------------- progress
@app.get("/api/progress")
@login_required()
def my_progress():
    p = db.progress_for(request.user["id"])
    p["topics"] = {k: dict(name=v["name"], icon=v["icon"]) for k, v in TOPICS.items()}
    return jsonify(p)


@app.get("/api/teacher/students")
@login_required("teacher")
def teacher_students():
    out = []
    for u in db.q("SELECT id,username,name,created FROM users WHERE role='student' ORDER BY name"):
        p = db.progress_for(u["id"])
        vals = list(p["mastery"].values())
        last = db.q("SELECT MAX(updated) m FROM conversations WHERE user_id=?", (u["id"],), one=True)["m"]
        out.append({**u, "sessions": p["totals"]["sessions"], "hints": p["totals"]["hints_used"],
                    "avg_mastery": round(sum(vals) / len(vals), 1) if vals else None,
                    "misconceptions": sum(m["n"] for m in p["misconceptions"]), "last_active": last})
    return jsonify(students=out, compare=db.compare_modes())


@app.get("/api/teacher/students/<int:uid>")
@login_required("teacher")
def teacher_student(uid):
    u = db.q("SELECT id,username,name FROM users WHERE id=? AND role='student'", (uid,), one=True)
    if not u:
        return jsonify(error="Not found"), 404
    p = db.progress_for(uid)
    p["topics"] = {k: dict(name=v["name"], icon=v["icon"]) for k, v in TOPICS.items()}
    return jsonify(student=u, progress=p)


# ------------------------------------------------------------------- static
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    print(f"\n  ThinkWise AI running on http://127.0.0.1:{port}   (LLM provider: {llm.status()['provider']})\n")
    app.run(host="0.0.0.0", port=port, debug=os.getenv("FLASK_DEBUG") == "1")
