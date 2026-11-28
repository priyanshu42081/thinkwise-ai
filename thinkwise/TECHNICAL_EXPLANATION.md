# ThinkWise AI — Technical Explanation

## 1. Architecture

```
Browser (HTML/CSS/vanilla JS)  ──fetch JSON──►  Flask (app.py)  ──►  engine.py ──► knowledge.py
                                                     │                  │
                                                     ▼                  └──► llm.py ──► free LLM API (optional)
                                               SQLite (database.py)
```
Three layers: **presentation** (static SPA), **application** (Flask REST + tutoring engine), **data** (SQLite).
This maps to the synopsis modules: *Socratic questioning engine*, *hint generation*, *progress tracking*, *web-based conversational tutor*.

## 2. Technologies and why they were chosen

| Technology | Where | Why |
|---|---|---|
| **Python 3** | whole backend | Required language; best ecosystem for NLP/AI work. |
| **Flask** | `app.py` | Lightweight micro-framework; routes are plain functions returning JSON, easy to explain and test. |
| **SQLite** (`sqlite3` stdlib) | `database.py` | Zero-install file database; enough for a college prototype; parameterised queries (`?`) prevent SQL injection. |
| **Werkzeug security** | register/login | `generate_password_hash` (PBKDF2-SHA256, salted) – passwords are never stored in plain text. |
| **Flask sessions** | auth | Signed, HTTP-only cookie holds `uid`; `SameSite=Lax` limits CSRF. Role (`student`/`teacher`) is checked server-side by the `login_required(role)` decorator. |
| **Regular expressions (`re`)** | `engine.py`, `knowledge.py` | Light-weight “concept detectors”: decide if the student’s answer contains the key idea, and detect misconceptions, without needing a trained model. |
| **urllib (stdlib)** | `llm.py` | Calls free LLM REST APIs with no extra dependency. |
| **Vanilla JavaScript + `fetch`** | `static/app.js` | No build tools or CDN → runs offline, easy to read. Single-page app switches “views” by toggling CSS classes. |
| **CSS variables, Grid, Flexbox, `prefers-color-scheme`** | `style.css` | Responsive layout (sidebar becomes a drawer on mobile) and automatic dark mode. |

## 3. Free API usage
No paid service is needed. `llm.py` supports (all have **free tiers**):

* **Groq** – `https://api.groq.com/openai/v1/chat/completions`, model `llama-3.1-8b-instant`.
* **Google Gemini** – `generativelanguage.googleapis.com … gemini-2.0-flash:generateContent`.
* **OpenRouter** – free `:free` models.
* **Pollinations** – keyless, opt-in (`ENABLE_POLLINATIONS=1`).

`chat()` tries the configured providers in order and **never raises**: on error it returns `None` and the engine uses its deterministic offline tutor. So the site always works, even with no key or no internet.

## 4. The Socratic engine (`engine.py`) — step by step

1. **Topic detection** – each topic has a trigger regex; the topic with most matches wins. Unknown topics become `general` (needs the LLM).
2. **Misconception detection** – `MISCONCEPTIONS` is a list of `(regex, label, probing question)`. A hit is stored in the `misconceptions` table (feeds the student profile) and is answered with a *question* that makes the student confront the contradiction — never a flat correction. Each misconception is flagged once per conversation.
3. **Answer evaluation** – each guided step has `keys` (regexes) and `need` (how many must match). Matching means the student has “discovered” the concept.
4. **Hint ladder** – triggered by the Hint button, by phrases like “just tell me / I give up” (regex `DIRECT_ASK`), or automatically after repeated wrong attempts:
   * Level 1 – nudge, Level 2 – targeted pointer, Level 3 – the insight sentence with the key term replaced by `_____` (fill-in-the-blank).
   * The full answer is never output. Each hint costs 3 mastery points (max 15).
