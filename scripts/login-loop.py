#!/usr/bin/env python3
"""循环式 Gemini Web 账号导入 / 重登：CDP 发现登录账号 → 自动导入 → 校验有效性 → 等待下一个。

运行前提：专用登录 Chrome 已以 --remote-debugging-port 启动并打开 gemini.google.com
（加 --open-chrome 时由本脚本自动打开该窗口，完成 --expect 目标后自动关闭）；
网关管理端监听本地（默认 http://127.0.0.1:8007）。用户在 Chrome 里每登录一个 Google 账号，
脚本自动发现 → 导入 → verify → 打印结果。已存在的账号若在网关里是 auth_required /
unavailable（Cookie 失效需重登），在浏览器重新登录后同样会被重新导入并校验。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_PROFILE_DIR = str(Path.home() / ".local/share/gemini-web2api-login-profile")
# 已存在账号的重新导入冷却：避免 verify 失败后在 3 秒轮询里反复重启账号
REIMPORT_COOLDOWN_S = 120.0


def api(base: str, method: str, path: str, payload: dict | None = None, timeout: float = 30):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except ValueError:
            parsed = {"error": {"message": body[:200]}}
        return exc.code, parsed
    except (urllib.error.URLError, OSError) as exc:
        return 0, {"error": {"message": str(exc)}}


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def get_accounts(base: str) -> list[dict]:
    _, d = api(base, "GET", "/api/accounts", timeout=10)
    return d.get("accounts", [])


def wait_task(base: str, task_id: str, deadline: float):
    while time.time() < deadline:
        _, d = api(base, "GET", "/api/accounts/tasks", timeout=10)
        task = next((t for t in d.get("tasks", []) if t.get("id") == task_id), None)
        if task and task.get("state") != "running":
            return task
        time.sleep(1)
    return None


def wait_settled(base: str, account_id: str, deadline: float):
    last = None
    while time.time() < deadline:
        last = next((a for a in get_accounts(base) if a.get("account_id") == account_id), None)
        if last and last.get("state") not in ("initializing", None):
            return last
        time.sleep(1.5)
    return last


def import_account(base: str, token: str, acc: dict) -> bool:
    email = acc.get("email", "")
    code, d = api(
        base,
        "POST",
        "/api/accounts/import/browser",
        {"token": token, "accounts": [{"email": email, "auth_user": acc.get("auth_user", 0)}]},
    )
    if code not in (200, 202) or "task" not in d:
        log(f"❌ {email} 导入请求失败: {d}")
        return False
    task = wait_task(base, d["task"]["id"], time.time() + 120)
    if not task or task.get("state") != "done":
        log(f"❌ {email} 导入任务未成功: {task}")
        return False
    return True


def cdp_base(cdp: str) -> str:
    return cdp if cdp.startswith(("http://", "https://")) else f"http://{cdp}"


def cdp_reachable(cdp: str) -> bool:
    try:
        with urllib.request.urlopen(cdp_base(cdp).rstrip("/") + "/json/version", timeout=3) as resp:
            resp.read()
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def cdp_port(cdp: str) -> str:
    rest = cdp.split("://", 1)[-1].rstrip("/")
    _, _, port = rest.rpartition(":")
    if not port.isdigit():
        raise SystemExit(f"--cdp 需带端口: {cdp}")
    return port


def launch_chrome(cdp: str, profile_dir: str) -> None:
    """用专用 profile 打开独立 Chrome 窗口（--open -na 避免并入已有 Chrome 进程）。"""
    port = cdp_port(cdp)
    profile = os.path.expanduser(profile_dir)
    log(f"打开专用 Chrome 窗口 profile={profile} port={port}")
    subprocess.run(
        [
            "open",
            "-na",
            "Google Chrome",
            "--args",
            f"--user-data-dir={profile}",
            f"--remote-debugging-port={port}",
            "--no-first-run",
            "--no-default-browser-check",
            "https://gemini.google.com/app",
        ],
        check=True,
    )
    deadline = time.time() + 20
    while time.time() < deadline:
        if cdp_reachable(cdp):
            return
        time.sleep(0.5)
    raise SystemExit(f"Chrome 已启动但 CDP 不可达: {cdp}")


def close_chrome(profile_dir: str) -> None:
    profile = os.path.expanduser(profile_dir)
    subprocess.run(["pkill", "-f", f"user-data-dir={profile}"], check=False)


def pending_accounts(discovered: list[dict], accts_by_id: dict[str, dict]) -> list[tuple[dict, str]]:
    """discover 里待处理账号：未导入的新账号，或已存在但网关状态需重登的账号。"""
    pending: list[tuple[dict, str]] = []
    for acc in discovered:
        aid = acc.get("id", "")
        current = accts_by_id.get(aid) or {}
        if not acc.get("imported"):
            pending.append((acc, "new"))
        elif current.get("state") in ("auth_required", "unavailable"):
            pending.append((acc, "relogin"))
    return pending


def process_account(base: str, token: str, acc: dict, reason: str, require_pro: bool) -> bool:
    email = acc.get("email", "")
    aid = acc.get("id", "")
    if reason == "relogin":
        log(f"账号 {email} 需重登，按浏览器新登录 Cookie 重新导入…")
    else:
        log(f"发现新账号 {email} (auth_user={acc.get('auth_user')})，开始导入…")
    if not import_account(base, token, acc):
        return False
    settled = wait_settled(base, aid, time.time() + 90) or {}
    code2, d2 = api(base, "POST", f"/api/accounts/{aid}/verify", timeout=120)
    account = (d2.get("account") if code2 == 200 else None) or settled
    state = account.get("state")
    tier = account.get("tier")
    models = account.get("models") or []
    ok = state == "ready" and bool(models) and (not require_pro or tier == "pro")
    log(f"{'✅' if ok else '❌'} {email} state={state} tier={tier} models={len(models)} first={models[:4]}")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="http://127.0.0.1:8007")
    ap.add_argument("--cdp", default="127.0.0.1:19333")
    ap.add_argument("--expect", type=int, default=0, help="已就绪账号达到该数量后退出；0=一直循环")
    ap.add_argument("--interval", type=float, default=3.0)
    ap.add_argument("--once", action="store_true", help="只跑一轮后退出")
    ap.add_argument("--require-pro", action="store_true", help="要求账号档位为 pro")
    ap.add_argument("--open-chrome", action="store_true", help="CDP 未就绪时自动打开专用登录 Chrome 窗口，达成目标后关闭")
    ap.add_argument("--profile-dir", default=DEFAULT_PROFILE_DIR, help="专用登录 Chrome 的 user-data-dir")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    log(f"循环登录导入启动 base={base} cdp={args.cdp} expect={args.expect or '∞'}")

    launched = False
    if args.open_chrome and not cdp_reachable(args.cdp):
        launch_chrome(args.cdp, args.profile_dir)
        launched = True

    last_attempt: dict[str, float] = {}
    while True:
        accts = get_accounts(base)
        ready = [a for a in accts if a.get("state") == "ready"]
        log(f"已就绪 {len(ready)} 个: " + ",".join(a.get("account_id", "") for a in ready))

        code, d = api(base, "POST", "/api/accounts/import/browser/discover", {"address": args.cdp}, timeout=60)
        if code != 200:
            msg = (d.get("error") or {}).get("message", str(d))
            log(f"等待浏览器登录… ({msg})")
        else:
            token = d.get("token", "")
            accts_by_id = {a.get("account_id", ""): a for a in accts}
            pending = pending_accounts(d.get("accounts", []), accts_by_id)
            if not pending:
                log("浏览器里的登录账号均已导入，等待新登录…")
            for acc, reason in pending:
                email = acc.get("email", "")
                aid = acc.get("id", "")
                key = email or aid
                now = time.monotonic()
                if reason == "relogin" and now - last_attempt.get(key, -1e9) < REIMPORT_COOLDOWN_S:
                    continue
                if reason == "relogin":
                    last_attempt[key] = now
                process_account(base, token, acc, reason, args.require_pro)

        accts_now = get_accounts(base)
        n_ready = sum(
            1
            for a in accts_now
            if a.get("state") == "ready" and (not args.require_pro or a.get("tier") == "pro")
        )
        if args.expect and n_ready >= args.expect:
            log(f"DONE 已就绪 {n_ready}/{args.expect} 个账号")
            if launched:
                close_chrome(args.profile_dir)
                log("已关闭专用 Chrome 窗口")
            return 0
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
