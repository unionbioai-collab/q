// 인쇄물 QR 관리 페이지
// - 로그인: accounts.json의 암호화된 토큰을 비밀번호로 풀어 메모리에만 둔다(새로고침·로그아웃·30분 미사용 시 사라짐)
// - 목록: GitHub API로 저장소의 data/links/*.json을 직접 읽는다(배포를 기다리지 않음)
// - 발급·변경: 기존 GitHub Actions 워크플로를 실행하고 진행 상황을 따라간다
// - 계정 관리(관리자): 하위 계정 추가·삭제·비밀번호 변경·토큰 교체. 브라우저에서 암호화까지 끝내고
//   암호문만 '관리 페이지 계정 저장' 워크플로로 보낸다.
// 화면에 넣는 값은 모두 textContent로 넣어 HTML로 해석되지 않게 한다.

import { GitHub, AuthError, ApiError, fetchPublicAccounts } from "./github.js";
import { InputError, checkMemberPassword, normalizeDestination, normalizeName, rejectSelfLoop } from "./validate.js";
import {
  LoginError,
  createAdminKey,
  generatePassword,
  newSalt,
  normalizeId,
  openAdminKey,
  openEscrow,
  passwordKey,
  resealToken,
  rewrapAdminKey,
  sealEscrow,
  sealToken,
  unlock,
} from "./vault.js";

if (window.top !== window.self) {
  // 다른 사이트가 이 페이지를 틀(iframe) 안에 넣어 로그인을 가로채지 못하게 화면을 계속 숨긴다.
  throw new Error("framed");
}
document.documentElement.classList.remove("boot");

const IDLE_MS = 30 * 60 * 1000;
const $ = (id) => document.getElementById(id);
let config = null;
let session = null; // { id, gh, tokenExpires, key, record, file, admin }
let acctFile = null; // 관리자 화면에서 본 최신 계정 파일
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
    // 저장소의 최신 계정 파일(방금 만든 계정도 바로 로그인). 안 되면 공개 사이트 사본.
    let file = await fetchPublicAccounts(config.apiBase, config.repo, config.branch);
    if (!file || !file.kdf) {
      try {
        file = await fetchJson("accounts.json");
      } catch {
        setMsg("login-msg", "계정 정보를 불러오지 못했습니다. 인터넷 연결을 확인하고 새로고침한 뒤 다시 시도하세요.", "error");
        return;
      }
    }
    if (!file || !file.accounts || !Object.keys(file.accounts).length) {
      setMsg("login-msg", "아직 관리 페이지 계정이 없습니다. 저장소 관리자에게 계정을 요청하세요.", "error");
      return;
    }
    const { id, token, tokenExpires, key, record } = await unlock(file, $("login-id").value, $("login-pw").value);
    const gh = new GitHub({ apiBase: config.apiBase, repo: config.repo, branch: config.branch, token });
    let expired = false;
    try {
      await gh.repoInfo();
    } catch (e) {
      // 관리자는 토큰이 만료·취소돼도 들어와서 새 토큰으로 바꿀 수 있어야 한다(그 밖의 기능은 막음)
      if (!(e instanceof AuthError && record.role === "admin")) throw e;
      expired = true;
    }
    $("login-pw").value = "";
    session = { id, gh, tokenExpires, key, record, file, admin: null, expired };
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
  updateTokenWarn();
  resetIdle();
  applyExpiredMode();
  if (!session.expired) refreshList();
  setupAdmin();
  if (!session.expired) $("c-name").focus();
}

/** 토큰 교체 전용 화면: 만료·취소된 토큰으로는 QR 발급·변경·계정 추가를 할 수 없으므로 감춘다. */
function applyExpiredMode() {
  const expired = Boolean(session && session.expired);
  show("create-card", !expired);
  show("list-card", !expired);
  show("acct-form", !expired);
  show("acct-note", !expired);
  if (expired) $("rotate-box").open = true;
}

