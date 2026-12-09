"""동시 요청·재시도에도 기존 항목이 덮어써지거나 사라지지 않는다."""

from __future__ import annotations

import os
import subprocess
import sys

from conftest import PROJECT, TEST_REPO
from helpers import create, entry, run_action, update

from qrtool import store


def _spawn(ws, cwd, cmd, run_id, **inputs):
    env = ws.env(GITHUB_RUN_ID=str(run_id), **{f"QR_INPUT_{k.upper()}": v for k, v in inputs.items()})
    return subprocess.Popen(
        [sys.executable, "-m", "qrtool", "--root", str(cwd), cmd, "--repo", TEST_REPO.slug],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )


def test_simultaneous_requests_keep_every_entry(ws, dest):
    # 먼저 2개를 발급해 두고, 각자 다른 클론(= 서로 다른 워크플로 실행)에서 동시에 요청
    a = create(ws, "기존 A", f"{dest.url}/a", run_id=1000).code
    b = create(ws, "기존 B", f"{dest.url}/b", run_id=1001).code
    procs = []
    for i in range(5):
        procs.append(_spawn(ws, ws.clone(f"c{i}"), "create", 2000 + i, name=f"동시 발급 {i}", destination=f"{dest.url}/new/{i}"))
    procs.append(_spawn(ws, ws.clone("u1"), "update", 3000, code=a, destination=f"{dest.url}/a2"))
    procs.append(_spawn(ws, ws.clone("u2"), "update", 3001, code=b, destination=f"{dest.url}/b2"))
    results = [(p.wait(timeout=300), p.stdout.read(), p.stderr.read()) for p in procs]
    for rc, out, err in results:
        assert rc == 0, out + err

    final = ws.clone("final")
    entries = store.load_all(final)
    assert len(entries) == 7
    assert sorted(e.name for e in entries.values() if e.name.startswith("동시")) == [f"동시 발급 {i}" for i in range(5)]
    assert entries[a].destination == f"{dest.url}/a2"
    assert entries[b].destination == f"{dest.url}/b2"
    retried = sum("다시 시도합니다" in out for _, out, _ in results)
    print(f"푸시 경합으로 재시도한 실행: {retried}개")
    r = ws.run("check", "--decode", "--readme", "--repo", TEST_REPO.slug, cwd=final)
    assert r.returncode == 0, r.stderr + r.stdout


def test_rerun_of_same_create_does_not_issue_twice(ws, dest):
    first = create(ws, "재실행", f"{dest.url}/x", run_id=5000)
    head = ws.origin_head()
    again = create(ws, "재실행", f"{dest.url}/x", run_id=5000)  # GitHub의 Re-run(같은 run id)
    assert again.code == first.code
    assert ws.origin_head() == head
    assert len(store.load_all(ws.work)) == 1
    assert "이미 발급한 QR" in again.summary


def test_rerun_of_old_update_does_not_overwrite_newer_change(ws, dest):
    code = create(ws, "오래된 재실행", f"{dest.url}/a", run_id=100).code
    assert update(ws, code, f"{dest.url}/b", run_id=200).returncode == 0
    head = ws.origin_head()
    old = update(ws, code, f"{dest.url}/old", run_id=150)  # 더 먼저 시작된 실행을 나중에 다시 돌림
    assert old.returncode == 1
    assert "더 최근 요청이 이미 반영" in old.summary
    assert ws.origin_head() == head
    assert entry(ws, code).destination == f"{dest.url}/b"


def test_same_destination_is_a_no_op(ws, dest):
    code = create(ws, "변경 없음", f"{dest.url}/same").code
    head = ws.origin_head()
    r = update(ws, code, f"{dest.url}/same")
    assert r.returncode == 0 and r.outputs["changed"] == "false"
    assert ws.origin_head() == head


def test_push_failure_reports_and_changes_nothing(ws, dest):
    create(ws, "원격 오류 전", f"{dest.url}/a")
    before = ws.origin_head()
    hook = ws.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'remote: 거절(테스트)' >&2\nexit 1\n", encoding="utf-8")
    os.chmod(hook, 0o755)
    r = run_action(ws, "create", name="원격 오류", destination=f"{dest.url}/b")
    assert r.returncode == 1
    assert "저장소에 저장하지 못했습니다" in r.summary
    assert ws.origin_head() == before
    assert len(store.load_all(ws.work)) == 1  # 작업 폴더도 원격 상태로 되돌아감
    assert len(list((ws.work / "qr").iterdir())) == 2  # 기존 QR의 SVG·PNG만 남음
