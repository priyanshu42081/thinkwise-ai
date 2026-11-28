"""SQLite persistence layer for ThinkWise AI (users, conversations, messages, misconceptions)."""
import json
import sqlite3
import time
from pathlib import Path

DB_PATH = Path(__file__).with_name("thinkwise.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  pw_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'student',
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id),
  topic TEXT,
  mode TEXT NOT NULL DEFAULT 'socratic',
  title TEXT,
  step INTEGER NOT NULL DEFAULT 0,
  steps_total INTEGER NOT NULL DEFAULT 0,
  hint_level INTEGER NOT NULL DEFAULT 0,
  attempts INTEGER NOT NULL DEFAULT 0,
  hints_used INTEGER NOT NULL DEFAULT 0,
  quiz_state TEXT,
  quiz_score REAL,
  confidence INTEGER,
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  conv_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role TEXT NOT NULL,            -- 'student' | 'tutor'
  content TEXT NOT NULL,
  meta TEXT,                     -- JSON (kind, hint level, source ...)
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS misconceptions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  conv_id INTEGER NOT NULL,
  topic TEXT,
  key TEXT NOT NULL,
  label TEXT NOT NULL,
  created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conv_id);
"""


def get_db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db():
    with get_db() as con:
        con.executescript(SCHEMA)


def q(sql, args=(), one=False):
    with get_db() as con:
        rows = con.execute(sql, args).fetchall()
    rows = [dict(r) for r in rows]
    return (rows[0] if rows else None) if one else rows


def run(sql, args=()):
    with get_db() as con:
        cur = con.execute(sql, args)
        return cur.lastrowid


def add_message(conv_id, role, content, meta=None):
    run("INSERT INTO messages(conv_id,role,content,meta,created) VALUES(?,?,?,?,?)",
        (conv_id, role, content, json.dumps(meta or {}), time.time()))
    run("UPDATE conversations SET updated=? WHERE id=?", (time.time(), conv_id))


def get_messages(conv_id):
    rows = q("SELECT role,content,meta,created FROM messages WHERE conv_id=? ORDER BY id", (conv_id,))
    for r in rows:
        r["meta"] = json.loads(r["meta"] or "{}")
    return rows


# ---------------------------------------------------------------- analytics
def conv_mastery(c):
    """Understanding score 0-100 for one conversation.

    Socratic: 70 pts for guided steps completed, 30 pts from the retention check,
              minus 3 pts per hint used (max -15).
    Direct  : the student never worked through steps, so only the retention check
              counts (scaled to 60) -- this is what makes the comparison meaningful.
    """
    quiz = c["quiz_score"]
    if c["mode"] == "direct":
        return round(0.6 * quiz, 1) if quiz is not None else 0.0
    frac = (c["step"] / c["steps_total"]) if c["steps_total"] else 0
    score = 70 * min(frac, 1) + (0.3 * quiz if quiz is not None else 0)
    score -= min(15, 3 * c["hints_used"])
    return round(max(0.0, min(100.0, score)), 1)


def progress_for(user_id):
    convs = q("SELECT * FROM conversations WHERE user_id=? ORDER BY created", (user_id,))
    topics = {}
    for c in convs:
        if not c["topic"] or c["topic"] == "general":
            continue
        topics.setdefault(c["topic"], []).append(conv_mastery(c))
    mastery = {t: round(sum(v[-3:]) / len(v[-3:]), 1) for t, v in topics.items()}
    miscs = q("""SELECT label, topic, COUNT(*) n, MAX(created) last FROM misconceptions
                 WHERE user_id=? GROUP BY label ORDER BY n DESC""", (user_id,))
    socratic = [c for c in convs if c["mode"] == "socratic"]
    return {
        "mastery": mastery,
        "misconceptions": miscs,
        "totals": {
            "sessions": len(convs),
            "completed": sum(1 for c in convs if c["quiz_state"] == "done"),
            "hints_used": sum(c["hints_used"] for c in convs),
            "socratic_sessions": len(socratic),
            "avg_quiz": round(sum(c["quiz_score"] for c in convs if c["quiz_score"] is not None) /
                              max(1, sum(1 for c in convs if c["quiz_score"] is not None)), 1),
        },
        "recent": [{"id": c["id"], "title": c["title"], "topic": c["topic"], "mode": c["mode"],
                    "mastery": conv_mastery(c), "quiz": c["quiz_score"], "hints": c["hints_used"],
                    "updated": c["updated"]} for c in reversed(convs[-10:])],
    }


def compare_modes():
    out = {}
    for mode in ("socratic", "direct"):
        rows = q("SELECT * FROM conversations WHERE mode=?", (mode,))
        quizzed = [r for r in rows if r["quiz_score"] is not None]
        rated = [r for r in rows if r["confidence"] is not None]
        out[mode] = {
            "sessions": len(rows),
            "quizzed": len(quizzed),
            "avg_quiz": round(sum(r["quiz_score"] for r in quizzed) / len(quizzed), 1) if quizzed else None,
            "avg_confidence": round(sum(r["confidence"] for r in rated) / len(rated), 2) if rated else None,
            "avg_hints": round(sum(r["hints_used"] for r in rows) / len(rows), 2) if rows else None,
        }
    return out
