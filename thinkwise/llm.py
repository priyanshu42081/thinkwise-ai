"""Pluggable *free* LLM back-ends (all standard library, no SDK needed).

Order of preference (LLM_PROVIDER=auto):
  1. Groq        - free API key  (https://console.groq.com)            GROQ_API_KEY
  2. Gemini      - free API key  (https://aistudio.google.com/apikey)  GEMINI_API_KEY
  3. OpenRouter  - free ':free' models, free key (openrouter.ai)       OPENROUTER_API_KEY
  4. Pollinations- NO key at all, opt-in with ENABLE_POLLINATIONS=1

If nothing is configured or a call fails, `chat()` returns None and the engine
falls back to its built-in offline Socratic tutor, so the site always works.
"""
import json
import os
import urllib.error
import urllib.request

TIMEOUT = float(os.getenv("LLM_TIMEOUT", "25"))
last_error = None


def _post(url, payload, headers=None):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json",
                                                          "User-Agent": "ThinkWiseAI/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode())


def _openai_style(url, key, model, system, messages, max_tokens, temperature):
    msgs = [{"role": "system", "content": system}] + messages
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    out = _post(url, {"model": model, "messages": msgs, "max_tokens": max_tokens, "temperature": temperature}, headers)
    return out["choices"][0]["message"]["content"]


def _groq(system, messages, mt, temp):
    return _openai_style("https://api.groq.com/openai/v1/chat/completions", os.getenv("GROQ_API_KEY"),
                         os.getenv("GROQ_MODEL", "llama-3.1-8b-instant"), system, messages, mt, temp)


def _openrouter(system, messages, mt, temp):
    return _openai_style("https://openrouter.ai/api/v1/chat/completions", os.getenv("OPENROUTER_API_KEY"),
                         os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"), system, messages, mt, temp)


def _pollinations(system, messages, mt, temp):
    return _openai_style("https://text.pollinations.ai/openai", None, "openai", system, messages, mt, temp)


def _gemini(system, messages, mt, temp):
    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={os.getenv('GEMINI_API_KEY')}"
    contents = [{"role": "user" if m["role"] == "user" else "model", "parts": [{"text": m["content"]}]} for m in messages]
    out = _post(url, {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                      "generationConfig": {"maxOutputTokens": mt, "temperature": temp}})
    return out["candidates"][0]["content"]["parts"][0]["text"]


PROVIDERS = {"groq": _groq, "gemini": _gemini, "openrouter": _openrouter, "pollinations": _pollinations}


def available():
    """Ordered list of provider names that are configured."""
    forced = os.getenv("LLM_PROVIDER", "auto").lower()
    if forced == "offline":
        return []
    if forced in PROVIDERS:
        return [forced]
    names = []
    if os.getenv("GROQ_API_KEY"):
        names.append("groq")
    if os.getenv("GEMINI_API_KEY"):
        names.append("gemini")
    if os.getenv("OPENROUTER_API_KEY"):
        names.append("openrouter")
    if os.getenv("ENABLE_POLLINATIONS") == "1":
        names.append("pollinations")
    return names


def status():
    names = available()
    return {"provider": names[0] if names else "offline", "configured": names, "last_error": last_error}


def chat(system, messages, max_tokens=350, temperature=0.4):
    """Return (text, provider) or (None, None).  Never raises."""
    global last_error
    for name in available():
        try:
            text = PROVIDERS[name](system, messages, max_tokens, temperature)
            if text and text.strip():
                last_error = None
                return text.strip(), name
        except (urllib.error.URLError, urllib.error.HTTPError, KeyError, IndexError, TimeoutError,
                json.JSONDecodeError, OSError) as e:
            last_error = f"{name}: {type(e).__name__}: {e}"
    return None, None
