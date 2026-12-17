// The whole page: ask the local server how things are every few seconds, and
// draw it. No build step and no library -- this file is served as it is.
// Every piece of text goes in with textContent: nothing the server or an AI
// wrote is ever read as markup.
"use strict";

const POLL_MS = 3000;
const STUDY_POLL_MS = 1000;
const TOOL_ORDER = ["codex", "claude"];

let token = "";
let stopped = false;
let misses = 0;
const rows = {};

function el(tag, attrs, children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === "text") node.textContent = value;
    else if (key === "hidden") node.hidden = Boolean(value);
    else node.setAttribute(key, value);
  }
  for (const child of children || []) node.append(child);
  return node;
}

async function session() {
  const reply = await fetch("/api/session", { cache: "no-store" });
  if (reply.ok) token = (await reply.json()).token;
}

async function send(path, body) {
  return fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Workshop-Token": token },
    body: JSON.stringify(body || {}),
  });
}

async function post(path, body) {
  // A button can be pressed before the first status has come back, and the
  // app can have been restarted under a page that stayed open: either way the
  // token is fetched and the request sent once more, rather than a press that
  // does nothing.
  if (!token) await session();
  let reply = await send(path, body);
  if (reply.status === 403) {
    await session();
    reply = await send(path, body);
  }
  let data = {};
  try { data = await reply.json(); } catch (_) { /* an empty reply */ }
  if (!reply.ok) throw new Error(data.error || "요청을 처리하지 못했습니다.");
  return data;
}

function buildRow(name) {
  const badge = el("span", { class: "badge", "data-testid": `badge-${name}` });
  const label = el("span", { class: "tool-name" });
  const account = el("span", { class: "tool-account" });
  const line = el("p", { class: "tool-line", "data-testid": `line-${name}` });

  const link = el("a", { target: "_blank", rel: "noopener noreferrer", text: "이 주소" });
  const urlLine = el("p", { hidden: true }, ["브라우저가 열리지 않았으면 ", link, "를 열어 주십시오."]);
  const codeInput = el("input", { type: "text", autocomplete: "off", spellcheck: "false", id: `code-${name}`, "data-testid": `code-${name}` });
  const codeSend = el("button", { type: "button", class: "btn", text: "보내기", "data-testid": `code-send-${name}` });
  const codeBox = el("div", { hidden: true }, [
    el("label", { for: `code-${name}`, text: "브라우저에 코드가 보이면 여기에 붙여 넣어 주십시오." }),
    el("div", { class: "row" }, [codeInput, codeSend]),
  ]);
  const note = el("div", { class: "note", hidden: true, "data-testid": `login-note-${name}` }, [
    el("p", { text: "브라우저에서 로그인을 마치면 자동으로 확인합니다." }),
    urlLine,
    codeBox,
  ]);
  const error = el("p", { class: "error", hidden: true, role: "alert", "data-testid": `error-${name}` });

  const loginBtn = el("button", { type: "button", class: "btn", text: "로그인", "data-testid": `login-${name}` });
  const recheckBtn = el("button", { type: "button", class: "btn quiet", text: "다시 확인", "data-testid": `recheck-${name}` });
  const cancelBtn = el("button", { type: "button", class: "btn quiet", text: "로그인 취소", hidden: true });

  const where = el("dd", { class: "mono", "data-testid": `path-${name}` });
  const ver = el("dd", { "data-testid": `version-${name}` });
  const pathInput = el("input", { type: "text", autocomplete: "off", spellcheck: "false", id: `manual-${name}`, "data-testid": `manual-${name}` });
  const pathSave = el("button", { type: "button", class: "btn quiet", text: "저장", "data-testid": `manual-save-${name}` });
  const lines = el("pre", { class: "lines", hidden: true });
  const details = el("details", { class: "inner", "data-testid": `details-${name}` }, [
    el("summary", { text: "자세히" }),
    el("dl", { class: "facts" }, [el("dt", { text: "찾은 위치" }), where, el("dt", { text: "버전" }), ver]),
    el("label", { for: `manual-${name}`, text: "프로그램의 위치를 직접 지정합니다. 비워서 저장하면 자동으로 찾습니다." }),
    el("div", { class: "row" }, [pathInput, pathSave]),
    lines,
  ]);

  const root = el("div", { class: "tool", "data-testid": `tool-${name}` }, [
    el("div", { class: "tool-head" }, [el("div", {}, [label, account]), badge]),
    line, note, error,
    el("div", { class: "tool-actions" }, [loginBtn, recheckBtn, cancelBtn]),
    details,
  ]);

  const fail = (err) => { error.textContent = err.message; error.hidden = false; };
  const act = (fn) => async () => {
    error.hidden = true;
    try { await fn(); await refresh(); } catch (err) { fail(err); }
  };
  loginBtn.addEventListener("click", act(() => post("/api/login", { tool: name })));
  recheckBtn.addEventListener("click", act(() => post("/api/recheck", { tool: name })));
  cancelBtn.addEventListener("click", act(() => post("/api/login/cancel", { tool: name })));
  codeSend.addEventListener("click", act(async () => {
    await post("/api/login/code", { tool: name, code: codeInput.value });
    codeInput.value = "";
  }));
  pathSave.addEventListener("click", act(() => post("/api/tool-path", { tool: name, path: pathInput.value })));

  return { root, badge, label, account, line, note, urlLine, link, codeBox, loginBtn, cancelBtn,
           where, ver, pathInput, lines, details, typed: false };
}

