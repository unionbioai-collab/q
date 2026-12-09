// 관리 페이지 계정 금고: 비밀번호로 암호화한 GitHub 토큰을 브라우저 안에서만 푼다.
// 형식은 qrtool/accounts.py와 같다.
//   키: PBKDF2-HMAC-SHA256(NFC 비밀번호, salt, iterations) → AES-256-GCM
//   추가 인증 데이터: "qr-admin:v1:<아이디>" (다른 아이디의 항목과 바꿔치기 방지)

const AAD_PREFIX = "qr-admin:v1:";
const enc = new TextEncoder();

export class LoginError extends Error {}

function unb64(text) {
  const bin = atob(text);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export function normalizeId(raw) {
  return String(raw ?? "").trim().toLowerCase();
}

/** 계정 파일(accounts.json)과 아이디·비밀번호로 토큰을 꺼낸다. 틀리면 LoginError. */
export async function unlock(file, rawId, password) {
  const id = normalizeId(rawId);
  const rec = file && file.accounts && Object.prototype.hasOwnProperty.call(file.accounts, id) ? file.accounts[id] : null;
  if (!rec || !password) throw new LoginError();
  const iterations = Number(file.kdf && file.kdf.iterations);
  if (!Number.isInteger(iterations) || iterations < 100000) throw new LoginError();
  const base = await crypto.subtle.importKey("raw", enc.encode(String(password).normalize("NFC")), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey(
    { name: "PBKDF2", hash: "SHA-256", salt: unb64(rec.salt), iterations },
    base,
    { name: "AES-GCM", length: 256 },
    false,
    ["decrypt"],
  );
  try {
    const plain = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: unb64(rec.iv), additionalData: enc.encode(AAD_PREFIX + id) },
      key,
      unb64(rec.ct),
    );
    return { id, token: new TextDecoder().decode(plain), tokenExpires: rec.token_expires || null };
  } catch {
    throw new LoginError();
  }
}
