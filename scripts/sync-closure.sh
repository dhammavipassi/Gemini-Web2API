#!/bin/bash
# Gemini Web 网关更新闭环：源码 HEAD 变化后重建（web 前端 + go 二进制）并重启 LaunchAgent。
# 用法: sync-closure.sh --check   # 只读探测（HEAD 与构建戳一致 + /readyz 健康）
#       sync-closure.sh --apply   # 必要时构建、原子替换二进制、kickstart、健康复核、写戳
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.dhammavipassi.gemini-web2api"
PORT="8007"
STAMP="$ROOT/data/.built-rev"
export PATH="/usr/local/go/bin:$HOME/.nvm/versions/node/v22.23.5/bin:/opt/homebrew/bin:$HOME/.local/bin:$PATH"

rev="$(git -C "$ROOT" rev-parse HEAD)"
built="$(cat "$STAMP" 2>/dev/null || true)"
mode="${1:---check}"

health() { curl -fsS -m 5 "http://127.0.0.1:${PORT}/readyz" | grep -q '"status":"ready"'; }

case "$mode" in
  --check)
    if [ "$rev" != "$built" ]; then echo "需要重建: built=${built:-none} head=$rev"; exit 1; fi
    if ! health; then echo "网关健康检查失败: http://127.0.0.1:${PORT}/readyz"; exit 1; fi
    echo "ok: $rev"
    ;;
  --apply)
    if [ "$rev" = "$built" ] && health; then echo "已是最新: $rev"; exit 0; fi
    echo "构建 $rev ..."
    (cd "$ROOT" && pnpm --pm-on-fail=ignore -C web install --frozen-lockfile >/dev/null && pnpm --pm-on-fail=ignore -C web build >/dev/null)
    tmp="$ROOT/bin/.gemini-web2api.tmp.$$"
    (cd "$ROOT" && go build -tags nomsgpack -trimpath -ldflags="-s -w -X github.com/Mag1cFall/Gemini-Web2API/internal/app.version=$(git describe --tags --always 2>/dev/null || echo devel)" -o "$tmp" ./cmd/gemini-web2api)
    mv "$tmp" "$ROOT/bin/gemini-web2api"
    launchctl kickstart -k "gui/$(id -u)/${LABEL}"
    ok=0
    for _ in $(seq 1 30); do if health; then ok=1; break; fi; sleep 1; done
    if [ "$ok" != 1 ]; then echo "重启后健康检查失败"; exit 1; fi
    printf '%s\n' "$rev" > "$STAMP"
    echo "重建完成并已重启: $rev"
    ;;
  *)
    echo "usage: $0 --check|--apply" >&2; exit 2 ;;
esac