function drawTool(name, info) {
  if (!rows[name]) {
    rows[name] = buildRow(name);
    document.getElementById("tools").append(rows[name].root);
    rows[name].pathInput.addEventListener("input", () => { rows[name].typed = true; });
  }
  const row = rows[name];
  const job = info.job;
  const running = Boolean(job && job.running);

  let state = "login";
  let badge = "로그인이 필요합니다";
  let line = info.login.text;
  if (!info.found) {
    state = "missing";
    badge = "설치가 필요합니다";
    line = "이 컴퓨터에서 프로그램을 찾지 못했습니다. 설치 명령을 다시 실행하면 설치할 수 있습니다. 이미 설치했다면 「자세히」에서 위치를 지정해 주십시오.";
  } else if (!info.runs) {
    state = "broken";
    badge = "실행하지 못했습니다";
  } else if (info.login.usable) {
    state = "ok";
    badge = "준비되었습니다";
    if (info.login.plan) line += ` (요금제: ${info.login.plan})`;
  } else if (running) {
    state = "running";
    badge = "로그인하는 중입니다";
    line = "로그인을 기다리고 있습니다.";
  } else if (job && (job.state === "failed" || job.state === "timeout")) {
    line = "로그인이 끝나지 않았습니다. 다시 시도해 주십시오.";
  }

  row.root.dataset.state = state;
  row.badge.dataset.state = state;
  row.badge.textContent = badge;
  row.label.textContent = info.label;
  row.account.textContent = info.account;
  row.line.textContent = line;

  row.loginBtn.hidden = !(info.found && info.runs && !info.login.usable && !running);
  row.cancelBtn.hidden = !running;
  row.note.hidden = !running;
  if (running) {
    row.urlLine.hidden = !job.url;
    if (job.url) row.link.href = job.url;
    row.codeBox.hidden = !(name === "claude" || job.wants_code);
  }
  row.where.textContent = info.path || "찾지 못했습니다";
  row.ver.textContent = info.version || "확인하지 못했습니다";
  if (!row.typed && document.activeElement !== row.pathInput) row.pathInput.value = info.manual || "";
  const printed = job && job.lines && job.lines.length ? job.lines.join("\n") : "";
  row.lines.hidden = !printed;
  row.lines.textContent = printed;
}

// A study that stopped on a login offers that program's login right where it
// says so: the same login the 준비 card starts, without sending anyone there.
let lastStudy = null;

