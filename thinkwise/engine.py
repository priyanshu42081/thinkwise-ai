"""ThinkWise AI - Socratic tutoring engine.

Pipeline for every student message (Socratic mode)
  1. topic detection              (keyword scoring over the curriculum, else LLM 'general')
  2. misconception detection      (regex library -> probing question, never a flat correction)
  3. answer evaluation            (does the answer contain the key concept of the current step?)
  4. hint-ladder decision         (nudge -> targeted hint -> fill-in-the-blank; NEVER the full answer)
  5. step advancement / conclusion
  6. optional LLM 'polish'        (free API rewrites the plan naturally; guard-rails verify it
                                   still asks a question and does not leak a solution)
"""
import random
import re

import llm
from knowledge import DIRECT_ASK, GREETING, MISCONCEPTIONS, TOPICS

PRAISE = ["Exactly!", "Nicely reasoned!", "That’s it!", "Great thinking!", "You got it!", "Well spotted!"]
REFLECT = ["Interesting — you’re onto something, but I’m not convinced it’s complete yet.",
           "Thanks for trying that. Let’s test your idea.",
           "Good attempt. Let’s look a little closer."]

SOCRATIC_SYSTEM = """You are ThinkWise AI, a Socratic tutor for engineering and programming students.
RULES
- NEVER give the final answer, a full solution, or complete working code, even if begged.
- Reply in at most 90 words, warm and encouraging, and end with exactly ONE guiding question.
- Use analogies, small examples, or ask the student to trace/predict. At most a 1-2 line code snippet.
- If the student is wrong, do not say the correct answer; ask a question that exposes the flaw.
- Respond to what the student actually wrote."""

DIRECT_SYSTEM = """You are a helpful programming and engineering assistant. Give a clear, complete and
correct direct answer with a short example. Keep it under 220 words."""


# ------------------------------------------------------------------ helpers
def detect_topic(text):
    low = text.lower()
    best, score = None, 0
    for tid, t in TOPICS.items():
        s = len(re.findall(t["triggers"], low, flags=re.I))
        if s > score:
            best, score = tid, s
    return best


def detect_misconceptions(low, seen):
    return [m for m in MISCONCEPTIONS if m["key"] not in seen and re.search(m["pattern"], low, re.I)]


def mask(step):
    s = step["ok"].replace("**", "")
    term = step["term"]
    return re.sub(re.escape(term), "_____", s, flags=re.I)


def topic_menu():
    return "\n".join(f"- {t['icon']} **{t['name']}** — {t['blurb']}" for t in TOPICS.values())


def opening(topic_id):
    t = TOPICS[topic_id]
    return (f"Great choice — **{t['name']}**. I won’t just hand you the answer; we’ll build the understanding "
            f"together, one question at a time. Use the **Hint** button whenever you’re stuck.\n\n"
            f"{t['steps'][0]['q']}")


def hint_text(step, level):
    if level <= 1:
        return f"💡 **Hint 1 — a nudge.** {step['h1']}"
    if level == 2:
        return f"💡 **Hint 2 — pointing closer.** {step['h2']}"
    return ("💡 **Hint 3 — fill in the blank.** I’ll show the key idea with the important word hidden:\n\n"
            f"> {mask(step)}\n\nWhat word or idea fills the gap — and how does it answer the question?")


def _history_msgs(history, text, action):
    msgs = []
    for m in history[-8:]:
        role = "user" if m["role"] == "student" else "assistant"
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += "\n" + m["content"]
        else:
            msgs.append({"role": role, "content": m["content"]})
    user = text.strip() or "(The student pressed the Hint button.)"
    if msgs and msgs[-1]["role"] == "user":
        msgs[-1]["content"] += "\n" + user
    else:
        msgs.append({"role": "user", "content": user})
    if msgs[0]["role"] != "user":
        msgs.insert(0, {"role": "user", "content": "(conversation start)"})
    return msgs


