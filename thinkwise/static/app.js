/* ThinkWise AI — single-page frontend (vanilla JS, no build step, no CDN). */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const S = { user: null, topics: [], convs: [], conv: null, msgs: [], newMode: "socratic", busy: false, llm: null };

/* ---------------- API helper ---------------- */
async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {
    method: opts.method || (opts.body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json" },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
    credentials: "same-origin",
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(data.error || "Request failed"), { status: r.status });
  return data;
}

/* ---------------- safe markdown-lite ---------------- */
const esc = s => s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
function md(text) {
  // 1) pull out fenced code, 2) escape everything, 3) re-apply light formatting (XSS-safe: escape first)
  const blocks = [];
  text = text.replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) => { blocks.push(code.replace(/\n$/, "")); return `\u0000${blocks.length - 1}\u0000`; });
  let h = esc(text);
  h = h.replace(/`([^`\n]+)`/g, "<code>$1</code>")
       .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
       .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?:;]|$)/g, "$1<i>$2</i>");
  const out = []; let list = false;
  for (const line of h.split("\n")) {
    if (/^\s*[-•]\s+/.test(line)) { if (!list) { out.push("<ul>"); list = true; } out.push("<li>" + line.replace(/^\s*[-•]\s+/, "") + "</li>"); continue; }
    if (list) { out.push("</ul>"); list = false; }
    if (/^&gt;\s?/.test(line)) out.push("<blockquote>" + line.replace(/^&gt;\s?/, "") + "</blockquote>");
    else if (line.trim() === "") out.push("");
    else out.push("<p>" + line + "</p>");
  }
  if (list) out.push("</ul>");
  return out.join("").replace(/\u0000(\d+)\u0000/g, (_, i) => `<pre><code>${esc(blocks[i])}</code></pre>`).replace(/<p>(<pre>)/g, "$1").replace(/(<\/pre>)<\/p>/g, "$1");
}
const fmtDate = t => t ? new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—";
const ago = t => { if (!t) return "never"; const m = (Date.now() / 1000 - t) / 60; return m < 1 ? "just now" : m < 60 ? Math.round(m) + " min ago" : m < 1440 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " d ago"; };

/* ---------------- auth ---------------- */
let authMode = "login";
function setAuthMode(m) {
  authMode = m;
  $$(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.mode === m));
  $$(".reg-only").forEach(e => e.classList.toggle("hidden", m !== "register"));
  $("#auth-btn").textContent = m === "login" ? "Log in" : "Create account";
  syncRole();
}
function syncRole() { $(".teacher-only").classList.toggle("hidden", !(authMode === "register" && $("#a-role").value === "teacher")); }
$$(".tabs button").forEach(b => b.onclick = () => setAuthMode(b.dataset.mode));
$("#a-role").onchange = syncRole;
$("#auth-form").onsubmit = async e => {
  e.preventDefault(); $("#auth-err").textContent = "";
  try {
    const body = { username: $("#a-user").value, password: $("#a-pass").value };
    if (authMode === "register") Object.assign(body, { name: $("#a-name").value, role: $("#a-role").value, teacher_code: $("#a-code").value });
    const d = await api(authMode === "login" ? "/login" : "/register", { body });
    S.user = d.user; await boot();
  } catch (err) { $("#auth-err").textContent = err.message; }
};
$("#logout").onclick = async () => { await api("/logout", { method: "POST", body: {} }); location.reload(); };

/* ---------------- boot ---------------- */
async function init() {
  setAuthMode("login");
  const me = await api("/me");
  S.llm = me.llm;
  if (me.user) { S.user = me.user; await boot(); } else { $("#auth").classList.remove("hidden"); }
}
async function boot() {
  $("#auth").classList.add("hidden"); $("#app").classList.remove("hidden");
  $("#who").textContent = `${S.user.name} · ${S.user.role}`;
  $(".teacher-nav").classList.toggle("hidden", S.user.role !== "teacher");
  const me = await api("/me"); S.llm = me.llm;
  const b = $("#llm-badge");
  b.className = "badge" + (S.llm.provider !== "offline" ? " live" : "");
  b.textContent = S.llm.provider !== "offline" ? `🟢 AI model: ${S.llm.provider} (free tier)` : "🟡 Offline tutor engine (add a free API key to unlock any topic)";
  S.topics = (await api("/topics")).topics;
  await loadConvs();
  showView("tutor"); renderWelcome();
}

/* ---------------- navigation ---------------- */
function showView(v) {
  $$(".view").forEach(e => e.classList.add("hidden")); $("#view-" + v).classList.remove("hidden");
  $$(".nav").forEach(b => b.classList.toggle("on", b.dataset.view === v));
  $("#view-title").textContent = { tutor: "Tutor", progress: "My progress", teacher: "Teacher monitor", about: "How it works" }[v];
  $("#side").classList.remove("open");
  if (v === "progress") renderProgress(); if (v === "teacher") renderTeacher(); if (v === "about") renderAbout();
}
$$(".nav").forEach(b => b.onclick = () => showView(b.dataset.view));
$("#menu").onclick = () => $("#side").classList.toggle("open");
$("#new-chat").onclick = () => { S.conv = null; S.msgs = []; showView("tutor"); renderWelcome(); renderConvList(); };

/* ---------------- conversations ---------------- */
async function loadConvs() { S.convs = (await api("/conversations")).conversations; renderConvList(); }
function renderConvList() {
  const el = $("#conv-list"); el.innerHTML = "";
  if (!S.convs.length) { el.innerHTML = '<div class="empty">No chats yet</div>'; return; }
  S.convs.forEach(c => {
    const d = document.createElement("div"); d.className = "conv" + (S.conv && S.conv.id === c.id ? " on" : "");
    d.innerHTML = `<span>${c.mode === "direct" ? "⚡" : "🧭"}</span><div class="t">${esc(c.title || "Untitled")}<div class="m">${ago(c.updated)}</div></div><button class="x" title="Delete">✕</button>`;
    d.onclick = () => openConv(c.id);
    $(".x", d).onclick = async ev => { ev.stopPropagation(); if (!confirm("Delete this conversation?")) return; await api("/conversations/" + c.id, { method: "DELETE" }); if (S.conv && S.conv.id === c.id) { S.conv = null; renderWelcome(); } loadConvs(); };
    el.appendChild(d);
  });
}
async function openConv(id) {
  const d = await api("/conversations/" + id); S.conv = d.conversation; S.msgs = d.messages;
  showView("tutor"); renderChat(); renderConvList();
}
async function startConv(topic) {
  const d = await api("/conversations", { body: { topic, mode: S.newMode } });
  S.conv = d.conversation; S.msgs = d.messages; await loadConvs(); renderChat();
}

/* ---------------- chat rendering ---------------- */
function renderWelcome() {
  S.conv = null; S.msgs = [];
  $("#chat-title").textContent = "What do you want to understand?";
  $("#chat-sub").textContent = "Pick a topic or just ask — I’ll guide you with questions instead of answers.";
  $("#steps-bar").classList.add("hidden"); $("#rating").classList.add("hidden");
  setMode(S.newMode, false);
  const chat = $("#chat"); chat.innerHTML = "";
  const w = document.createElement("div"); w.className = "msg tutor";
  w.innerHTML = `<div class="who">ThinkWise</div><p>Hi ${esc(S.user.name.split(" ")[0])}! 👋 Choose a topic to begin a guided path — or type any question below${S.llm.provider === "offline" ? " (built-in topics only until an AI key is added)" : ""}.</p>
    <div class="topic-grid">${S.topics.map(t => `<button class="topic-card" data-t="${t.id}"><span class="ic">${t.icon}</span><div><b>${esc(t.name)}</b><span>${esc(t.blurb)}</span></div></button>`).join("")}</div>`;
  chat.appendChild(w);
  $$(".topic-card", w).forEach(b => b.onclick = () => startConv(b.dataset.t));
  updateControls();
}
function msgEl(m) {
  const d = document.createElement("div");
  const kind = (m.meta && m.meta.kind) || "";
  d.className = `msg ${m.role} ${kind}`;
  let who = "";
  if (m.role === "tutor") {
    const tags = [];
    if (kind === "hint") tags.push("hint"); if (kind === "misconception") tags.push("misconception spotted");
    if (kind === "conclude") tags.push("path complete"); if (kind === "quiz") tags.push("retention check");
    who = `<div class="who">${S.conv && S.conv.mode === "direct" ? "Direct answer" : "ThinkWise"} ${tags.map(t => `<span class="tag">${t}</span>`).join("")}</div>`;
  }
  d.innerHTML = who + md(m.content);
  return d;
}
function renderChat() {
  const c = S.conv, chat = $("#chat"); chat.innerHTML = "";
  $("#chat-title").textContent = c.title || "Conversation";
  $("#chat-sub").textContent = `${c.mode === "direct" ? "⚡ Direct-answer mode" : "🧭 Socratic mode"}${c.topic_name ? " · " + c.topic_name : ""}${c.hints_used ? " · " + c.hints_used + " hint" + (c.hints_used > 1 ? "s" : "") + " used" : ""}`;
  setMode(c.mode, true);
  S.msgs.forEach(m => chat.appendChild(msgEl(m)));
  renderSteps(); updateControls(); scrollDown();
  const showRate = c.quiz_state === "done" && !c.confidence;
  $("#rating").classList.toggle("hidden", !showRate);
  if (showRate) renderStars();
}
function renderSteps() {
  const c = S.conv, bar = $("#steps-bar");
  if (!c || c.mode !== "socratic" || !c.steps_total || c.topic === "general") { bar.classList.add("hidden"); return; }
  bar.classList.remove("hidden");
  bar.innerHTML = "Guided path " + Array.from({ length: c.steps_total }, (_, i) => `<div class="seg ${i < c.step ? "done" : i === c.step ? "cur" : ""}"></div>`).join("") + ` <span>${Math.min(c.step, c.steps_total)}/${c.steps_total}</span>`;
}
function updateControls() {
  const c = S.conv, hint = $("#hint-btn"), quiz = $("#quiz-btn");
  const studentMsgs = S.msgs.filter(m => m.role === "student").length;
  const finished = c && c.steps_total && c.step >= c.steps_total && c.topic !== "general";
  hint.disabled = !c || c.mode !== "socratic" || !c.topic || c.quiz_state === "asked" || c.quiz_state === "done" || finished || S.busy;
  quiz.disabled = !c || !c.topic || c.quiz_state || (studentMsgs < 1 && !finished) || S.busy;
  quiz.textContent = c && c.quiz_state === "done" ? `✅ Retention ${c.quiz_score ?? "–"}%` : "📝 Test my understanding";
  const lvl = c ? c.hint_level : 0;
  $("#hint-dots").innerHTML = [1, 2, 3].map(i => `<i class="${i <= lvl ? "on" : ""}"></i>`).join("");
  $("#msg").placeholder = c && c.quiz_state === "asked" ? "Answer the retention-check question…" : "Type your thinking here… (Enter to send, Shift+Enter for a new line)";
}
function setMode(m, locked) {
  $$("#mode-toggle button").forEach(b => b.classList.toggle("on", b.dataset.mode === m));
  $("#mode-toggle").classList.toggle("locked", locked);
}
$$("#mode-toggle button").forEach(b => b.onclick = () => { if (!S.conv) { S.newMode = b.dataset.mode; setMode(S.newMode, false); } });
const scrollDown = () => requestAnimationFrame(() => { const c = $("#chat"); c.scrollTop = c.scrollHeight; });
function renderStars() {
  const el = $("#stars"); el.innerHTML = "";
  for (let i = 1; i <= 5; i++) {
    const b = document.createElement("button"); b.textContent = "★"; b.title = i + "/5";
    b.onmouseenter = () => $$("#stars button").forEach((x, j) => x.classList.toggle("on", j < i));
    b.onclick = async () => { await api(`/conversations/${S.conv.id}/confidence`, { body: { confidence: i } }); S.conv.confidence = i; $("#rating").classList.add("hidden"); loadConvs(); };
    el.appendChild(b);
  }
}

/* ---------------- sending ---------------- */
function typing() { const d = document.createElement("div"); d.className = "msg tutor"; d.id = "typing"; d.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>'; $("#chat").appendChild(d); scrollDown(); }
async function send(text, action) {
  if (S.busy) return;
  if (!S.conv) { S.busy = true; try { await startConv(null); } finally { S.busy = false; } }
  S.busy = true; updateControls();
  if (text) { const m = { role: "student", content: text, meta: {} }; S.msgs.push(m); $("#chat").appendChild(msgEl(m)); }
  else if (action === "hint") { const d = document.createElement("div"); d.className = "msg student"; d.textContent = "💡 Can I have a hint?"; $("#chat").appendChild(d); }
  typing();
  try {
    const d = await api(`/conversations/${S.conv.id}/message`, { body: { text, action } });
    $("#typing")?.remove();
    S.conv = d.conversation;
    const m = { role: "tutor", content: d.reply, meta: { kind: d.kind } };
    S.msgs.push(m); $("#chat").appendChild(msgEl(m));
    renderSteps(); updateControls(); scrollDown();
    $("#chat-title").textContent = S.conv.title;
    $("#chat-sub").textContent = `${S.conv.mode === "direct" ? "⚡ Direct-answer mode" : "🧭 Socratic mode"}${S.conv.topic_name ? " · " + S.conv.topic_name : ""}${S.conv.hints_used ? " · " + S.conv.hints_used + " hint" + (S.conv.hints_used > 1 ? "s" : "") + " used" : ""}`;
    setMode(S.conv.mode, true);
    if (d.ask_rating) { $("#rating").classList.remove("hidden"); renderStars(); }
    loadConvs();
  } catch (e) {
    $("#typing")?.remove();
    const m = { role: "tutor", content: "⚠️ " + e.message, meta: {} }; $("#chat").appendChild(msgEl(m));
  } finally { S.busy = false; updateControls(); }
}
$("#msg-form").onsubmit = e => { e.preventDefault(); const t = $("#msg").value.trim(); if (!t) return; $("#msg").value = ""; autosize(); send(t); };
$("#msg").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#msg-form").requestSubmit(); } });
const autosize = () => { const t = $("#msg"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 160) + "px"; };
$("#msg").addEventListener("input", autosize);
$("#hint-btn").onclick = () => send("", "hint");
$("#quiz-btn").onclick = async () => {
  try {
    const d = await api(`/conversations/${S.conv.id}/quiz`, { body: {} });
    S.conv = d.conversation; const m = { role: "tutor", content: d.reply, meta: { kind: "quiz" } };
    S.msgs.push(m); $("#chat").appendChild(msgEl(m)); updateControls(); scrollDown();
  } catch (e) { alert(e.message); }
};

/* ---------------- progress ---------------- */
function masteryBars(mastery, topics) {
  const keys = Object.keys(mastery);
  if (!keys.length) return '<div class="empty card">No topic activity yet — start a guided path in the Tutor tab.</div>';
  return '<div class="card bars">' + keys.map(k => {
    const v = mastery[k], cls = v >= 70 ? "hi" : v < 40 ? "lo" : "";
    return `<div class="bar-row"><div>${topics[k]?.icon || "📘"} ${esc(topics[k]?.name || k)}</div><div class="track"><div class="fill ${cls}" style="width:${v}%"></div></div><div><b>${Math.round(v)}%</b></div></div>`;
  }).join("") + "</div>";
}
function progressHTML(p) {
  const t = p.totals, ms = p.mastery;
  const strong = Object.keys(ms).filter(k => ms[k] >= 70).map(k => p.topics[k].name);
  const weak = Object.keys(ms).filter(k => ms[k] < 50).map(k => p.topics[k].name);
  return `
  <div class="stats">
    <div class="card stat"><div class="n">${t.sessions}</div><div class="l">conversations</div></div>
    <div class="card stat"><div class="n">${t.completed}</div><div class="l">retention checks taken</div></div>
    <div class="card stat"><div class="n">${t.avg_quiz || 0}%</div><div class="l">avg retention score</div></div>
    <div class="card stat"><div class="n">${t.hints_used}</div><div class="l">hints used</div></div>
  </div>
  <div class="section">Mastery by topic</div>${masteryBars(ms, p.topics)}
  <div class="section">Strengths &amp; weaknesses</div>
  <div class="card" style="padding:16px">
    <div class="kv"><span>💪 Strong (≥70%)</span><span>${strong.length ? esc(strong.join(", ")) : "—"}</span></div>
    <div class="kv"><span>🎯 Needs practice (&lt;50%)</span><span>${weak.length ? esc(weak.join(", ")) : "—"}</span></div>
  </div>
  <div class="section">Misconceptions detected</div>
  ${p.misconceptions.length ? `<div class="card"><table><tr><th>Misconception</th><th>Times</th><th>Last seen</th></tr>${p.misconceptions.map(m => `<tr><td>${esc(m.label)}</td><td><span class="pill warn">${m.n}×</span></td><td>${ago(m.last)}</td></tr>`).join("")}</table></div>` : '<div class="empty card">None detected yet 🎉</div>'}
  <div class="section">Recent sessions</div>
  ${p.recent.length ? `<div class="card"><table><tr><th>Session</th><th>Mode</th><th>Mastery</th><th>Retention</th><th>Hints</th></tr>${p.recent.map(r => `<tr><td>${esc(r.title || "")}</td><td>${r.mode === "direct" ? "⚡ Direct" : "🧭 Socratic"}</td><td>${Math.round(r.mastery)}%</td><td>${r.quiz ?? "—"}${r.quiz != null ? "%" : ""}</td><td>${r.hints}</td></tr>`).join("")}</table></div>` : '<div class="empty card">No sessions yet.</div>'}`;
}
async function renderProgress() {
  const p = await api("/progress");
  $("#progress-body").innerHTML = `<h2>My learning progress</h2><p class="lead">ThinkWise remembers what you’ve mastered and where you struggled, so future guidance can target your gaps.</p>` + progressHTML(p);
}

/* ---------------- teacher ---------------- */
async function renderTeacher() {
  const d = await api("/teacher/students"), el = $("#teacher-body");
  const cmp = d.compare, f = v => v == null ? "—" : v;
  el.innerHTML = `<h2>Teacher monitor</h2><p class="lead">Track each learner’s progress and compare Socratic guidance with direct answers.</p>
  <div class="section">Socratic vs Direct-answer effectiveness</div>
  <div class="compare">
    ${["socratic", "direct"].map(m => `<div class="card"><h3>${m === "socratic" ? "🧭 Socratic mode" : "⚡ Direct-answer mode"}</h3>
      <div class="kv"><span>Sessions</span><b>${cmp[m].sessions}</b></div>
      <div class="kv"><span>Retention checks taken</span><b>${cmp[m].quizzed}</b></div>
      <div class="kv"><span>Avg retention score</span><b>${f(cmp[m].avg_quiz)}${cmp[m].avg_quiz != null ? "%" : ""}</b></div>
      <div class="kv"><span>Avg self-confidence (1–5)</span><b>${f(cmp[m].avg_confidence)}</b></div>
      <div class="kv"><span>Avg hints / session</span><b>${f(cmp[m].avg_hints)}</b></div></div>`).join("")}
  </div>
  <div class="section">Students</div>
  ${d.students.length ? `<div class="card"><table><tr><th>Student</th><th>Sessions</th><th>Avg mastery</th><th>Hints</th><th>Misconceptions</th><th>Last active</th></tr>
    ${d.students.map(s => `<tr class="click" data-id="${s.id}"><td><b>${esc(s.name)}</b><br><span style="color:var(--muted);font-size:12px">@${esc(s.username)}</span></td><td>${s.sessions}</td><td>${s.avg_mastery == null ? "—" : Math.round(s.avg_mastery) + "%"}</td><td>${s.hints}</td><td>${s.misconceptions}</td><td>${ago(s.last_active)}</td></tr>`).join("")}</table></div>` : '<div class="empty card">No students registered yet.</div>'}
  <div id="student-detail"></div>`;
  $$("tr.click", el).forEach(r => r.onclick = async () => {
    const x = await api("/teacher/students/" + r.dataset.id);
    $("#student-detail").innerHTML = `<div class="section">📋 ${esc(x.student.name)} — detail</div>` + progressHTML(x.progress);
    $("#student-detail").scrollIntoView({ behavior: "smooth" });
  });
}

/* ---------------- about / technical ---------------- */
function renderAbout() {
  $("#about-body").innerHTML = `
  <h2>How ThinkWise AI works</h2>
  <p class="lead">Built from the project synopsis “ThinkWise AI: A Socratic Way of Learning”. Here is the technology behind each feature.</p>
  <h3>One turn of conversation</h3>
  <div class="flow"><span>Student message</span><i>→</i><span>Flask API</span><i>→</i><span>Topic detection</span><i>→</i><span>Misconception radar</span><i>→</i><span>Answer evaluation</span><i>→</i><span>Hint ladder</span><i>→</i><span>(optional) free LLM polish + guard-rails</span><i>→</i><span>SQLite progress update</span></div>
  <h3>Socratic engine (engine.py + knowledge.py)</h3>
  <p>Each topic is a <b>guided path</b> of 4 steps. Every step has a question, a set of regular-expression “concept detectors”, two hints and an insight sentence that is revealed <i>only after</i> you discover it. If your reply contains the key concept the tutor praises you and moves on; otherwise it reflects, probes, and escalates the <b>hint ladder</b>: nudge → pointer → fill-in-the-blank. The full answer is never given.</p>
  <h3>Misconception detection</h3>
  <p>A library of known faulty beliefs (e.g. “arrays start at 1”, “a pointer stores the value”, “O(n) means n seconds”) is matched against your wording. A hit is logged for your profile and answered with a <i>probing question</i>, not a correction.</p>
  <h3>Free AI model (llm.py)</h3>
  <p>The tutor works fully offline. Add a free key for <b>Groq</b>, <b>Google Gemini</b> or <b>OpenRouter</b> (or enable keyless Pollinations) and the model rewrites each turn more naturally and also handles <i>any</i> topic. Guard-rails reject replies that contain no question, are too long, or contain a large code block — then the deterministic tutor takes over.</p>
  <h3>Progress tracking (database.py)</h3>
  <p>SQLite stores users, conversations, messages and misconceptions. Mastery per conversation = 70 pts for guided steps completed + 30 pts from the retention check − 3 pts per hint (max −15). Topic mastery averages your last three sessions.</p>
  <h3>Socratic vs Direct comparison</h3>
  <p>Start a chat in <b>⚡ Direct</b> mode to get plain answers. After either mode, press <b>Test my understanding</b> for a retention question; teachers see average retention scores per mode — the synopsis’ evaluation objective.</p>
  <h3>Security</h3>
  <p>Passwords are hashed (PBKDF2 via Werkzeug), sessions are signed HTTP-only cookies, SQL is parameterised, and the frontend escapes all text before rendering.</p>`;
}

init();
