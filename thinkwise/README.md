# ThinkWise AI — A Socratic Way of Learning

Web-based Socratic tutor for engineering & programming (Flask + SQLite + vanilla JS).

## Run
```bash
pip install -r requirements.txt
python app.py            # open http://127.0.0.1:5000
```
Sign up as a **Student**. To see the teacher monitor sign up as **Teacher** with code `teacher123`
(change it with `TEACHER_CODE` in `.env`).

## Free AI model (optional)
Works out of the box with the built-in offline Socratic engine (10 topics).
For *any* topic and more natural wording, copy `.env.example` to `.env` and add ONE free key
(Groq / Gemini / OpenRouter) — or set `ENABLE_POLLINATIONS=1` for a keyless free API.

## Layout
| File | Purpose |
|---|---|
| `app.py` | Flask REST API, auth, sessions |
| `engine.py` | Socratic engine: topic detection, misconception radar, hint ladder, guard-rails, quiz grading |
| `knowledge.py` | Curriculum: guided paths, hints, misconception library |
| `llm.py` | Free LLM adapters (Groq, Gemini, OpenRouter, Pollinations) using only the stdlib |
| `database.py` | SQLite schema, mastery formula, analytics |
| `static/` | Single-page frontend (`index.html`, `style.css`, `app.js`) |
| `TECHNICAL_EXPLANATION.md` | Detailed explanation of every technology/technique used |