function drawStopLogin() {
  const box = document.getElementById("stop-login");
  const study = lastStudy;
  const tool = study && study.status === "stopped" && study.login ? study.login.tool : "";
  const info = tool && lastStatus ? lastStatus.tools[tool] : null;
  box.hidden = !info;
  if (!info) return;
  const job = info.job;
  const running = Boolean(job && job.running);
  const ready = info.login.usable;
  const line = document.getElementById("stop-login-line");
  document.getElementById("stop-login-button").hidden = running || ready;
  line.hidden = !(running || ready);
  line.textContent = ready ? "로그인되었습니다. 「연구 시작」으로 연구를 다시 시작해 주십시오."
                           : "브라우저에서 로그인을 마치면 자동으로 확인합니다.";
  document.getElementById("stop-login-url").hidden = !(running && job.url);
  if (running && job.url) document.getElementById("stop-login-link").href = job.url;
  document.getElementById("stop-login-code").hidden = !(running && (tool === "claude" || job.wants_code));
}

function stopLoginTool() {
  return lastStudy && lastStudy.login ? lastStudy.login.tool : "";
}

async function stopLoginAct(fn) {
  const error = document.getElementById("stop-login-error");
  error.hidden = true;
  try {
    await fn();
    await refresh();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
}

document.getElementById("stop-login-button").addEventListener("click", () =>
  stopLoginAct(() => post("/api/login", { tool: stopLoginTool() })));
document.getElementById("stop-login-code-send").addEventListener("click", () => stopLoginAct(async () => {
  const input = document.getElementById("stop-login-code-input");
  await post("/api/login/code", { tool: stopLoginTool(), code: input.value });
  input.value = "";
}));

function draw(status) {
  token = status.token;
  lastStatus = status;
  drawStopLogin();
  drawSettings(status);
  drawStudyForm(status);
  document.getElementById("version-line").textContent = `버전 ${status.version}`;
  const badge = document.getElementById("ready-badge");
  badge.dataset.state = status.ready ? "ok" : "login";
  badge.textContent = status.ready ? "준비되었습니다" : "준비가 필요합니다";
  for (const name of TOOL_ORDER) if (status.tools[name]) drawTool(name, status.tools[name]);
  document.getElementById("idle-minutes").textContent = String(status.idle_minutes);
  document.getElementById("path-home").textContent = status.home;
  document.getElementById("path-icons").textContent = status.icons.length ? status.icons.join("\n") : "설치할 때 만든 아이콘";
  document.getElementById("path-studies").textContent = status.studies;
  document.getElementById("path-logs").textContent = status.logs;
}

function showGone(title, text) {
  document.getElementById("main").hidden = true;
  document.getElementById("shutdown").hidden = true;
  document.getElementById("gone-title").textContent = title;
  document.getElementById("gone-text").textContent = text;
  document.getElementById("gone").hidden = false;
}

function showMain() {
  document.getElementById("gone").hidden = true;
  document.getElementById("main").hidden = false;
  document.getElementById("shutdown").hidden = false;
}

async function refresh() {
  if (stopped) return;
  try {
    const reply = await fetch("/api/status", { cache: "no-store" });
    if (!reply.ok) throw new Error("status");
    const status = await reply.json();
    if (misses >= 2) showMain();
    misses = 0;
    draw(status);
  } catch (_) {
    misses += 1;
    if (misses >= 2) showGone("앱이 꺼져 있습니다", "아이콘을 눌러 다시 켜 주십시오. 다시 켜지면 이 창이 이어서 사용됩니다.");
  }
}

document.getElementById("shutdown").addEventListener("click", async () => {
  const button = document.getElementById("shutdown");
  button.disabled = true;
  try {
    await post("/api/shutdown", {});
    stopped = true;
    showGone("앱을 껐습니다", "이 창은 닫으셔도 됩니다. 다시 켜려면 아이콘을 눌러 주십시오.");
  } catch (_) {
    button.disabled = false;
  }
});

refresh();
setInterval(refresh, POLL_MS);
studyLoop();

// ---- AI 설정 ------------------------------------------------------------------

let lastStatus = null;
let settingsDirty = false;
const EFFORT_LABELS = { "": "계정 기본값" };

function drawSettings(status) {
  const ai = status.ai;
  const effort = document.getElementById("claude-effort");
  if (!effort.options.length) {
    for (const value of ai.efforts) effort.append(el("option", { value, text: EFFORT_LABELS[value] || value }));
  }
  if (!settingsDirty) {
    document.getElementById("ai-use").value = ai.use;
    document.getElementById("codex-model").value = ai.codex_model;
    document.getElementById("claude-model").value = ai.claude_model;
    effort.value = ai.claude_effort;
  }
  const now = document.getElementById("ai-now");
  now.textContent = ai.study_tool
    ? `새 연구는 ${ai.study_tool_label} 로 진행합니다.`
    : ai.why_not;
  now.dataset.state = ai.study_tool ? "ok" : "login";
}

for (const id of ["ai-use", "codex-model", "claude-model", "claude-effort"]) {
  document.getElementById(id).addEventListener("input", () => {
    settingsDirty = true;
    document.getElementById("ai-saved").hidden = true;
  });
}

document.getElementById("ai-save").addEventListener("click", async () => {
  const error = document.getElementById("ai-error");
  error.hidden = true;
  try {
    await post("/api/ai-settings", {
      use: document.getElementById("ai-use").value,
      codex_model: document.getElementById("codex-model").value,
      claude_model: document.getElementById("claude-model").value,
      claude_effort: document.getElementById("claude-effort").value,
    });
    settingsDirty = false;
    document.getElementById("ai-saved").hidden = false;
    await refresh();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
});

// ---- 연구: 질문 칸 ----------------------------------------------------------------

let examplesDrawn = false;

function drawStudyForm(status) {
  document.getElementById("fake-banner").hidden = !status.fake;
  const box = document.getElementById("examples");
  if (!examplesDrawn && status.examples.length) {
    examplesDrawn = true;
    status.examples.forEach((example, i) => {
      const button = el("button", { type: "button", class: "chip", "data-testid": `example-${i + 1}`,
                                    title: example.question, text: `${i + 1}. ${example.title}` });
      button.addEventListener("click", () => {
        const question = document.getElementById("question");
        question.value = example.question;
        question.focus();
      });
      box.append(button);
    });
  }
  document.getElementById("guard-note").textContent = status.guard.note;
  document.getElementById("guard-details").textContent = status.guard.details;
  const windows = document.getElementById("windows-note");
  windows.textContent = status.guard.windows;
  windows.hidden = !status.guard.windows;
  const limits = status.limits;
  document.getElementById("limits-line").textContent =
    `연구 하나에 AI 호출은 ${limits.calls}회까지, 코드 실행은 실패 ${limits.failures}번(처음 한 번과 고쳐서 다시 ` +
    `${limits.failures - 1}번)까지, 스크립트 한 번은 ${limits.script_s}초까지, 연구 하나는 ${Math.round(limits.study_s / 60)}분까지입니다. ` +
    "결과 검토 뒤 선택을 기다리는 시간은 세지 않습니다.";
}

document.getElementById("start").addEventListener("click", async () => {
  const button = document.getElementById("start");
  const error = document.getElementById("start-error");
  error.hidden = true;
  button.disabled = true;
  try {
    const reply = await post("/api/study/start", { question: document.getElementById("question").value });
    currentId = reply.id;
    openSent.clear();
    await refreshStudy();
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  } finally {
    button.disabled = Boolean(currentStudy && currentStudy.status === "running");
  }
});

// ---- 연구: 진행 ------------------------------------------------------------------

const STAGES = [
  ["design", "설계"],
  ["code", "분석 코드"],
  ["review", "결과 검토"],
  ["summary", "정리"],
];
const STAGE_BADGE = { waiting: "기다립니다", running: "진행 중입니다", done: "끝났습니다", stopped: "멈췄습니다" };
const STAGE_BADGE_STATE = { waiting: "later", running: "running", done: "ok", stopped: "missing" };
const RUN_OUTCOME = { ok: "성공", failed: "실패", timed_out: "시간 초과", syntax: "문법 오류", refused: "실행하지 않음" };
const CHECK_ITEM = { leakage: "누출", split: "나눔", events: "사건 수", baseline: "기준 모델", confounding: "교란",
                     overclaim: "과한 주장" };
const CHECK_STATUS = { ok: "문제 없음", problem: "문제", unknown: "알 수 없음" };
const CHECK_STATE = { ok: "ok", problem: "missing", unknown: "later" };
const SUMMARY_PARTS = [["background", "배경"], ["methods", "방법"], ["results", "결과"],
                       ["limitations", "한계"], ["conclusion", "결론"]];

let currentId = null;
let currentStudy = null;
const cards = {};
const drawn = {};
const openSent = new Map();

function seconds(value) {
  const total = Math.max(0, Math.round(value));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m ? `${m}분 ${s}초` : `${s}초`;
}

function buildStages() {
  const holder = document.getElementById("stages");
  STAGES.forEach(([key, name], i) => {
    const badge = el("span", { class: "badge", "data-testid": `stage-badge-${key}` });
    const meta = el("p", { class: "note-line", "data-testid": `stage-meta-${key}` });
    const notice = el("p", { class: "warn-line", hidden: true });
    const body = el("div", { class: "stage-body", "data-testid": `stage-body-${key}` });
    const list = el("div", { class: "sent-list" });
    const sent = el("details", { class: "inner sent", "data-testid": `sent-${key}` }, [
      el("summary", { text: "AI 에게 보낸 것 보기" }), list,
    ]);
    sent.addEventListener("toggle", () => { if (sent.open) loadSent(key); });
    const card = el("section", { class: "card stage", "data-testid": `stage-${key}` }, [
      el("div", { class: "card-head" }, [el("h3", { text: `${i + 1}. ${name}` }), badge]),
      meta, notice, body, sent,
    ]);
    holder.append(card);
    cards[key] = { card, badge, meta, notice, body, sent, list };
    if (key === "review") holder.append(buildGate());
  });
}

function buildGate() {
  const text = el("div", { class: "gate-text", "data-testid": "gate-review" });
  const writeUp = el("button", { type: "button", class: "btn", text: "그대로 정리", "data-testid": "gate-write-up" });
  const revise = el("button", { type: "button", class: "btn quiet", text: "방법을 바꿔 다시", "data-testid": "gate-revise" });
  const error = el("p", { class: "error", role: "alert", hidden: true });
  const why = el("p", { class: "note-line", "data-testid": "gate-revise-why", hidden: true });
  const reviseNote = el("p", { class: "note-line", text: "「방법을 바꿔 다시」를 고르면 검토가 지적한 것을 설계 단계에 함께 보냅니다." });
  const card = el("section", { class: "card gate", "data-testid": "gate-card", hidden: true }, [
    el("div", { class: "card-head" }, [el("h3", { text: "다음 단계 고르기" }),
                                       el("span", { class: "badge", "data-state": "login", text: "선택을 기다립니다" })]),
    el("p", { class: "lead", text: "결과 검토를 읽고, 이대로 정리할지 방법을 바꿔 설계부터 다시 할지 고릅니다." }),
    text,
    el("div", { class: "row" }, [writeUp, revise]),
    why,
    reviseNote,
    error,
  ]);
  const choose = (choice) => async () => {
    error.hidden = true;
    writeUp.disabled = revise.disabled = true;
    try {
      await post("/api/study/decide", { id: currentId, choice });
      if (choice === "revise") openSent.clear();
      await refreshStudy();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      writeUp.disabled = revise.disabled = false;
    }
  };
  writeUp.addEventListener("click", choose("write_up"));
  revise.addEventListener("click", choose("revise"));
  cards.gate = { card, text, revise, why, reviseNote };
  return card;
}

const loadingSent = new Set();

async function loadSent(key) {
  const record = currentStudy && currentStudy.stages[key];
  if (!record || loadingSent.has(key)) return;
  const have = openSent.get(key);
  if (have && have.join() === record.calls.join()) return;
  loadingSent.add(key);
  try {
    await fillSent(key, record);
  } finally {
    loadingSent.delete(key);
  }
}

async function fillSent(key, record) {
  const box = cards[key].list;
  box.replaceChildren();
  if (!record.calls.length) {
    box.append(el("p", { class: "note-line", text: "아직 이 단계에서 AI 를 부르지 않았습니다." }));
    openSent.set(key, []);
    return;
  }
  for (const n of record.calls) {
    try {
      const reply = await fetch(`/api/study/call?id=${encodeURIComponent(currentId)}&n=${n}`, { cache: "no-store" });
      if (!reply.ok) throw new Error();
      const call = await reply.json();
      box.append(el("p", { class: "sent-head", text: `${n}번째 호출 · 시도 ${call.attempt}` }),
                 el("pre", { class: "prompt", "data-testid": `prompt-${key}-${n}`, text: call.prompt }));
    } catch (_) {
      box.append(el("p", { class: "error", text: `${n}번째 호출의 기록을 읽지 못했습니다.` }));
    }
  }
  openSent.set(key, [...record.calls]);
}

function definitionList(rows) {
  const list = el("dl", { class: "facts wide" });
  for (const [label, value] of rows) {
    if (value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length)) continue;
    const dd = el("dd");
    if (Array.isArray(value)) dd.append(el("ul", {}, value.map((item) => el("li", { text: String(item) }))));
    else dd.textContent = String(value);
    list.append(el("dt", { text: label }), dd);
  }
  return list;
}

function drawDesign(body, design) {
  const rows = [["질문", design.question]];
  if (!design.feasible) rows.push(["이 자료로 답할 수 있는 가까운 질문", design.closer_question]);
  rows.push(["결과 변수", design.outcome], ["비교", design.comparison], ["노출 · 예측 변수", design.exposures.join(", ")],
            ["보정 변수", design.covariates.length ? design.covariates.join(", ") : "없음"],
            ["대상", design.population], ["방법", design.method], ["성공 기준", design.success_criteria],
            ["주의할 점", design.cautions]);
  body.append(definitionList(rows));
}

function drawRun(run, isLast, study) {
  const head = el("p", { class: "run-head", "data-testid": `run-${run.n}` },
                  [el("span", { class: "badge", "data-state": run.outcome === "ok" ? "ok" : "missing",
                                text: RUN_OUTCOME[run.outcome] || run.outcome }),
                   el("span", { text: ` 실행 ${run.n} · ${run.seconds}초${run.script ? ` · ${run.script}` : ""}` })]);
  const parts = [head];
  if (run.message) parts.push(el("p", { class: "warn-line", text: run.message }));
  if (run.error && run.error.length) {
    parts.push(el("p", { class: "note-line", text: "실패한 까닭 (AI 에게 돌려준 두 줄)" }),
               el("pre", { class: "lines", "data-testid": `run-error-${run.n}`, text: run.error.join("\n") }));
  }
  if (run.metrics && run.metrics.length) {
    const table = el("table", { class: "metrics", "data-testid": `metrics-${run.n}` }, [
      el("thead", {}, [el("tr", {}, [el("th", { text: "이름" }), el("th", { text: "값" }), el("th", { text: "설명(label)" })])]),
      el("tbody", {}, run.metrics.map((m) => el("tr", {}, [
        el("td", { class: "mono", text: m.name }), el("td", { class: "mono", text: String(m.value) }),
        el("td", { text: m.label || "" })]))),
    ]);
    parts.push(table);
  }
  if (isLast && run.figures && run.figures.length) {
    const figures = el("div", { class: "figures" });
    for (const name of run.figures) {
      figures.append(el("figure", {}, [
        el("img", { src: `/api/study/figure?id=${encodeURIComponent(study.id)}&name=${encodeURIComponent(name)}`,
                    alt: name, "data-testid": `figure-${name}` }),
        el("figcaption", { class: "mono", text: name })]));
    }
    parts.push(figures);
  }
  return el("div", { class: "run" }, parts);
}

function drawCode(body, record, study) {
  const reply = record.reply;
  if (reply) {
    body.append(el("p", { text: reply.explanation }),
                el("p", { class: "note-line", text: "AI 가 쓴 코드" }),
                el("pre", { class: "code", "data-testid": "script", text: reply.script }));
  }
  record.runs.forEach((run, i) => body.append(drawRun(run, i === record.runs.length - 1, study)));
}

function reviewParts(review) {
  const parts = [el("p", { text: review.summary })];
  const list = el("ul", { class: "checks" });
  for (const check of review.checks) {
    list.append(el("li", { "data-testid": `check-${check.item}` }, [
      el("span", { class: "badge", "data-state": CHECK_STATE[check.status] || "later",
                   text: CHECK_STATUS[check.status] || check.status }),
      el("strong", { text: ` ${CHECK_ITEM[check.item] || check.item}` }),
      el("span", { text: ` — ${check.note}` })]));
  }
  parts.push(list);
  const advice = review.recommendation === "revise" ? "AI 의 권고: 방법을 바꾸기를 권합니다." : "AI 의 권고: 그대로 정리해도 됩니다.";
  parts.push(el("p", { class: "advice", "data-testid": "review-advice", text: advice }));
  if (review.revise_note) parts.push(el("p", { class: "note-line", text: `바꿀 것: ${review.revise_note}` }));
  return parts;
}

function drawSummary(body, record) {
  const reply = record.reply;
  body.append(el("h4", { text: reply.title }));
  for (const [key, label] of SUMMARY_PARTS) {
    body.append(el("p", { class: "part" }, [el("strong", { text: `${label} ` }), el("span", { text: reply[key] })]));
  }
  const missing = el("div", { class: "missing", "data-testid": "missing-numbers" });
  if (record.missing_numbers.length) {
    missing.append(el("p", { class: "warn-line", text: `찾지 못한 숫자 ${record.missing_numbers.length}개 — 정리 글에 있지만 저장된 숫자에는 없습니다. 맞는 숫자인지 직접 확인해 주십시오.` }),
                   el("ul", {}, record.missing_numbers.map((item) => el("li", { "data-testid": "missing-number" }, [
                     el("strong", { class: "mono", text: item.number }),
                     el("span", { text: ` — ${item.sentence}` })]))));
  } else {
    missing.append(el("p", { class: "ok-line", text: "정리 글의 숫자는 모두 저장된 숫자에서 찾았습니다." }));
  }
  body.append(missing);
}

function drawStage(key, study) {
  const record = study.stages[key];
  const card = cards[key];
  card.card.dataset.state = record.state;
  card.badge.dataset.state = STAGE_BADGE_STATE[record.state] || "later";
  card.badge.textContent = STAGE_BADGE[record.state] || record.state;
  let spent = record.seconds;
  if (record.state === "running" && record.started_at) spent += study.now - record.started_at;
  const meta = [];
  if (record.state !== "waiting") meta.push(`걸린 시간 ${seconds(spent)}`);
  if (record.calls.length) meta.push(`AI 호출 ${record.calls.join("·")}번째 (이 연구 ${study.limits.calls}회 중)`);
  card.meta.textContent = meta.join(" · ") || "앞 단계가 끝나면 시작합니다.";
  card.notice.textContent = record.notice || "";
  card.notice.hidden = !record.notice;
  const key2 = JSON.stringify([record.reply, record.runs, record.missing_numbers]);
  if (drawn[key] !== key2) {
    drawn[key] = key2;
    card.body.replaceChildren();
    if (key === "design" && record.reply) drawDesign(card.body, record.reply);
    if (key === "code") drawCode(card.body, record, study);
    if (key === "review" && record.reply) card.body.append(...reviewParts(record.reply));
    if (key === "summary" && record.reply) drawSummary(card.body, record);
  }
  if (card.sent.open) loadSent(key);
}

function drawStudy(study) {
  currentStudy = study;
  document.getElementById("progress").hidden = false;
  if (!cards.design) buildStages();
  const running = study.status === "running";
  document.getElementById("start").disabled = running;
  const badge = document.getElementById("study-badge");
  const states = { running: ["running", "진행 중입니다"], gate: ["login", "선택을 기다립니다"],
                   done: ["ok", "끝났습니다"], stopped: ["missing", "멈췄습니다"] };
  [badge.dataset.state, badge.textContent] = states[study.status] || ["later", "시작 전입니다"];
  document.getElementById("study-question").textContent = study.question;
  const round = document.getElementById("round-badge");
  round.hidden = study.round < 2;
  round.textContent = `${study.round}번째 설계`;
  const names = Object.fromEntries(STAGES);
  const lines = {
    running: `진행 중입니다 — 지금 단계: ${names[study.stage] || ""}`,
    gate: "결과 검토가 끝났습니다. 아래에서 다음 단계를 골라 주십시오.",
    done: "연구를 마쳤습니다.",
    stopped: "연구가 멈췄습니다.",
  };
  const status = document.getElementById("study-status");
  status.textContent = lines[study.status] || "";
  status.dataset.status = study.status;
  const stopped = document.getElementById("study-stopped");
  stopped.textContent = study.stopped || "";
  stopped.hidden = !study.stopped;
  stopped.dataset.limit = study.limit || "";
  lastStudy = study;
  drawStopLogin();
  const detail = document.getElementById("study-detail");
  detail.textContent = study.detail || "";
  detail.hidden = !study.detail;
  let worked = study.worked_s;
  if (running && study.running_since) worked += study.now - study.running_since;
  document.getElementById("study-counters").textContent =
    `AI 호출 ${study.calls_used} / ${study.limits.calls}회 · 코드 실행 실패 ${study.failures} / ${study.limits.failures}번 · ` +
    `연구 시간 ${seconds(worked)} / ${Math.round(study.limits.study_s / 60)}분`;
  document.getElementById("study-path").textContent = study.folder;
  for (const [key] of STAGES) drawStage(key, study);
  const gate = cards.gate;
  gate.card.hidden = study.status !== "gate";
  // Offered only when the calls left can carry a new round to its write-up.
  const offer = study.revise || { allowed: true, why: "" };
  gate.revise.hidden = !offer.allowed;
  gate.reviseNote.hidden = !offer.allowed;
  gate.why.textContent = offer.why || "";
  gate.why.hidden = offer.allowed;
  if (study.status === "gate" && study.stages.review.reply) {
    const review = JSON.stringify(study.stages.review.reply);
    if (gate.drawn !== review) {
      gate.drawn = review;
      gate.text.replaceChildren(...reviewParts(study.stages.review.reply));
    }
  }
}

document.getElementById("open-folder").addEventListener("click", async () => {
  const error = document.getElementById("open-error");
  error.hidden = true;
  try {
    await post("/api/study/open", { id: currentId });
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
  }
});

async function refreshStudy() {
  if (stopped) return;
  try {
    const query = currentId ? `?id=${encodeURIComponent(currentId)}` : "";
    const reply = await fetch(`/api/study${query}`, { cache: "no-store" });
    if (!reply.ok) return;
    const { study } = await reply.json();
    if (!study) return;
    currentId = study.id;
    drawStudy(study);
  } catch (_) {
    /* the status poll says when the app is gone */
  }
}

async function studyLoop() {
  await refreshStudy();
  const running = currentStudy && currentStudy.status === "running";
  setTimeout(studyLoop, running ? STUDY_POLL_MS : POLL_MS);
}
