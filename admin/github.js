// GitHub API 호출. 토큰은 이 객체 안(메모리)에만 있고 브라우저 저장소에는 남기지 않는다.

export class AuthError extends Error {}
export class ApiError extends Error {
  constructor(status, detail) {
    super(`GitHub API 오류 ${status}`);
    this.status = status;
    this.detail = detail;
  }
}

export class GitHub {
  constructor({ apiBase, repo, branch, token }) {
    this.apiBase = apiBase.replace(/\/+$/, "");
    this.repo = repo;
    this.branch = branch || "main";
    this.token = token;
  }

  async request(method, path, body, accept = "application/vnd.github+json") {
    let res;
    // 읽기(GET)는 연결이 잠깐 끊겨도 세 번 더 시도한다. 쓰기(POST)는 중복 실행을 막기 위해 다시 보내지 않는다.
    const attempts = method === "GET" ? 4 : 1;
    for (let i = 0; i < attempts && !res; i++) {
      try {
        res = await fetch(this.apiBase + path, {
          method,
          cache: "no-store",
          headers: {
            Authorization: `Bearer ${this.token}`,
            Accept: accept,
            ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
          },
          body: body !== undefined ? JSON.stringify(body) : undefined,
        });
      } catch (e) {
        if (i + 1 < attempts) await new Promise((r) => setTimeout(r, 800 * (i + 1)));
      }
    }
    if (!res) throw new ApiError(0, "GitHub에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도하세요.");
    if (res.status === 401) throw new AuthError("토큰이 만료됐거나 취소됐습니다.");
    if (!res.ok) {
      let detail = "";
      try {
        detail = (await res.json()).message || "";
      } catch {}
      throw new ApiError(res.status, detail);
    }
    if (res.status === 204) return null;
    const type = res.headers.get("Content-Type") || "";
    return type.includes("json") && !accept.includes("raw") ? res.json() : res.text();
  }

  repoInfo() {
    return this.request("GET", `/repos/${this.repo}`);
  }

  /** data/links/*.json 전체를 읽는다. GraphQL 한 번, 안 되면 REST로. */
  async listLinks() {
    try {
      return await this.#listLinksGraphQL();
    } catch (e) {
      if (e instanceof AuthError) throw e;
      return this.#listLinksRest();
    }
  }

  async #listLinksGraphQL() {
    const [owner, name] = this.repo.split("/");
    const query =
      "query($owner:String!,$name:String!,$expr:String!){repository(owner:$owner,name:$name){" +
      "object(expression:$expr){... on Tree{entries{name object{... on Blob{text}}}}}}}";
    const res = await this.request("POST", "/graphql", { query, variables: { owner, name, expr: `${this.branch}:data/links` } });
    if (res.errors && res.errors.length) throw new ApiError(200, res.errors[0].message);
    const tree = res.data && res.data.repository && res.data.repository.object;
    if (!tree) return [];
    return tree.entries.filter((e) => e.name.endsWith(".json") && e.object && e.object.text).map((e) => JSON.parse(e.object.text));
  }

  async #listLinksRest() {
    let files;
    try {
      files = await this.request("GET", `/repos/${this.repo}/contents/data/links?ref=${this.branch}`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return [];
      throw e;
    }
    const jsons = files.filter((f) => f.type === "file" && f.name.endsWith(".json"));
    const texts = await Promise.all(
      jsons.map((f) => this.request("GET", `/repos/${this.repo}/contents/${f.path}?ref=${this.branch}`, undefined, "application/vnd.github.raw+json")),
    );
    return texts.map((t) => (typeof t === "string" ? JSON.parse(t) : t));
  }

  /** 저장소의 최신 계정 파일(admin/accounts.json). 없으면 빈 목록. */
  async accountsFile() {
    try {
      const text = await this.request(
        "GET",
        `/repos/${this.repo}/contents/admin/accounts.json?ref=${this.branch}`,
        undefined,
        "application/vnd.github.raw+json",
      );
      return typeof text === "string" ? JSON.parse(text) : text;
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) return { version: 1, kdf: null, accounts: {} };
      throw e;
    }
  }

  /** 이 토큰으로 워크플로를 실행할 수 있는지: 없는 브랜치로 요청하면 권한이 있을 때만 422(아무것도 실행 안 됨). */
  // 없는 브랜치라 실행이 생기지 않으므로 연결이 끊기면 다시 보내도 안전하다.
  async canDispatch(workflow) {
    for (let attempt = 1; ; attempt++) {
      try {
        await this.dispatch(workflow, {}, "refs/heads/__qrtool_token_check__");
        return true; // 실제로는 일어나지 않음
      } catch (e) {
        if (e instanceof ApiError && e.status === 422) return true;
        if (e instanceof AuthError || (e instanceof ApiError && (e.status === 403 || e.status === 404))) return false;
        if (!(e instanceof ApiError && e.status === 0) || attempt >= 4) throw e;
        await new Promise((r) => setTimeout(r, 800 * attempt));
      }
    }
  }

  dispatch(workflow, inputs, ref) {
    return this.request("POST", `/repos/${this.repo}/actions/workflows/${workflow}/dispatches`, { ref: ref || this.branch, inputs });
  }

  /** 실행 이름 끝의 ' · 아이디/요청번호'로 이 화면이 보낸 실행을 찾는다. */
  async findRun(workflow, marker) {
    const res = await this.request("GET", `/repos/${this.repo}/actions/workflows/${workflow}/runs?event=workflow_dispatch&per_page=20`);
    return (res.workflow_runs || []).find((r) => (r.display_title || "").endsWith(` · ${marker}`)) || null;
  }

  run(id) {
    return this.request("GET", `/repos/${this.repo}/actions/runs/${id}`);
  }

  async jobs(id) {
    const res = await this.request("GET", `/repos/${this.repo}/actions/runs/${id}/jobs?per_page=20`);
    return res.jobs || [];
  }

  /** 실패한 작업의 오류 주석(qrtool이 ::error로 남긴 한국어 원인) */
  async failureMessages(job) {
    const m = /\/check-runs\/(\d+)$/.exec(job.check_run_url || "");
    if (!m) return [];
    const list = await this.request("GET", `/repos/${this.repo}/check-runs/${m[1]}/annotations`);
    return (list || []).filter((a) => a.annotation_level === "failure").map((a) => ({ title: a.title || "", message: a.message || "" }));
  }
}

/** 로그인 전(토큰 없이) 공개 저장소의 최신 계정 파일을 읽는다. 실패하면 null. */
export async function fetchPublicAccounts(apiBase, repo, branch) {
  for (let i = 0; i < 2; i++) {
    try {
      const res = await fetch(`${apiBase.replace(/\/+$/, "")}/repos/${repo}/contents/admin/accounts.json?ref=${branch}`, {
        cache: "no-store",
        headers: { Accept: "application/vnd.github.raw+json" },
      });
      if (res.ok) return await res.json();
      if (res.status === 404) return { version: 1, kdf: null, accounts: {} };
      return null; // 요청 한도 초과 등 → 공개 사이트 사본 사용
    } catch {
      await new Promise((r) => setTimeout(r, 600));
    }
  }
  return null;
}
