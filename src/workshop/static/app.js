// The whole page: ask the local server how things are every few seconds, and
// draw it. No build step and no library -- this file is served as it is.
"use strict";

const POLL_MS = 3000;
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

function draw(status) {
  token = status.token;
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
