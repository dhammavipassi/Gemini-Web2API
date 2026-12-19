#!/usr/bin/env python3
"""循环式 Gemini Web 账号导入：CDP 发现登录账号 → 自动导入 → 校验有效性 → 等待下一个。

运行前提：专用登录 Chrome 已以 --remote-debugging-port 启动并打开 gemini.google.com；
网关管理端监听本地（默认 http://127.0.0.1:8007）。用户在 Chrome 里每登录一个 Google 账号，
脚本自动发现 → 导入 → verify → 打印结果；已就绪账号数达到 --expect 时退出（0 表示一直循环）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request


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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default="http://127.0.0.1:8007")
    ap.add_argument("--cdp", default="127.0.0.1:19333")
    ap.add_argument("--expect", type=int, default=0, help="已就绪账号达到该数量后退出；0=一直循环")
    ap.add_argument("--interval", type=float, default=3.0)
    ap.add_argument("--once", action="store_true", help="只跑一轮后退出")
    ap.add_argument("--require-pro", action="store_true", help="要求账号档位为 pro")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    log(f"循环登录导入启动 base={base} cdp={args.cdp} expect={args.expect or '∞'}")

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
            pending = [a for a in d.get("accounts", []) if not a.get("imported")]
            if not pending:
                log("浏览器里的登录账号均已导入，等待新登录…")
            for acc in pending:
                email = acc.get("email", "")
                aid = acc.get("id", "")
                log(f"发现新账号 {email} (auth_user={acc.get('auth_user')})，开始导入…")
                if not import_account(base, token, acc):
                    continue
                settled = wait_settled(base, aid, time.time() + 90) or {}
                code2, d2 = api(base, "POST", f"/api/accounts/{aid}/verify", timeout=120)
                account = (d2.get("account") if code2 == 200 else None) or settled
                state = account.get("state")
                tier = account.get("tier")
                models = account.get("models") or []
                ok = state == "ready" and bool(models) and (not args.require_pro or tier == "pro")
                log(f"{'✅' if ok else '❌'} {email} state={state} tier={tier} models={len(models)} first={models[:4]}")

        accts_now = get_accounts(base)
        n_ready = sum(
            1
            for a in accts_now
            if a.get("state") == "ready" and (not args.require_pro or a.get("tier") == "pro")
        )
        if args.expect and n_ready >= args.expect:
            log(f"DONE 已就绪 {n_ready}/{args.expect} 个账号")
            return 0
        if args.once:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