function updateTokenWarn() {
  const warn = $("token-warn");
  warn.hidden = true;
  if (session && session.expired) {
    warn.textContent = "GitHub 토큰이 만료됐거나 삭제돼 QR 발급·변경을 할 수 없습니다. 아래 'GitHub 토큰 교체'에서 새 토큰을 넣으면 모든 계정이 다시 쓸 수 있게 됩니다.";
    warn.hidden = false;
    return;
  }
  if (!session || !session.tokenExpires) return;
  const days = Math.ceil((new Date(`${session.tokenExpires}T00:00:00+09:00`) - Date.now()) / 86400000);
  if (days > 30) return;
  const ask = session.record.role === "admin" ? "아래 '계정 관리'의 'GitHub 토큰 교체'로 새 토큰을 넣으세요." : "관리자에게 토큰 교체를 요청하세요.";
  warn.textContent = `GitHub 토큰이 ${session.tokenExpires}에 만료됩니다(${days >= 0 ? `${days}일 남음` : "만료됨"}). ${ask}`;
  warn.hidden = false;
}

function logout(reason) {
  session = null;
  sessionNo += 1;
  entries = [];
  clearTimeout(idleTimer);
  $("list").replaceChildren();
  $("job-list").replaceChildren();
  $("create-form").reset(); // 공용 PC에서 다음 사람에게 입력값이 남지 않게
  $("login-form").reset();
  $("acct-form").reset();
  $("rotate-form").reset();
  $("reset-form").reset();
  $("mypw-form").reset();
  $("pw-body").replaceChildren();
  $("acct-list").replaceChildren();
  for (const id of ["acct-msg", "rotate-msg", "reset-msg", "mypw-msg", "admin-init-msg"]) setMsg(id, "");
  show("accounts-card", false);
  show("admin-init-card", false);
  show("create-card", true);
  show("list-card", true);
  show("acct-form", true);
  show("acct-note", true);
  $("rotate-box").open = false;
  acctFile = null;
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
  const gh = job.gh || session.gh;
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
  track(job, marker, { item, status, detail }, gh, sessionNo);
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
      if (job.earlyOnSave && apply && apply.status === "completed") break;
      if (!apply || apply.status !== "completed") setJob(ui, "1/2 저장 중… (보통 20~40초)");
      else if (apply.conclusion === "success") setJob(ui, "2/2 공개 사이트에 배포 중… (보통 30초~2분)");
      await sleep(4000);
    }
    if (!alive()) return;
    const saved = jobs.find((j) => !j.name.includes("배포"));
    if (run.status !== "completed" && !(job.earlyOnSave && saved && saved.status === "completed")) {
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
  if (job.kind === "account" && apply && apply.conclusion === "success") {
    setJob(ui, job.doneText || "완료", "done");
    if (job.onSuccess) await job.onSuccess(ui);
    return;
  }
  if (job.kind !== "account" && run.conclusion === "success") {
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
  if (job.kind !== "account" && apply && apply.conclusion === "success") {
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


// ---- 계정 관리(관리자) ----------------------------------------------------------------------

const ID_RE = /^[a-z0-9][a-z0-9._-]{1,31}$/;
const TOKEN_PAGE = "https://github.com/settings/personal-access-tokens";

/** 새 토큰 만들기 화면(이름·설명·소유자·만료·권한을 미리 채움. 저장소 선택은 직접). */
function newTokenUrl() {
  const today = new Date(Date.now() + 9 * 3600 * 1000).toISOString().slice(0, 10).replaceAll("-", "");
  const q = new URLSearchParams({
    name: `qr-admin-${today}`,
    description: `인쇄물 QR 관리 페이지(${config.repo}) — 모든 계정 공용`,
    target_name: config.repo.split("/")[0],
    expires_in: "365",
    actions: "write",
    contents: "read",
  });
  return `${TOKEN_PAGE}/new?${q}`;
}

async function setupAdmin() {
  const mine = sessionNo;
  show("accounts-card", false);
  show("admin-init-card", false);
  const rec = session.record;
  if (rec.role === "admin") {
    const admin = await openAdminKey(session.key, session.id, rec.admin_key);
    if (mine !== sessionNo) return;
    session.admin = admin;
    show("accounts-card", true);
    if (!admin) setMsg("acct-msg", "관리자 키를 열 수 없습니다. 저장소 관리자에게 문의하세요.", "error");
    await refreshAccounts();
  } else if (rec.role !== "member" && !Object.values(session.file.accounts || {}).some((r) => r && r.role === "admin")) {
    show("admin-init-card", true); // 계정 도구로 등록한 계정만, 관리자가 아직 없을 때
  }
}

async function onAdminInit() {
  const btn = $("admin-init-btn");
  btn.disabled = true;
  setMsg("admin-init-msg", "요청을 보내는 중…", "info");
  try {
    const { kid, adminKey, sealed } = await createAdminKey(session.key, session.id);
    const me = session.id;
    await startJob({
      kind: "account",
      workflow: config.workflows.account,
      inputs: { change: JSON.stringify({ op: "admin-init", id: me, admin_key: sealed }) },
      label: `관리자 지정 · ${me}`,
      earlyOnSave: true,
      doneText: "관리자로 지정했습니다. 아래 '계정 관리'에서 담당자 계정을 만드세요.",
      onSuccess: async () => {
        setMsg("admin-init-msg", "");
        if (!session || session.id !== me) return;
        session.admin = { kid, adminKey };
        session.record = { ...session.record, role: "admin", admin_key: sealed };
        updateTokenWarn();
        show("admin-init-card", false);
        show("accounts-card", true);
        await refreshAccounts();
      },
    });
  } catch (e) {
    setMsg("admin-init-msg", apiProblem(e), "error");
    btn.disabled = false;
  }
}

async function loadAccountsFile() {
  if (!session.expired) return session.gh.accountsFile();
  const file = await fetchPublicAccounts(config.apiBase, config.repo, config.branch);
  if (!file) throw new ApiError(0, "GitHub에 연결하지 못했습니다. 잠시 후 다시 시도하세요.");
  return file;
}

async function refreshAccounts() {
  if (!session || !session.admin) return;
  const mine = sessionNo;
  try {
    const file = await loadAccountsFile();
    if (mine !== sessionNo) return;
    acctFile = file;
    if ($("acct-msg").classList.contains("error")) setMsg("acct-msg", ""); // 지난 불러오기 실패 안내 지우기
    renderAccounts();
  } catch (e) {
    if (mine === sessionNo) setMsg("acct-msg", `계정 목록을 불러오지 못했습니다. ${apiProblem(e)}`, "error");
  }
}

function roleText(rec) {
  if (rec.role === "admin") return "관리자";
  if (rec.role === "member") return "담당자";
  return "담당자(계정 도구로 등록)";
}

function renderAccounts() {
  const ids = Object.keys(acctFile.accounts).sort((a, b) => {
    const ra = acctFile.accounts[a].role === "admin" ? 0 : 1;
    const rb = acctFile.accounts[b].role === "admin" ? 0 : 1;
    return ra - rb || a.localeCompare(b);
  });
  $("acct-count").textContent = `${ids.length}개`;
  $("acct-list").replaceChildren(
    ...ids.map((id) => {
      const rec = acctFile.accounts[id];
      const actions = [];
      if (id === session.id && rec.role === "admin" && !session.expired) {
        actions.push(el("button", { type: "button", class: "btn", text: "내 비밀번호 변경", onclick: openMyPassword }));
      }
      if (rec.role !== "admin" && !session.expired) {
        actions.push(
          el("button", { type: "button", class: "btn", text: "비밀번호 보기", onclick: () => onShowPassword(id) }),
          el("button", { type: "button", class: "btn", text: "비밀번호 변경", onclick: () => onReset(id) }),
          el("button", { type: "button", class: "btn danger", text: "삭제", onclick: () => onRemove(id) }),
        );
      }
      return el(
        "li",
        { class: "acct" },
        el(
          "div",
          { class: "acct-body" },
          el("h3", {}, id, id === session.id ? el("span", { class: "me", text: " (나)" }) : null),
          el(
            "p",
            { class: "meta" },
            `${roleText(rec)} · 등록 ${kst(rec.created_at)}` + (rec.token_expires ? ` · 토큰 만료 ${rec.token_expires}` : ""),
          ),
        ),
        el("div", { class: "actions" }, ...actions),
      );
    }),
  );
}

function passwordBlock(id, password, note) {
  const copy = el("button", { type: "button", class: "mini", text: "복사" });
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(password);
      copy.textContent = "복사됨";
    } catch {
      copy.textContent = "복사 실패";
    }
    setTimeout(() => (copy.textContent = "복사"), 1500);
  });
  return el(
    "div",
    { class: "pw-block" },
    el("p", {}, el("span", { class: "k", text: "아이디" }), el("code", { text: id })),
    el("p", {}, el("span", { class: "k", text: "비밀번호" }), el("code", { class: "pw", text: password }), copy),
    el("p", { class: "small", text: note || "담당자에게 1:1로 직접 전달하세요. 아이디와 비밀번호를 같은 메시지로 보내지 마세요." }),
  );
}