5. **Advance / conclude** – on a correct answer the tutor reveals the insight (`ok`), praises, and asks the next question; at the last step it recaps what *the student* discovered.
6. **LLM “polish” (optional)** – the deterministic result is sent to the LLM as a *private plan*; the model rephrases it naturally and references the student’s own words. **Guard-rails** (`_safe`) reject output that lacks a question, is longer than ~1100 chars or has a code block > 4 lines, and fall back to the plan. For topics outside the curriculum (`general`) the LLM runs free-form under a strict Socratic system prompt and signals progress with tags `[UNDERSTOOD]` / `[MISCONCEPTION: …]`, which the backend strips and records.

**Why hybrid?** A pure LLM tutor tends to “leak” answers and cannot be tracked reliably; a pure rule engine sounds robotic and covers few topics. The hybrid keeps pedagogy and progress tracking deterministic while LLM adds natural language and coverage (this directly addresses the synopsis limitation about hints being too general/specific).

## 5. Progress tracking and analytics (`database.py`)

Tables: `users`, `conversations` (topic, mode, step, hints_used, quiz_score, confidence…), `messages`, `misconceptions`.

Mastery of a conversation (0–100):
* Socratic: `70 × (steps completed / total) + 0.3 × retention score − min(15, 3 × hints)`
* Direct: `0.6 × retention score` (no guided work was done, so only the quiz counts).

Topic mastery = average of the last three sessions → strengths (≥70 %) and weaknesses (<50 %) on the *My progress* page. Teachers see all students plus per-student drill-down.

## 6. Socratic vs Direct comparison (synopsis objective 8)
A chat can be started in **Direct** mode (plain explanation). In either mode **Test my understanding** asks a retention question graded by concept regexes (score = matched / needed). `compare_modes()` aggregates average retention, self-reported confidence (1–5 stars) and hints per mode for the teacher dashboard.

## 7. REST API

| Method & path | Purpose |
|---|---|
| `POST /api/register`, `/api/login`, `/api/logout`, `GET /api/me` | authentication |
| `GET /api/topics` | curriculum list |
| `GET/POST /api/conversations`, `GET/DELETE /api/conversations/<id>` | chat management |
| `POST /api/conversations/<id>/message` | one tutoring turn (`text` and/or `action:"hint"`) |
| `POST …/quiz`, `POST …/confidence` | retention check & rating |
| `GET /api/progress` | student’s mastery, misconceptions, recent sessions |
| `GET /api/teacher/students[/<id>]` | teacher monitoring (teacher role only) |

## 8. Frontend techniques
* **Safe Markdown-lite renderer** (`md()` in app.js): extracts code fences, *escapes all HTML*, then re-applies bold/italic/code/lists → prevents XSS from model or user text.
* **State object `S`** + render functions (`renderChat`, `renderProgress` …) – a tiny hand-written view layer.
* **Optimistic UI**: the student bubble appears immediately; a typing indicator shows until the API replies.
* **Accessibility/responsiveness**: semantic buttons/labels, focus outlines, mobile drawer navigation, dark mode.

## 9. Security summary
Hashed passwords · signed HTTP-only session cookie · server-side role checks · every query scoped to `user_id` · parameterised SQL · output escaping · API keys read from environment (`.env`, never sent to the browser).

## 10. Mapping to the synopsis

| Synopsis item | Implementation |
|---|---|
| Socratic questions instead of answers | guided paths + guard-rails |
| Incremental hints | 3-level hint ladder |
| Detect & correct misconceptions | misconception library + probing questions |
| Track progress over time | SQLite + mastery formula + progress page |
| Personalised guidance | hint level, attempts and misconception history adapt each reply |
| Web-based conversational tutor | Flask + SPA chat |
| Teacher monitors pupils | Teacher monitor view |
| Compare Socratic vs direct AI | Direct mode + retention check + comparison cards |
| Future scope (Hindi/Marathi, voice, LMS, mobile app) | intentionally not implemented, as stated in the synopsis |

## 11. Known limitations
Offline engine covers 10 built-in topics; regex evaluation can miss unusual phrasings (the LLM option mitigates this); English only; no LMS integration; small-sample evaluation.
