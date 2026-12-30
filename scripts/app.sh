#!/usr/bin/env bash
# 审单工作台：scripts/app.sh start|stop|status   （只监听 127.0.0.1:18720，经 SSH 端口转发访问）
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${PORT:-18720}"
PID_FILE=run/api.pid
mkdir -p run logs

running() { [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; }

case "${1:-}" in
  start)
    if running; then echo "已在运行（PID $(cat "$PID_FILE")）"; exit 0; fi
    [ -d web/dist ] || (cd web && npm install --no-audit --no-fund && npm run build)
    if ss -ltn | grep -q "127.0.0.1:$PORT "; then echo "端口 $PORT 已被其他程序占用"; exit 1; fi
    # 在项目的 conda 环境里运行（APP_CONDA_ENV，默认 fin-audit）
    CONDA_BASE="${CONDA_BASE:-$(conda info --base 2>/dev/null || echo /usr/local/anaconda3)}"
    # shellcheck disable=SC1091
    source "$CONDA_BASE/etc/profile.d/conda.sh"
    conda activate "${APP_CONDA_ENV:-fin-audit}"
    # nohup 直接 exec 成 python，$! 就是服务进程本身
    CUDA_VISIBLE_DEVICES="" nohup python -m finaudit.api --port "$PORT" > logs/api.log 2>&1 < /dev/null &
    echo $! > "$PID_FILE"
    for _ in $(seq 30); do curl -sf "127.0.0.1:$PORT/api/health" > /dev/null && break; sleep 1; done
    if running; then echo "已启动（PID $(cat "$PID_FILE")），http://127.0.0.1:$PORT"; else echo "启动失败，见 logs/api.log"; exit 1; fi ;;
  stop)
    if running; then
      kill "$(cat "$PID_FILE")"
      for _ in $(seq 20); do running || break; sleep 0.5; done
      echo "已停止"
    else echo "没有在运行"; fi
    rm -f "$PID_FILE" ;;
  status)
    if running; then echo "运行中（PID $(cat "$PID_FILE")）"; curl -s "127.0.0.1:$PORT/api/health"; echo; else echo "没有在运行"; fi ;;
  *) echo "用法：$0 start|stop|status"; exit 1 ;;
esac