function showPasswordDialog(id, password, note) {
  $("pw-body").replaceChildren(passwordBlock(id, password, note));
  $("pw-dialog").showModal();
}

async function newAccountRecord(file, id, password, token) {
  const record = await sealToken(file, id, password, token);
  record.escrow = await sealEscrow(session.admin, id, password);
  if (session.tokenExpires) record.token_expires = session.tokenExpires;
  return record;
}

async function onAddAccount(ev) {
  ev.preventDefault();
  if (!session.admin || !acctFile) return;
  const id = normalizeId($("a-id").value);
  if (!ID_RE.test(id)) {
    return setMsg("acct-msg", "아이디는 영문 소문자·숫자로 시작하고, 영문 소문자·숫자·점(.)·밑줄(_)·하이픈(-)으로 2~32자여야 합니다.", "error");
  }
  if (Object.prototype.hasOwnProperty.call(acctFile.accounts, id)) {
    return setMsg("acct-msg", `이미 있는 아이디입니다: ${id}`, "error");
  }
  let password;
  try {
    password = checkMemberPassword($("a-pw").value);
  } catch (e) {
    return setMsg("acct-msg", e.message, "error");
  }
  const btn = $("a-submit");
  btn.disabled = true;
  setMsg("acct-msg", "암호화하는 중…", "info");
  try {
    const record = await newAccountRecord(acctFile, id, password, session.gh.token);
    await startJob({
      kind: "account",
      workflow: config.workflows.account,
      inputs: { change: JSON.stringify({ op: "add", id, record }) },
      label: `계정 추가 · ${id}`,
      earlyOnSave: true,
      doneText: `계정을 만들었습니다: ${id} — 바로 로그인할 수 있습니다.`,
      onSuccess: async (ui) => {
        setMsg("acct-msg", "");
        ui.detail.prepend(passwordBlock(id, password));
        await refreshAccounts();
      },
    });
    $("acct-form").reset();
    setMsg("acct-msg", "계정을 만드는 중입니다. 위 '진행 중인 작업'에 비밀번호가 표시됩니다.", "ok");
  } catch (e) {
    setMsg("acct-msg", apiProblem(e), "error");
  } finally {
    btn.disabled = false;
  }
}

