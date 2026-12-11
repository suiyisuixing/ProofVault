#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export WEWE_RSS_RUNTIME_DIR="${WEWE_RSS_RUNTIME_DIR:-$project_dir/.proofvault/wewe-rss}"
service_project="${WEWE_RSS_PROJECT:-proofvault-wewe-rss}"
compose=(docker compose --env-file /dev/null -p "$service_project" -f "$project_dir/deploy/wewe-rss/docker-compose.wewe-rss.yml")
port="${WEWE_RSS_PORT:-4000}"

case "${1:-}" in
  start)
    umask 077
    mkdir -p -- "$WEWE_RSS_RUNTIME_DIR/data"
    if [[ ! -f "$WEWE_RSS_RUNTIME_DIR/auth.env" ]]; then
      (set -o noclobber; printf 'AUTH_CODE=%s\n' "$(openssl rand -hex 24)" > "$WEWE_RSS_RUNTIME_DIR/auth.env")
    fi
    "${compose[@]}" up -d --wait --wait-timeout 90
    printf 'WeWe-RSS 管理界面 http://127.0.0.1:%s/dash\n' "$port"
    ;;
  stop)
    if [[ -f "$WEWE_RSS_RUNTIME_DIR/auth.env" ]]; then
      "${compose[@]}" down
    fi
    ;;
  status)
    if [[ -f "$WEWE_RSS_RUNTIME_DIR/auth.env" ]]; then
      "${compose[@]}" ps
    else
      printf 'WeWe-RSS 尚未初始化本地数据目录。\n'
    fi
    ;;
  copy-auth-code)
    if [[ ! -f "$WEWE_RSS_RUNTIME_DIR/auth.env" ]]; then
      printf '请先启动 WeWe-RSS。\n' >&2
      exit 1
    fi
    if ! command -v pbcopy >/dev/null 2>&1; then
      printf '此命令需要 macOS 的 pbcopy。\n' >&2
      exit 1
    fi
    cut -d= -f2- "$WEWE_RSS_RUNTIME_DIR/auth.env" | tr -d '\n' | pbcopy
    printf '本机管理码已复制到剪贴板。\n'
    ;;
  *)
    printf '用法 %s {start|stop|status|copy-auth-code}\n' "$0" >&2
    exit 2
    ;;
esac