def _safe(reply):
    """Guard-rail: Socratic replies must ask a question, stay short and not contain big code blocks."""
    if not reply or "?" not in reply or len(reply) > 1100:
        return False
    for block in re.findall(r"```.*?```", reply, flags=re.S):
        if block.count("\n") > 4:
            return False
    return True


def _polish(conv, history, text, action, plan, extra=""):
    """Let the free LLM rephrase the deterministic plan so it sounds natural and personal."""
    if not llm.available():
        return plan, "offline"
    system = (SOCRATIC_SYSTEM + extra +
              "\n\nPRIVATE TUTOR PLAN for this turn (follow it faithfully; keep its single question and its "
              "facts, but phrase it naturally and refer to what the student said; do not add answers):\n" + plan)
    out, provider = llm.chat(system, _history_msgs(history, text, action), max_tokens=300)
    if out and _safe(out):
        return out, provider
    return plan, "offline"


# ----------------------------------------------------------- socratic mode
def socratic_turn(conv, history, text, action=None, seen_misc=()):
    """Return dict(reply, upd, misconceptions, kind, source). `upd` = column updates for the conversation."""
    text = (text or "").strip()
    low = text.lower()
    topic = conv["topic"]
    upd, miscs = {}, []

    # ---- 1. no topic yet -------------------------------------------------
    if not topic:
        topic = detect_topic(text)
        if topic:
            upd.update(topic=topic, steps_total=len(TOPICS[topic]["steps"]), step=0, hint_level=0, attempts=0)
            plan = opening(topic)
            reply, src = _polish({**conv, **upd}, history, text, None, plan)
            return dict(reply=reply, upd=upd, misconceptions=[], kind="start", source=src)
        if re.match(GREETING, low) or not text:
            return dict(reply="Hi! 👋 I’m ThinkWise — I help you *discover* answers instead of handing them out. "
                              "What would you like to understand today? Pick a topic below or type a question.\n\n" + topic_menu(),
                        upd={}, misconceptions=[], kind="clarify", source="offline")
        if llm.available():
            upd.update(topic="general", steps_total=1, step=0, hint_level=0, attempts=0)
            return _general_turn({**conv, **upd}, history, text, action, upd, seen_misc)
        return dict(reply="That’s an interesting question! Without an AI model connected I can guide you through these built-in topics "
                          "— tell me which one you’re curious about (or add a free API key to unlock any topic):\n\n" + topic_menu(),
                    upd={}, misconceptions=[], kind="clarify", source="offline")

    if topic == "general":
        return _general_turn(conv, history, text, action, upd, seen_misc)

    # ---- knowledge-base topic -------------------------------------------
    t = TOPICS[topic]
    steps = t["steps"]
    idx = conv["step"]
    if idx >= len(steps):  # already finished
        return dict(reply="You’ve already worked through this path 🎉. Press **Test my understanding** to lock it in, "
                          "or start a new chat to explore another topic.",
                    upd={}, misconceptions=[], kind="done", source="offline")
    step = steps[idx]

    asked_hint = action == "hint"
    passed = bool(text) and sum(1 for k in step["keys"] if re.search(k, low, re.I)) >= step.get("need", 1)

    # ---- 2. misconceptions ----------------------------------------------
    if text and not asked_hint:
        found = detect_misconceptions(low, seen_misc)
        if found:
            m = found[0]
            miscs = [dict(key=m["key"], label=m["label"])]
            plan = "🔎 " + m["probe"]
            reply, src = _polish(conv, history, text, action, plan,
                                 f"\nThe student seems to hold this misconception: {m['label']}. Expose it with a question.")
            return dict(reply=reply, upd={}, misconceptions=miscs, kind="misconception", source=src)

    # ---- 3. hint ladder ---------------------------------------------------
    stuck = bool(re.search(DIRECT_ASK, low)) and not passed
    if asked_hint or stuck:
        level = min(3, conv["hint_level"] + 1)
        upd.update(hint_level=level, hints_used=conv["hints_used"] + 1)
        prefix = ""
        if stuck and not asked_hint:
            prefix = "I know it’s tempting to just get the answer — but you’ll remember it far better if you find it yourself. Here’s some help:\n\n"
        plan = prefix + hint_text(step, level)
        reply, src = _polish(conv, history, text, action, plan,
                             f"\nThe student needs a hint (level {level}/3). Give ONLY that level of help.")
        return dict(reply=reply, upd=upd, misconceptions=[], kind="hint", source=src)

    # ---- too short to judge -----------------------------------------------
    if len(text.split()) < 3 and not passed:
        return dict(reply="Could you say a little more? Tell me your reasoning in a sentence or two — even a half-formed idea helps me guide you.",
                    upd={}, misconceptions=[], kind="probe", source="offline")

    # ---- 4. correct answer -> advance ------------------------------------
    if passed:
        nxt = idx + 1
        upd.update(step=nxt, hint_level=0, attempts=0)
        praise = random.choice(PRAISE)
        if nxt >= len(steps):
            plan = (f"{praise} {step['ok']}\n\n🎓 **Path complete!** {t['summary']}\n\n"
                    f"Now let’s see if it sticks: press **Test my understanding** for a quick retention check.")
            reply, src = _polish({**conv, **upd}, history, text, action, plan,
                                 "\nThe student finished the topic: celebrate, recap what THEY discovered, and invite them to take the retention check. A question is optional this turn.")
            if "?" not in reply:
                reply += "\n\nReady for the retention check?"
            return dict(reply=reply, upd=upd, misconceptions=[], kind="conclude", source=src)
        plan = f"{praise} {step['ok']}\n\n{steps[nxt]['q']}"
        reply, src = _polish({**conv, **upd}, history, text, action, plan)
        return dict(reply=reply, upd=upd, misconceptions=[], kind="advance", source=src)

    # ---- 5. incorrect / partial -> reflect, then escalate hints ------------
    attempts = conv["attempts"] + 1
    upd["attempts"] = attempts
    if attempts == 1:
        plan = (f"{random.choice(REFLECT)} Can you explain *why* you think that — try tracing a tiny example step by step?\n\n"
                f"(Reminder: the question was — {step['q']})")
        kind = "probe"
    else:
        level = min(3, max(conv["hint_level"], attempts - 1))
        upd.update(hint_level=level, hints_used=conv["hints_used"] + 1)
        plan = f"Not quite yet — let’s narrow it down.\n\n{hint_text(step, level)}"
        kind = "hint"
    reply, src = _polish(conv, history, text, action, plan,
                         "\nThe student’s answer was incomplete or wrong. Do not reveal the right answer.")
    return dict(reply=reply, upd=upd, misconceptions=[], kind=kind, source=src)