async function onShowPassword(id) {
  const rec = acctFile && acctFile.accounts[id];
  const password = rec && (await openEscrow(session.admin, id, rec.escrow));
  if (!password) {
    return setMsg(
      "acct-msg",
      `${id} 계정은 보관한 비밀번호가 없습니다(계정 도구로 등록했거나 관리자가 바뀐 경우). '비밀번호 변경'으로 새로 정하세요.`,
      "error",
    );
  }
  showPasswordDialog(id, password, "관리자만 볼 수 있습니다. 담당자에게 1:1로 직접 전달하세요.");
}

let resetTarget = null;

function onReset(id) {
  resetTarget = id;
  $("reset-form").reset();
  $("rs-id").textContent = id;
  setMsg("reset-msg", "");
  $("reset-dialog").showModal();
  $("rs-pw").focus();
}

async function onResetSubmit(ev) {
  ev.preventDefault();
  const id = resetTarget;
  let password;
  try {
    password = checkMemberPassword($("rs-pw").value);
  } catch (e) {
    return setMsg("reset-msg", e.message, "error");
  }
  const btn = $("rs-submit");
  btn.disabled = true;
  setMsg("reset-msg", "암호화하는 중…", "info");
  try {
    const file = await session.gh.accountsFile();
    if (!Object.prototype.hasOwnProperty.call(file.accounts, id)) {
      return setMsg("reset-msg", `${id} 계정이 이미 지워졌습니다. 목록을 새로고침하세요.`, "error");
    }
    const record = await newAccountRecord(file, id, password, session.gh.token);
    await startJob({
      kind: "account",
      workflow: config.workflows.account,
      inputs: { change: JSON.stringify({ op: "reset", id, record }) },
      label: `비밀번호 변경 · ${id}`,
      earlyOnSave: true,
      doneText: `비밀번호를 바꿨습니다: ${id}`,
      onSuccess: async (ui) => {
        setMsg("acct-msg", "");
        ui.detail.prepend(passwordBlock(id, password));
        await refreshAccounts();
      },
    });
    $("reset-form").reset();
    $("reset-dialog").close();
    setMsg("acct-msg", "비밀번호를 바꾸는 중입니다. 위 '진행 중인 작업'에서 확인하세요.", "ok");
  } catch (e) {
    setMsg("reset-msg", apiProblem(e), "error");
  } finally {
    btn.disabled = false;
  }
}

