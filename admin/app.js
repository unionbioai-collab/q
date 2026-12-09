// 인쇄물 QR 관리 페이지
// - 로그인: accounts.json의 암호화된 토큰을 비밀번호로 풀어 메모리에만 둔다(새로고침·로그아웃·30분 미사용 시 사라짐)
// - 목록: GitHub API로 저장소의 data/links/*.json을 직접 읽는다(배포를 기다리지 않음)
// - 발급·변경: 기존 GitHub Actions 워크플로를 실행하고 진행 상황을 따라간다
// 화면에 넣는 값은 모두 textContent로 넣어 HTML로 해석되지 않게 한다.

import { GitHub, AuthError, ApiError } from "./github.js";
import { InputError, normalizeDestination, normalizeName, rejectSelfLoop } from "./validate.js";
import { LoginError, unlock } from "./vault.js";

if (window.top !== window.self) {
  // 다른 사이트가 이 페이지를 틀(iframe) 안에 넣어 로그인을 가로채지 못하게 화면을 계속 숨긴다.
  throw new Error("framed");
}
document.documentElement.classList.remove("boot");

const IDLE_MS = 30 * 60 * 1000;
const $ = (id) => document.getElementById(id);
let config = null;
let session = null; // { id, gh, tokenExpires }
let entries = [];
let idleTimer = null;
let sessionNo = 0;

// ---- 작은 도구 ---------------------------------------------------------------------------

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "href") {
      if (/^https?:\/\//i.test(v)) node.setAttribute("href", v);
    } else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined) node.append(c);
  return node;
}

function extLink(url, text) {
  return el("a", { href: url, text: text ?? url, target: "_blank", rel: "noopener noreferrer" });
}

function show(id, visible) {
  $(id).hidden = !visible;
}

