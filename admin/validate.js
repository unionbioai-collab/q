// 입력 검사. qrtool/validate.py와 같은 규칙을 화면에서 먼저 적용해 바로 알려 준다.
// 최종 판단은 GitHub Actions에서 실행되는 qrtool이 한다.

export const MAX_URL = 2000;
export const MAX_NAME = 60;

export class InputError extends Error {}

const FORBIDDEN = /[\s<>"\\`\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060-\u2064\ufeff]/u;
const LABEL = /^(?!-)[a-z0-9\u00a1-\u{10ffff}-]{1,63}(?<!-)$/u;
const SCHEME_HELP = "http:// 또는 https://로 시작하는 전체 주소만 사용할 수 있습니다. 예: https://www.example.com/products";

function describe(ch) {
  if (/\s/u.test(ch)) return "공백";
  const code = "U+" + ch.codePointAt(0).toString(16).toUpperCase().padStart(4, "0");
  return /[\p{C}]/u.test(ch) ? `보이지 않는 문자 ${code}` : `'${ch}' (${code})`;
}

function isIPv4(host) {
  const parts = host.split(".");
  if (parts.length !== 4) return false;
  return parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255 && !(p.length > 1 && p[0] === "0"));
}

function checkHost(host, bracketed) {
  if (bracketed) {
    try {
      new URL(`http://[${host}]/`);
    } catch {
      throw new InputError("대괄호 안의 IPv6 주소가 올바르지 않습니다.");
    }
    return;
  }
  const lower = host.toLowerCase();
  const labels = lower.split(".");
  if (labels.filter(Boolean).every((l) => /^\d+$/.test(l))) {
    if (!isIPv4(lower)) throw new InputError(`'${host}'는 올바른 사이트 주소가 아닙니다.`);
    return;
  }
  if (lower !== "localhost" && labels.length < 2) {
    throw new InputError(`'${host}'에는 점(.)으로 구분된 도메인이 없습니다. 예: www.example.com`);
  }
  if (!labels.every((l) => LABEL.test(l))) throw new InputError(`사이트 이름 '${host}'의 형식이 올바르지 않습니다.`);
  if (!/^[\x00-\x7f]*$/.test(lower)) {
    try {
      new URL(`http://${lower}/`);
    } catch {
      throw new InputError(`한글 등 국제 도메인 '${host}'을 해석할 수 없습니다.`);
    }
  }
}

/** 목적지 주소 검사. 앞뒤 공백만 뺀 원문을 돌려준다(한글 경로·쿼리·#는 그대로). */
export function normalizeDestination(raw) {
  const url = String(raw ?? "").trim();
  if (!url) throw new InputError("목적지 주소가 비어 있습니다.");
  if ([...url].length > MAX_URL) throw new InputError(`주소가 너무 깁니다. ${MAX_URL}자 이하만 사용할 수 있습니다.`);
  if (!/^https?:\/\//i.test(url)) throw new InputError(SCHEME_HELP);
  const bad = FORBIDDEN.exec(url);
  if (bad) {
    throw new InputError(
      `주소 ${[...url.slice(0, bad.index)].length + 1}번째 글자에 사용할 수 없는 문자(${describe(bad[0])})가 있습니다. ` +
        "브라우저 주소창에서 주소를 다시 복사해 붙여 넣으세요. 공백은 %20으로 바꿔야 합니다.",
    );
  }
  const authority = /^https?:\/\/([^/?#]*)/i.exec(url)[1];
  if (authority.includes("@")) throw new InputError("주소에 사용자 이름이나 비밀번호(@ 앞부분)가 들어 있습니다. 그런 주소는 사용할 수 없습니다.");
  let host;
  let port;
  const bracketed = authority.startsWith("[");
  if (bracketed) {
    const m = /^\[([^\]]*)\](?::(.*))?$/.exec(authority);
    if (!m) throw new InputError("주소 형식을 해석할 수 없습니다.");
    host = m[1];
    port = m[2];
  } else {
    const i = authority.lastIndexOf(":");
    host = i >= 0 ? authority.slice(0, i) : authority;
    port = i >= 0 ? authority.slice(i + 1) : undefined;
  }
  if (!host) throw new InputError("주소에 사이트 이름(도메인)이 없습니다. 예: https://www.example.com/");
  if (port !== undefined && port !== "") {
    if (!/^\d{1,5}$/.test(port) || Number(port) < 1 || Number(port) > 65535) {
      throw new InputError("주소의 포트 번호(: 뒤 숫자)가 올바르지 않습니다.");
    }
  }
  checkHost(host, bracketed);
  try {
    new URL(url);
  } catch {
    throw new InputError("주소 형식을 해석할 수 없습니다.");
  }
  return url;
}

function siteKey(url) {
  try {
    const u = new URL(url);
    return (u.hostname.toLowerCase() + u.pathname).replace(/\/+$/, "") + "/";
  } catch {
    return "";
  }
}

/** 목적지가 QR 사이트 자신을 가리키면(무한 이동) 거절 */
export function rejectSelfLoop(destination, siteUrl) {
  if (siteUrl && siteKey(destination).startsWith(siteKey(siteUrl))) {
    throw new InputError("목적지로 QR 단축주소를 지정할 수 없습니다. QR끼리 서로 가리키면 끝없이 이동할 수 있습니다.");
  }
}

/** 관리명: 앞뒤 공백 제거, 연속 공백 하나로, 보이지 않는 문자 금지 */
export function normalizeName(raw) {
  const name = String(raw ?? "").split(/\s+/u).filter(Boolean).join(" ");
  if (!name) throw new InputError("관리명을 입력하세요. 목록에서 찾을 때 씁니다.");
  if ([...name].length > MAX_NAME) throw new InputError(`관리명은 ${MAX_NAME}자 이하로 입력하세요(현재 ${[...name].length}자).`);
  if (/[\p{Cc}\p{Cf}\p{Co}\p{Cs}]/u.test(name)) throw new InputError("관리명에 보이지 않는 문자가 들어 있습니다. 직접 다시 입력하세요.");
  return name;
}

// 관리 페이지에서 만드는 하위 계정 비밀번호 규칙: 8자 이상, 영문·숫자·특수문자만(각각 1개 이상).
// 공백·한글 등은 쓸 수 없다. 서버는 암호문만 받으므로 이 검사는 화면에서만 한다.
export const MIN_MEMBER_PASSWORD = 8;
export const MAX_MEMBER_PASSWORD = 64;

export function checkMemberPassword(raw) {
  const pw = String(raw ?? "");
  if (!pw) throw new InputError("비밀번호를 입력하거나 '자동 생성'을 누르세요.");
  if (!/^[\x21-\x7e]+$/.test(pw)) {
    throw new InputError("비밀번호에는 영문·숫자·특수문자만 쓸 수 있습니다(한글·공백 불가).");
  }
  if (pw.length < MIN_MEMBER_PASSWORD) throw new InputError(`비밀번호는 ${MIN_MEMBER_PASSWORD}자 이상이어야 합니다(현재 ${pw.length}자).`);
  if (pw.length > MAX_MEMBER_PASSWORD) throw new InputError(`비밀번호는 ${MAX_MEMBER_PASSWORD}자 이하로 하세요.`);
  if (!/[A-Za-z]/.test(pw) || !/[0-9]/.test(pw) || !/[^A-Za-z0-9]/.test(pw)) {
    throw new InputError("영문·숫자·특수문자를 각각 1개 이상 넣으세요.");
  }
  return pw;
}