# ------------------------------------------------ free-form (LLM only) topic
def _general_turn(conv, history, text, action, upd, seen_misc):
    level = conv["hint_level"]
    if action == "hint":
        level = min(3, level + 1)
        upd.update(hint_level=level, hints_used=conv["hints_used"] + 1)
    elif re.search(DIRECT_ASK, text.lower()):
        level = min(3, level + 1)
        upd.update(hint_level=level, hints_used=conv["hints_used"] + 1)
    extra = (f"\nCurrent hint level: {level}/3 (0 = no hint yet; 1 = gentle nudge; 2 = point to the relevant principle; "
             f"3 = partial worked step with a gap for the student). Never exceed that level."
             "\nTAGS: If, in THIS reply, you judge the student has now genuinely demonstrated the core concept, "
             "start your reply with [UNDERSTOOD]. If they hold a clear misconception, start with [MISCONCEPTION: <5-word label>]."
             "\nIf the student has not yet shared their own thinking, first ask what they already know or have tried.")
    out, provider = llm.chat(SOCRATIC_SYSTEM + extra, _history_msgs(history, text, action), max_tokens=320)
    if not out:
        return dict(reply="I couldn’t reach the AI model just now 😕. Please try again in a moment, or choose one of the built-in topics:\n\n" + topic_menu(),
                    upd=upd, misconceptions=[], kind="error", source="offline")
    miscs = []
    m = re.search(r"\[MISCONCEPTION:\s*([^\]]{3,60})\]", out)
    if m:
        label = m.group(1).strip()
        miscs = [dict(key="llm_" + re.sub(r"\W+", "_", label.lower()), label=label)]
        out = out.replace(m.group(0), "").strip()
    if "[UNDERSTOOD]" in out:
        out = out.replace("[UNDERSTOOD]", "").strip()
        upd.update(step=1, steps_total=1)
    if not _safe(out):
        out = ("Let’s slow down and think about this together. What do you already know about the problem, "
               "and where exactly do you get stuck?")
    return dict(reply=out, upd=upd, misconceptions=miscs, kind="general", source=provider)


