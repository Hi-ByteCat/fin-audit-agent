#!/usr/bin/env bash
# 视觉大模型服务（vLLM，OpenAI 兼容接口）。
# 用法：bash scripts/vlm.sh start|stop|status
# 可用环境变量：VLM_GPU（默认 3）、VLM_PORT（默认 18710）、VLM_MODEL_DIR、VLM_CONDA_ENV（默认 fin-vlm）
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p run logs

GPU="${VLM_GPU:-3}"
PORT="${VLM_PORT:-18710}"
MODEL_DIR="${VLM_MODEL_DIR:-$HOME/models/Qwen3-VL-8B-Instruct}"
ENV_NAME="${VLM_CONDA_ENV:-fin-vlm}"
PID_FILE="run/vlm.pid"

running() { [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; }

case "${1:-}" in
  start)
    if running; then echo "已在运行（PID $(cat "$PID_FILE")）"; exit 0; fi
    used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits -i "$GPU" | tr -d ' ')
    if (( used > 2000 )); then echo "GPU $GPU 已被占用 ${used} MiB，请换一张卡（VLM_GPU=…）"; exit 1; fi
    CONDA_BASE="${CONDA_BASE:-$(conda info --base 2>/dev/null || echo /usr/local/anaconda3)}"
    # shellcheck disable=SC1091
    source "$CONDA_BASE/etc/profile.d/conda.sh"
    conda activate "$ENV_NAME"
    echo "===== $(date '+%F %T') 启动 =====" >> logs/vlm.log
    # FlashInfer 采样算子要现场编译，会用到系统里的旧 nvcc；评测用贪心解码，不需要它
    VLLM_USE_FLASHINFER_SAMPLER=0 CUDA_VISIBLE_DEVICES="$GPU" nohup vllm serve "$MODEL_DIR" --served-model-name qwen3-vl-8b \
      --host 127.0.0.1 --port "$PORT" --max-model-len 8192 --gpu-memory-utilization 0.92 \
      --limit-mm-per-prompt '{"image": 1}' --max-num-seqs 16 >> logs/vlm.log 2>&1 &
    echo $! > "$PID_FILE"
    echo "$GPU" > run/vlm.gpu
    echo -n "等待服务就绪"
    for _ in $(seq 1 180); do
      if curl -sf "http://127.0.0.1:$PORT/v1/models" >/dev/null; then echo " 完成（GPU $GPU，端口 $PORT）"; exit 0; fi
      if ! running; then echo " 进程已退出，日志末尾："; tail -20 logs/vlm.log; rm -f run/vlm.pid run/vlm.gpu; exit 1; fi
      echo -n "."; sleep 5
    done
    echo " 超时，见 logs/vlm.log"; exit 1 ;;
  stop)
    if ! running; then echo "未运行"; rm -f run/vlm.pid; exit 0; fi
    pid=$(cat "$PID_FILE")
    kill -TERM "$pid"
    for _ in $(seq 1 30); do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    kill -0 "$pid" 2>/dev/null && kill -KILL "$pid"
    rm -f run/vlm.pid run/vlm.gpu
    echo "已停止" ;;
  status)
    [[ -f run/vlm.gpu ]] && GPU=$(cat run/vlm.gpu)
    if running; then echo "运行中（PID $(cat "$PID_FILE")，GPU $GPU，端口 $PORT）"; else echo "未运行"; fi
    nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv,noheader -i "$GPU" ;;
  *) echo "用法：$0 start|stop|status"; exit 1 ;;
esac