// ---- 관리자 본인 비밀번호 변경 ----

function openMyPassword() {
  $("mypw-form").reset();
  $("mp-id").textContent = session.id;
  setMsg("mypw-msg", "");
  $("mypw-dialog").showModal();
  $("mp-current").focus();
}

async function onMyPasswordSubmit(ev) {
  ev.preventDefault();
  const msg = (t, k) => setMsg("mypw-msg", t, k);
  const current = $("mp-current").value;
  let password;
  try {
    password = checkMemberPassword($("mp-new").value);
  } catch (e) {
    return msg(e.message, "error");
  }
  if (!current) return msg("현재 비밀번호를 넣으세요.", "error");
  if (password === current) return msg("지금 비밀번호와 다른 비밀번호를 넣으세요.", "error");
  const btn = $("mp-submit");
  btn.disabled = true;
  msg("현재 비밀번호를 확인하는 중…", "info");
  try {
    const file = await loadAccountsFile();
    const rec = Object.prototype.hasOwnProperty.call(file.accounts, session.id) ? file.accounts[session.id] : null;
    if (!rec || rec.role !== "admin" || !rec.admin_key || rec.salt !== session.record.salt) {
      return msg("그사이 내 계정 정보가 바뀌었습니다. 로그아웃한 뒤 다시 로그인해서 하세요.", "error");
    }
    let me;
    try {
      me = await unlock(file, session.id, current);
    } catch (e) {
      if (e instanceof LoginError) return msg("현재 비밀번호가 맞지 않습니다.", "error");
      throw e;
    }
    msg("암호화하는 중…", "info");
    const myId = session.id;
    const salt = newSalt();
    const newKey = await passwordKey(file, password, salt);
    const record = await resealToken(newKey, myId, salt, me.token);
    if (rec.token_expires) record.token_expires = rec.token_expires;
    const adminKey = await rewrapAdminKey(me.key, newKey, myId, rec.admin_key);
    const gh = session.gh;
    await startJob({
      kind: "account",
      workflow: config.workflows.account,
      inputs: { change: JSON.stringify({ op: "admin-password", id: myId, record, admin_key: adminKey }) },
      label: `내 비밀번호 변경 · ${myId}`,
      earlyOnSave: true,
      doneText: "비밀번호를 바꿨습니다. 다음 로그인부터 새 비밀번호를 쓰세요.",
      onSuccess: async (ui) => {
        setMsg("acct-msg", "");
        if (session && session.gh === gh) {
          session.key = newKey; // 이후 토큰 교체 등에서 새 비밀번호 키를 쓴다
          session.record = { ...session.record, ...record, admin_key: adminKey };
        }
        ui.detail.prepend(
          passwordBlock(myId, password, "다음 로그인부터 이 비밀번호를 씁니다. 잊으면 관리 페이지에서 되찾을 수 없으니 안전한 곳에 적어 두세요."),
        );
        await refreshAccounts();
      },
    });
    $("mypw-form").reset();
    $("mypw-dialog").close();
    setMsg("acct-msg", "비밀번호를 바꾸는 중입니다. 위 '진행 중인 작업'에서 확인하세요.", "ok");
  } catch (e) {
    msg(apiProblem(e), "error");
  } finally {
    btn.disabled = false;
  }
}