# -------------------------------------------------------------- direct mode
def direct_turn(conv, history, text):
    """Baseline 'answer-engine' behaviour used for the Socratic-vs-Direct comparison."""
    upd = {}
    topic = conv["topic"] or detect_topic(text)
    if topic and not conv["topic"]:
        upd["topic"] = topic
    if llm.available():
        out, provider = llm.chat(DIRECT_SYSTEM, _history_msgs(history, text, None), max_tokens=500)
        if out:
            if not topic and not conv["topic"]:
                upd["topic"] = "general"
            return dict(reply=out, upd=upd, misconceptions=[], kind="direct", source=provider)
    if topic:
        return dict(reply=TOPICS[topic]["direct"], upd=upd, misconceptions=[], kind="direct", source="offline")
    return dict(reply="In Direct mode I explain concepts outright. I currently know these topics offline — which one do you want?\n\n" + topic_menu(),
                upd={}, misconceptions=[], kind="clarify", source="offline")


# --------------------------------------------------------- retention check
def quiz_question(conv, history):
    topic = conv["topic"]
    if topic in TOPICS:
        return TOPICS[topic]["check"]["q"], "offline"
    if llm.available():
        out, prov = llm.chat("Write ONE short question (max 30 words) that tests the core concept discussed in this conversation. "
                             "Begin with 'Retention check:'. Output only the question.", _history_msgs(history, "Create the retention-check question.", None), 80)
        if out:
            return out, prov
    return None, None


def grade_quiz(conv, history, answer):
    """Return (score 0-100, feedback markdown)."""
    topic = conv["topic"]
    if topic in TOPICS:
        c = TOPICS[topic]["check"]
        low = answer.lower()
        matched = sum(1 for k in c["keys"] if re.search(k, low, re.I))
        score = round(min(1.0, matched / c["need"]) * 100)
        verdict = "🌟 Excellent recall!" if score >= 100 else ("👍 Partly there." if score > 0 else "Not yet — and that’s fine, it shows what to revisit.")
        return score, f"{verdict}\n\n**Retention score: {score}%**\n\n**Model answer:** {c['answer']}"
    out, _ = llm.chat("Grade the student's answer to the last retention-check question. Reply EXACTLY as:\nSCORE: <0-100>\nFEEDBACK: <2 sentences, include the correct idea>",
                      _history_msgs(history, answer, None), 150, 0.1)
    if out:
        m = re.search(r"SCORE:\s*(\d{1,3})", out)
        f = re.search(r"FEEDBACK:\s*(.+)", out, re.S)
        if m:
            s = min(100, int(m.group(1)))
            return s, f"**Retention score: {s}%**\n\n{f.group(1).strip() if f else ''}"
    return None, "I couldn’t grade that automatically, but rate your confidence below."
