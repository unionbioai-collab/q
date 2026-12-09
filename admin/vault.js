// 관리 페이지 계정 금고: 비밀번호로 암호화한 GitHub 토큰을 브라우저 안에서만 푼다.
// 형식은 qrtool/accounts.py와 같다.
//   키: PBKDF2-HMAC-SHA256(NFC 비밀번호, salt, iterations) → AES-256-GCM
//   추가 인증 데이터(AAD): "qr-admin:v1:<아이디>"            토큰 암호문
//                          "qr-admin:v1:admin-key:<아이디>"  관리자 키(그 관리자 비밀번호 키로 감쌈)
//                          "qr-admin:v1:escrow:<아이디>"     하위 계정 비밀번호 보관본(관리자 키로 암호화)
// AAD에 아이디가 들어가므로 다른 아이디 자리로 옮겨 붙인 항목은 풀리지 않는다.

const AAD_PREFIX = "qr-admin:v1:";
const MIN_ITERATIONS = 100000;
// 자동 비밀번호 글자: 헷갈리는 글자(0/O/o, 1/l/I/i)와 입력·전달 때 말썽나는 특수문자(따옴표·역슬래시 등) 제외
const PW_LOWER = "abcdefghjkmnpqrstuvwxyz";
const PW_UPPER = "ABCDEFGHJKLMNPQRSTUVWXYZ";
const PW_DIGIT = "23456789";
const PW_SPECIAL = "!@#$%*?+=-";
const enc = new TextEncoder();
const dec = new TextDecoder();

export class LoginError extends Error {}

function unb64(text) {
  const bin = atob(text);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function b64(bytes) {
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}

const random = (n) => crypto.getRandomValues(new Uint8Array(n));
const aad = (kind, id) => enc.encode(`${AAD_PREFIX}${kind ? `${kind}:` : ""}${id}`);

export function normalizeId(raw) {
  return String(raw ?? "").trim().toLowerCase();
}

function iterationsOf(file) {
  const n = Number(file && file.kdf && file.kdf.iterations);
  if (!Number.isInteger(n) || n < MIN_ITERATIONS) throw new LoginError();
  return n;
}

/** 비밀번호와 salt로 AES-GCM 키를 만든다(꺼낼 수 없는 키). */
export async function passwordKey(file, password, saltB64) {
  const base = await crypto.subtle.importKey("raw", enc.encode(String(password).normalize("NFC")), "PBKDF2", false, ["deriveKey"]);
  return crypto.subtle.deriveKey(
    { name: "PBKDF2", hash: "SHA-256", salt: unb64(saltB64), iterations: iterationsOf(file) },
    base,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"],
  );
}

async function seal(key, plain, additionalData) {
  const iv = random(12);
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv, additionalData }, key, plain));
  return { iv: b64(iv), ct: b64(ct) };
}

async function open(key, sealed, additionalData) {
  return new Uint8Array(
    await crypto.subtle.decrypt({ name: "AES-GCM", iv: unb64(sealed.iv), additionalData }, key, unb64(sealed.ct)),
  );
}

function accountOf(file, id) {
  return file && file.accounts && Object.prototype.hasOwnProperty.call(file.accounts, id) ? file.accounts[id] : null;
}

/** 계정 파일과 아이디·비밀번호로 토큰을 꺼낸다. 틀리면 LoginError. */
export async function unlock(file, rawId, password) {
  const id = normalizeId(rawId);
  const rec = accountOf(file, id);
  if (!rec || !password) throw new LoginError();
  const key = await passwordKey(file, password, rec.salt);
  try {
    const token = dec.decode(await open(key, rec, aad("", id)));
    return { id, token, tokenExpires: rec.token_expires || null, key, record: rec };
  } catch {
    throw new LoginError();
  }
}

/** 새 계정 항목: 새 salt로 비밀번호 키를 만들어 토큰을 암호화한다. */
export async function sealToken(file, id, password, token) {
  const salt = b64(random(16));
  const key = await passwordKey(file, password, salt);
  return { salt, ...(await seal(key, enc.encode(token), aad("", id))) };
}

/** 이미 있는 비밀번호 키(같은 salt)로 새 토큰을 다시 암호화한다(토큰 교체, 비밀번호는 그대로). */
export async function resealToken(key, id, salt, token) {
  return { salt, ...(await seal(key, enc.encode(token), aad("", id))) };
}

/** 0 ≤ n < max 인 치우침 없는 난수(거절 표본 추출). */
function randomBelow(max) {
  const limit = 256 - (256 % max);
  for (;;) {
    for (const b of random(16)) if (b < limit) return b % max;
  }
}

const pick = (chars) => chars[randomBelow(chars.length)];

/** 자동 비밀번호: 10자, 영문 대·소문자·숫자·특수문자를 모두 포함(약 60비트). 헷갈리는 글자는 뺀다. */
export function generatePassword(length = 10) {
  const sets = [PW_LOWER, PW_UPPER, PW_DIGIT, PW_SPECIAL];
  const all = sets.join("");
  const chars = sets.map(pick);
  while (chars.length < length) chars.push(pick(all));
  for (let i = chars.length - 1; i > 0; i--) {
    const j = randomBelow(i + 1);
    [chars[i], chars[j]] = [chars[j], chars[i]];
  }
  return chars.join("");
}

const hex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");

async function importAdminKey(raw) {
  return crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}

/** 관리자 키를 새로 만들고, 관리자 비밀번호 키로 감싼 값을 돌려준다. */
export async function createAdminKey(userKey, id) {
  const raw = random(32);
  const kid = hex(random(8));
  try {
    const sealed = { kid, ...(await seal(userKey, raw, aad("admin-key", id))) };
    return { kid, adminKey: await importAdminKey(raw), sealed };
  } finally {
    raw.fill(0);
  }
}

/** 관리자 계정의 admin_key를 비밀번호 키로 푼다. 풀 수 없으면 null. */
export async function openAdminKey(userKey, id, sealed) {
  if (!sealed || !sealed.kid) return null;
  let raw;
  try {
    raw = await open(userKey, sealed, aad("admin-key", id));
    return { kid: sealed.kid, adminKey: await importAdminKey(raw) };
  } catch {
    return null;
  } finally {
    if (raw) raw.fill(0);
  }
}

/** 하위 계정 비밀번호를 관리자 키로 보관한다. */
export async function sealEscrow(admin, id, password) {
  return { kid: admin.kid, ...(await seal(admin.adminKey, enc.encode(password), aad("escrow", id))) };
}

/** 보관한 비밀번호를 꺼낸다. 다른 관리자 키로 보관했거나 풀 수 없으면 null. */
export async function openEscrow(admin, id, escrow) {
  if (!admin || !escrow || escrow.kid !== admin.kid) return null;
  try {
    return dec.decode(await open(admin.adminKey, escrow, aad("escrow", id)));
  } catch {
    return null;
  }
}

/** 새 salt(base64). 비밀번호를 바꿀 때 새 비밀번호 키를 만들 때 쓴다. */
export function newSalt() {
  return b64(random(16));
}

/** 관리자 비밀번호 변경: 같은 관리자 키(kid 그대로)를 새 비밀번호 키로 다시 감싼다. 담당자 보관본은 그대로 열린다. */
export async function rewrapAdminKey(oldKey, newKey, id, sealed) {
  const raw = await open(oldKey, sealed, aad("admin-key", id));
  try {
    return { kid: sealed.kid, ...(await seal(newKey, raw, aad("admin-key", id))) };
  } finally {
    raw.fill(0);
  }
}