function setMsg(id, text, kind = "") {
  const node = $(id);
  node.textContent = text || "";
  node.className = `msg ${kind}`.trim();
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function kst(iso) {
  return String(iso || "").slice(0, 16).replace("T", " ");
}

function randomId(n = 12) {
  const abc = "abcdefghijklmnopqrstuvwxyz0123456789";
  const bytes = crypto.getRandomValues(new Uint8Array(n));
  return Array.from(bytes, (b) => abc[b % abc.length]).join("");
}

function fileName(entry, ext) {
  const safe = entry.name.replace(/[\\/:*?"<>|\s]+/g, "_").slice(0, 40);
  return `QR_${entry.code}_${safe}.${ext}`;
}

function historyUrl(code) {
  return `${config.repoUrl}/commits/${config.branch}/data/links/${code}.json`;
}

function apiProblem(e) {
  if (e instanceof AuthError) {
    logout("GitHub 토큰이 만료됐거나 취소돼 로그아웃했습니다. 저장소 관리자에게 새 토큰 등록을 요청하세요.");
    return "토큰이 만료됐거나 취소됐습니다.";
  }
  if (e instanceof ApiError) {
    if (e.status === 0) return e.detail;
    if (e.status === 403 || e.status === 404) {
      return `이 계정의 토큰에 필요한 권한이 없습니다(HTTP ${e.status}). 저장소 관리자에게 토큰 권한(Actions 읽기·쓰기, Contents 읽기)을 확인해 달라고 하세요.`;
    }
    if (e.status === 422) return `GitHub가 요청을 거절했습니다: ${e.detail}`;
    return `GitHub 오류(HTTP ${e.status}) ${e.detail || ""}. 잠시 후 다시 시도하세요.`;
  }
  return `예상하지 못한 오류: ${e && e.message ? e.message : e}`;
}

async function fetchJson(path) {
  let lastError;
  for (let i = 0; i < 3; i++) {
    try {
      const res = await fetch(path, { cache: "no-store" });
      if (res.ok) return await res.json();
      lastError = new Error(`${path} HTTP ${res.status}`);
      if (res.status === 404) break;
    } catch (e) {
      lastError = e; // 연결이 잠깐 끊긴 경우 다시 시도
    }
    await sleep(700 * (i + 1));
  }
  throw lastError;
}

// ---- 로그인·세션 -------------------------------------------------------------------------

async function onLogin(ev) {
  ev.preventDefault();
  setMsg("login-msg", "");
  const btn = $("login-btn");
  btn.disabled = true;
  btn.textContent = "확인 중…";
  try {
    let file;
    try {
      file = await fetchJson("accounts.json");
    } catch {
      setMsg("login-msg", "계정 정보를 불러오지 못했습니다. 인터넷 연결을 확인하고 새로고침한 뒤 다시 시도하세요.", "error");
      return;
    }
    if (!file || !file.accounts || !Object.keys(file.accounts).length) {
      setMsg("login-msg", "아직 관리 페이지 계정이 없습니다. 저장소 관리자에게 계정을 요청하세요.", "error");
      return;
    }
    const { id, token, tokenExpires } = await unlock(file, $("login-id").value, $("login-pw").value);
    const gh = new GitHub({ apiBase: config.apiBase, repo: config.repo, branch: config.branch, token });
    await gh.repoInfo();
    $("login-pw").value = "";
    session = { id, gh, tokenExpires };
    sessionNo += 1;
    enterApp();
  } catch (e) {
    if (e instanceof LoginError) setMsg("login-msg", "아이디 또는 비밀번호가 맞지 않습니다.", "error");
    else if (e instanceof AuthError) {
      setMsg("login-msg", "이 계정의 GitHub 토큰이 만료됐거나 취소됐습니다. 저장소 관리자에게 새 토큰 등록을 요청하세요.", "error");
    } else setMsg("login-msg", apiProblem(e), "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "로그인";
  }
}

function enterApp() {
  show("login-view", false);
  show("app-view", true);
  show("who", true);
  $("who-id").textContent = session.id;
  const warn = $("token-warn");
  warn.hidden = true;
  if (session.tokenExpires) {
    const days = Math.ceil((new Date(`${session.tokenExpires}T00:00:00+09:00`) - Date.now()) / 86400000);
    if (days <= 30) {
      warn.textContent = `이 계정의 GitHub 토큰이 ${session.tokenExpires}에 만료됩니다(${days >= 0 ? `${days}일 남음` : "만료됨"}). 저장소 관리자에게 새 토큰 등록을 요청하세요.`;
      warn.hidden = false;
    }
  }
  resetIdle();
  refreshList();
  $("c-name").focus();
}

function logout(reason) {
  session = null;
  sessionNo += 1;
  entries = [];
  clearTimeout(idleTimer);
  $("list").replaceChildren();
  $("job-list").replaceChildren();
  $("create-form").reset(); // 공용 PC에서 다음 사람에게 입력값이 남지 않게
  $("search").value = "";
  setMsg("create-msg", "");
  setMsg("list-msg", "");
  show("jobs", false);
  show("app-view", false);
  show("who", false);
  show("login-view", true);
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  setMsg("login-msg", reason || "", reason ? "info" : "");
}

function resetIdle() {
  clearTimeout(idleTimer);
  if (session) idleTimer = setTimeout(() => logout("30분 동안 사용하지 않아 로그아웃했습니다."), IDLE_MS);
}

// ---- 목록 ---------------------------------------------------------------------------------

async function refreshList() {
  if (!session) return;
  const mine = sessionNo;
  setMsg("list-msg", "목록을 불러오는 중…", "info");
  try {
    const list = await session.gh.listLinks();
    if (mine !== sessionNo) return;
    entries = list.sort((a, b) => (b.created_at || "").localeCompare(a.created_at || "") || a.code.localeCompare(b.code));
    setMsg("list-msg", "");
    render();
  } catch (e) {
    if (mine === sessionNo) setMsg("list-msg", `목록을 불러오지 못했습니다. ${apiProblem(e)}`, "error");
  }
}

function render() {
  const q = $("search").value.trim().toLowerCase();
  const shown = q
    ? entries.filter((e) => [e.name, e.code, e.destination, e.short_url].some((v) => String(v).toLowerCase().includes(q)))
    : entries;
  $("count").textContent = q ? `${shown.length} / ${entries.length}개` : `${entries.length}개`;
  const list = $("list");
  list.replaceChildren(...shown.map(card));
  if (!entries.length) setMsg("list-msg", "아직 발급한 QR이 없습니다. 위에서 새 QR을 발급하세요.", "info");
  else if (!shown.length) setMsg("list-msg", "검색 결과가 없습니다.", "info");
  else if ($("list-msg").classList.contains("info")) setMsg("list-msg", "");
}

function card(e) {
  const svg = `${e.short_url}qr-${e.code}.svg`;
  const png = `${e.short_url}qr-${e.code}.png`;
  const thumb = el("img", { class: "thumb", src: svg, alt: "", width: 72, height: 72, loading: "lazy" });
  thumb.addEventListener("error", () => thumb.classList.add("missing"));
  const copy = el("button", { type: "button", class: "mini", text: "복사" });
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(e.short_url);
      copy.textContent = "복사됨";
    } catch {
      copy.textContent = "복사 실패";
    }
    setTimeout(() => (copy.textContent = "복사"), 1500);
  });
  return el(
    "li",
    { class: "qr" },
    thumb,
    el(
      "div",
      { class: "qr-body" },
      el("h3", { text: e.name }),
      el("p", { class: "meta" }, "코드 ", el("code", { text: e.code }), ` · 최종 변경 ${kst(e.updated_at)}`),
      el("p", { class: "kv" }, el("span", { class: "k", text: "단축주소" }), extLink(e.short_url), copy),
      el("p", { class: "kv" }, el("span", { class: "k", text: "현재 목적지" }), extLink(e.destination)),
      el(
        "div",
        { class: "actions" },
        el("a", { class: "btn", href: svg, download: fileName(e, "svg"), text: "SVG 받기", title: "브로셔·패널 편집용" }),
        el("a", { class: "btn", href: png, download: fileName(e, "png"), text: "PNG 받기", title: "문서용" }),
        el("button", { type: "button", class: "btn", text: "목적지 변경", onclick: () => openEdit(e) }),
        el("a", { class: "btn ghost", href: historyUrl(e.code), target: "_blank", rel: "noopener noreferrer", text: "변경 이력" }),
      ),
    ),
  );
}

// ---- 발급·변경 -----------------------------------------------------------------------------

async function onCreate(ev) {
  ev.preventDefault();
  let name;
  let destination;
  try {
    name = normalizeName($("c-name").value);
    destination = normalizeDestination($("c-dest").value);
    rejectSelfLoop(destination, config.siteUrl);
  } catch (e) {
    if (e instanceof InputError) return setMsg("create-msg", e.message, "error");
    throw e;
  }
  const btn = $("create-btn");
  btn.disabled = true;
  try {
    await startJob({ kind: "create", workflow: config.workflows.create, inputs: { name, destination }, label: `새 QR 발급 · ${name}` });
    $("create-form").reset();
    const same = entries.filter((x) => x.destination === destination).map((x) => x.code);
    setMsg(
      "create-msg",
      "발급을 요청했습니다. 아래 '진행 중인 작업'에서 결과를 확인하세요." +
        (same.length ? ` (같은 목적지를 여는 QR ${same.join(", ")}이 이미 있지만 인쇄물별로 새 코드를 발급합니다.)` : ""),
      "ok",
    );
  } catch (e) {
    setMsg("create-msg", apiProblem(e), "error");
  } finally {
    btn.disabled = false;
  }
}

let editing = null;

function openEdit(entry) {
  editing = entry;
  $("e-name").textContent = entry.name;
  $("e-code").textContent = entry.code;
  const cur = $("e-current");
  cur.replaceChildren(extLink(entry.destination));
  $("e-dest").value = "";
  setMsg("edit-msg", "");
  $("edit-dialog").showModal();
  $("e-dest").focus();
}

async function onEdit(ev) {
  ev.preventDefault();
  if (!editing) return;
  let destination;
  try {
    destination = normalizeDestination($("e-dest").value);
    rejectSelfLoop(destination, config.siteUrl);
  } catch (e) {
    if (e instanceof InputError) return setMsg("edit-msg", e.message, "error");
    throw e;
  }
  if (destination === editing.destination) return setMsg("edit-msg", "지금과 같은 목적지입니다.", "error");
  const btn = $("e-submit");
  btn.disabled = true;
  try {
    await startJob({
      kind: "update",
      workflow: config.workflows.update,
      inputs: { code: editing.code, destination },
      label: `목적지 변경 · ${editing.name} (${editing.code})`,
      code: editing.code,
    });
    $("edit-dialog").close();
  } catch (e) {
    setMsg("edit-msg", apiProblem(e), "error");
  } finally {
    btn.disabled = false;
  }
}

// ---- 실행 추적 -----------------------------------------------------------------------------

async function startJob(job) {
  const marker = `${session.id}/${randomId()}`;
  const gh = session.gh;
  try {
    await gh.dispatch(job.workflow, { ...job.inputs, admin_request: marker });
  } catch (e) {
    // 응답만 못 받고 요청은 GitHub에 닿았을 수 있다. 다시 보내면 두 번 실행되므로, 실행이 생겼는지 먼저 확인한다.
    if (!(e instanceof ApiError && e.status === 0)) throw e;
    let reached = null;
    for (let i = 0; i < 5 && !reached; i++) {
      await sleep(3000);
      reached = await gh.findRun(job.workflow, marker).catch(() => null);
    }
    if (!reached) throw e;
  }
  const status = el("p", { class: "status", text: "요청을 보냈습니다. 실행을 기다리는 중…" });
  const detail = el("div", { class: "detail" });
  const item = el("li", { class: "job running" }, el("h3", { text: job.label }), status, detail);
  show("jobs", true);
  $("job-list").prepend(item);
  track(job, marker, { item, status, detail }, session.gh, sessionNo);
}

function setJob(ui, text, state) {
  ui.status.textContent = text;
  if (state) ui.item.className = `job ${state}`;
}

async function track(job, marker, ui, gh, mine) {
  const alive = () => mine === sessionNo;
  try {
    let run = null;
    for (let i = 0; i < 40 && !run && alive(); i++) {
      await sleep(3000);
      run = await gh.findRun(job.workflow, marker).catch((e) => {
        if (e instanceof AuthError) throw e;
        return null; // 잠깐 끊긴 경우 다음 차례에 다시 찾는다
      });
    }
    if (!alive()) return;
    if (!run) {
      setJob(ui, "GitHub에서 실행을 아직 찾지 못했습니다. 잠시 뒤 저장소의 Actions 화면에서 확인하세요.", "warn");
      return;
    }
    ui.detail.replaceChildren(el("p", { class: "small" }, extLink(run.html_url, "GitHub에서 실행 기록 보기")));
    setJob(ui, "실행이 시작됐습니다…");
    const started = Date.now();
    let jobs = [];
    let misses = 0; // 연결이 잠깐 끊겨도 추적을 멈추지 않는다(연속 5번 실패하면 포기)
    while (alive() && Date.now() - started < 20 * 60 * 1000) {
      try {
        run = await gh.run(run.id);
        jobs = await gh.jobs(run.id);
        misses = 0;
      } catch (e) {
        if (e instanceof AuthError || ++misses >= 5) throw e;
        await sleep(4000);
        continue;
      }
      if (run.status === "completed") break;
      const apply = jobs.find((j) => !j.name.includes("배포"));
      if (!apply || apply.status !== "completed") setJob(ui, "1/2 저장 중… (보통 20~40초)");
      else if (apply.conclusion === "success") setJob(ui, "2/2 공개 사이트에 배포 중… (보통 30초~2분)");
      await sleep(4000);
    }
    if (!alive()) return;
    if (run.status !== "completed") {
      setJob(ui, "시간이 오래 걸리고 있습니다. GitHub 실행 기록에서 확인하세요.", "warn");
      return;
    }
    await finish(job, run, jobs, ui, gh);
  } catch (e) {
    if (alive()) setJob(ui, `진행 상황을 확인하지 못했습니다. ${apiProblem(e)}`, "warn");
  }
}

async function finish(job, run, jobs, ui, gh) {
  const apply = jobs.find((j) => !j.name.includes("배포"));
  const deploy = jobs.find((j) => j.name.includes("배포"));
  if (run.conclusion === "success") {
    await refreshList();
    if (job.kind === "create") {
      const e = entries.find((x) => x.created_run_id === run.id);
      setJob(ui, e ? `발급 완료 — 코드 ${e.code}` : "발급 완료", "done");
      if (e) ui.detail.prepend(resultBlock(e, "새 QR을 인쇄 전에 실물 크기로 출력해 휴대폰으로 스캔해 보세요."));
    } else {
      const e = entries.find((x) => x.code === job.code);
      setJob(ui, "변경 완료", "done");
      if (e) ui.detail.prepend(resultBlock(e, "이미 인쇄한 QR은 그대로 씁니다. 휴대폰에서는 최대 10분 정도 이전 목적지가 열릴 수 있습니다."));
    }
    return;
  }
  if (apply && apply.conclusion === "success") {
    await refreshList();
    setJob(ui, "저장은 끝났지만 공개 사이트 배포가 끝나지 않았습니다.", "warn");
    const redeploy = el("button", { type: "button", class: "btn", text: "사이트 다시 배포" });
    redeploy.addEventListener("click", () => requestRedeploy(redeploy));
    ui.detail.prepend(
      el(
        "p",
        {},
        deploy && deploy.conclusion === "cancelled"
          ? "더 새로운 배포가 이어서 진행되므로 보통 그대로 두면 됩니다. 몇 분 뒤에도 반영되지 않으면 "
          : "목록에는 이미 반영됐습니다. 공개 주소에 반영하려면 ",
        redeploy,
        "를 누르세요.",
      ),
    );
    return;
  }
  let reason = "";
  const failed = jobs.find((j) => j.conclusion === "failure") || apply;
  if (failed) {
    try {
      const notes = await gh.failureMessages(failed);
      const ours = notes.find((n) => n.title.endsWith("실패")) || notes[0];
      reason = ours ? ours.message : "";
    } catch {}
  }
  setJob(ui, run.conclusion === "cancelled" ? "실행이 취소됐습니다. 바뀐 것은 없습니다." : "실패 — 바뀐 것은 없습니다.", "fail");
  ui.detail.prepend(
    reason
      ? el("p", { class: "reason", text: reason })
      : el("p", { class: "small", text: "원인을 불러오지 못했습니다. 아래 'GitHub에서 실행 기록 보기'의 요약(Summary)에서 확인하세요." }),
  );
}

function resultBlock(e, note) {
  return el(
    "div",
    { class: "result" },
    el("p", {}, el("span", { class: "k", text: "단축주소" }), extLink(e.short_url)),
    el("p", {}, el("span", { class: "k", text: "현재 목적지" }), extLink(e.destination)),
    el(
      "p",
      { class: "actions" },
      el("a", { class: "btn", href: `${e.short_url}qr-${e.code}.svg`, download: fileName(e, "svg"), text: "SVG 받기" }),
      el("a", { class: "btn", href: `${e.short_url}qr-${e.code}.png`, download: fileName(e, "png"), text: "PNG 받기" }),
    ),
    el("p", { class: "small", text: note }),
  );
}

async function requestRedeploy(btn) {
  btn.disabled = true;
  try {
    await session.gh.dispatch(config.workflows.deploy, {});
    btn.textContent = "재배포 요청함";
  } catch (e) {
    btn.disabled = false;
    alert(apiProblem(e));
  }
}

// ---- 시작 ---------------------------------------------------------------------------------

async function boot() {
  try {
    config = await fetchJson("config.json");
  } catch {
    setMsg("login-msg", "관리 페이지 설정을 읽지 못했습니다. 잠시 후 새로고침하세요.", "error");
    $("login-btn").disabled = true;
    return;
  }
  $("repo-link").setAttribute("href", config.repoUrl);
  $("guide-link").setAttribute("href", config.guideUrl);
  $("login-form").addEventListener("submit", onLogin);
  $("logout").addEventListener("click", () => logout("로그아웃했습니다."));
  $("create-form").addEventListener("submit", onCreate);
  $("edit-form").addEventListener("submit", onEdit);
  $("e-cancel").addEventListener("click", () => $("edit-dialog").close());
  $("search").addEventListener("input", render);
  $("refresh").addEventListener("click", refreshList);
  for (const type of ["click", "keydown", "touchstart"]) document.addEventListener(type, resetIdle, { passive: true });
  $("login-id").focus();
}

boot();