async function onRemove(id) {
  if (
    !confirm(
      `${id} 계정을 지웁니다.\n\n그 사람이 토큰을 따로 알아 뒀을 수 있으므로, 퇴사·유출처럼 확실히 끊어야 하면 이어서 '토큰 교체'도 하세요.`,
    )
  )
    return;
  try {
    await startJob({
      kind: "account",
      workflow: config.workflows.account,
      inputs: { change: JSON.stringify({ op: "remove", id }) },
      label: `계정 삭제 · ${id}`,
      earlyOnSave: true,
      doneText: `계정을 지웠습니다: ${id}`,
      onSuccess: async () => {
        setMsg("acct-msg", "");
        await refreshAccounts();
      },
    });
  } catch (e) {
    setMsg("acct-msg", apiProblem(e), "error");
  }
}

function defaultExpiry() {
  const d = new Date(Date.now() + 9 * 3600 * 1000 + 365 * 86400 * 1000); // 한국 날짜 기준 1년 뒤
  return d.toISOString().slice(0, 10);
}

async function onRotate(ev) {
  ev.preventDefault();
  const token = $("r-token").value.trim();
  const expires = $("r-exp").value;
  const msg = (t, k) => setMsg("rotate-msg", t, k);
  if (!token.startsWith("github_pat_")) return msg("github_pat_로 시작하는 fine-grained 토큰을 붙여 넣으세요.", "error");
  if (token === session.gh.token) return msg("지금 쓰는 토큰과 같습니다. GitHub에서 새로 만든 토큰을 넣으세요.", "error");
  if (!/^\d{4}-\d{2}-\d{2}$/.test(expires)) return msg("새 토큰의 만료일을 고르세요(토큰 만들 때 정한 날짜).", "error");
  const btn = $("r-submit");
  btn.disabled = true;
  try {
    msg("새 토큰 권한을 확인하는 중…", "info");
    const probe = new GitHub({ apiBase: config.apiBase, repo: config.repo, branch: config.branch, token });
    try {
      await probe.repoInfo();
    } catch (e) {
      if (e instanceof AuthError) return msg("새 토큰이 틀렸거나 이미 만료·삭제됐습니다.", "error");
      throw e;
    }
    if (!(await probe.canDispatch(config.workflows.create))) {
      return msg("새 토큰으로 워크플로를 실행할 수 없습니다. 저장소를 q 하나만 고르고 Actions를 'Read and write'로 줬는지 확인하세요.", "error");
    }
    const file = await loadAccountsFile();
    const ids = Object.keys(file.accounts);
    if (file.accounts[session.id] && file.accounts[session.id].salt !== session.record.salt) {
      return msg("그사이 내 계정 정보가 바뀌었습니다. 로그아웃한 뒤 다시 로그인해서 하세요.", "error");
    }
    const records = {};
    const reissued = [];
    for (const [i, id] of ids.entries()) {
      msg(`계정 다시 암호화하는 중… (${i + 1}/${ids.length})`, "info");
      const rec = file.accounts[id];
      if (id === session.id) {
        records[id] = await resealToken(session.key, id, rec.salt, token);
      } else {
        const password = await openEscrow(session.admin, id, rec.escrow);
        if (password) {
          const key = await passwordKey(file, password, rec.salt);
          records[id] = { ...(await resealToken(key, id, rec.salt, token)), escrow: rec.escrow };
        } else {
          const fresh = generatePassword();
          records[id] = { ...(await sealToken(file, id, fresh, token)), escrow: await sealEscrow(session.admin, id, fresh) };
          reissued.push([id, fresh]);
        }
      }
      records[id].token_expires = expires;
    }
    if (
      reissued.length &&
      !confirm(`${reissued.map(([id]) => id).join(", ")} 계정은 보관한 비밀번호가 없어 새 비밀번호가 발급됩니다. 계속할까요?`)
    ) {
      return msg("취소했습니다. 바뀐 것은 없습니다.", "info");
    }
    const gh = session.gh;
    await startJob({
      kind: "account",
      gh: probe, // 새 토큰으로 요청한다(옛 토큰은 이미 만료·삭제됐을 수 있음)
      workflow: config.workflows.account,
      inputs: { change: JSON.stringify({ op: "rotate", records }) },
      label: `토큰 교체 · 계정 ${ids.length}개`,
      earlyOnSave: true,
      doneText: "토큰을 교체했습니다. 모든 계정이 새 토큰을 씁니다.",
      onSuccess: async (ui) => {
        setMsg("rotate-msg", "");
        gh.token = token; // 이 화면도 바로 새 토큰으로
        if (session && session.gh === gh) {
          session.tokenExpires = expires;
          const wasExpired = session.expired;
          session.expired = false;
          updateTokenWarn();
          applyExpiredMode();
          if (wasExpired) refreshList();
        }
        ui.detail.prepend(
          el(
            "div",
            { class: "result" },
            el("p", {}, "마지막 단계: GitHub ", extLink(TOKEN_PAGE, "Fine-grained tokens"), " 화면에서 예전 토큰을 삭제(Delete)하세요."),
            ...reissued.map(([id, password]) => passwordBlock(id, password, "새 비밀번호가 발급된 계정입니다. 1:1로 전달하세요.")),
          ),
        );
        await refreshAccounts();
      },
    });
    $("rotate-form").reset();
    $("r-exp").value = defaultExpiry();
    msg("토큰 교체를 요청했습니다. 위 '진행 중인 작업'에서 확인하세요.", "ok");
  } catch (e) {
    msg(apiProblem(e), "error");
  } finally {
    btn.disabled = false;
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
  $("r-new-link").setAttribute("href", newTokenUrl());
  $("login-form").addEventListener("submit", onLogin);
  $("logout").addEventListener("click", () => logout("로그아웃했습니다."));
  $("create-form").addEventListener("submit", onCreate);
  $("edit-form").addEventListener("submit", onEdit);
  $("e-cancel").addEventListener("click", () => $("edit-dialog").close());
  $("search").addEventListener("input", render);
  $("refresh").addEventListener("click", refreshList);
  $("admin-init-btn").addEventListener("click", onAdminInit);
  $("acct-form").addEventListener("submit", onAddAccount);
  $("rotate-form").addEventListener("submit", onRotate);
  $("pw-close").addEventListener("click", () => $("pw-dialog").close());
  $("pw-dialog").addEventListener("close", () => $("pw-body").replaceChildren());
  $("reset-form").addEventListener("submit", onResetSubmit);
  $("rs-cancel").addEventListener("click", () => $("reset-dialog").close());
  $("a-gen").addEventListener("click", () => ($("a-pw").value = generatePassword()));
  $("rs-gen").addEventListener("click", () => ($("rs-pw").value = generatePassword()));
  $("acct-refresh").addEventListener("click", refreshAccounts);
  $("mypw-form").addEventListener("submit", onMyPasswordSubmit);
  $("mp-cancel").addEventListener("click", () => $("mypw-dialog").close());
  $("mp-gen").addEventListener("click", () => ($("mp-new").value = generatePassword(16))); // 관리자는 더 길게
  $("r-exp").value = defaultExpiry();
  for (const type of ["click", "keydown", "touchstart"]) document.addEventListener(type, resetIdle, { passive: true });
  $("login-id").focus();
}

boot();
