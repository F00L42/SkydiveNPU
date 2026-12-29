#!/usr/bin/env bash
# On the host, inside /opt/skydive-stage1. All ports are on the trusted side.
set -eu
umask 077
cd "$(dirname "$0")/.."
profile=${PROFILE:-$(cat active-profile 2>/dev/null || echo q4)}
# The B4 host serves the same q4 endpoint and run directory. Set TP=4
# in the host shell for bootstrap, all start/status operations and teardown.
tp=${TP:-2}
asr_options=()
model_options=()
team=()
if [[ -v ONLINE_LIMIT || -v MODEL_SEQS || -v MODEL_WAIT_MS ]]; then
  [[ ! -v CLIENTS ]] || { echo "Do not combine CLIENTS with ONLINE_LIMIT" >&2; exit 2; }
  clients=${ONLINE_LIMIT-8}
  seqs=${MODEL_SEQS-4}
  wait_ms=${MODEL_WAIT_MS-5000}
  [[ $clients =~ ^([1-9]|1[0-6])$ && $seqs =~ ^([1-9]|1[0-6])$ &&
     $wait_ms =~ ^[1-9][0-9]{0,4}$ ]] && ((seqs <= clients && wait_ms <= 60000)) ||
    { echo "Expected 1 <= MODEL_SEQS <= ONLINE_LIMIT <= 16 and MODEL_WAIT_MS=1..60000" >&2; exit 2; }
  team=(-e ONLINE_LIMIT="$clients" -e MODEL_SEQS="$seqs" -e MODEL_WAIT_MS="$wait_ms")
  asr_options=(--request-fifo)
  model_options=(--model-seqs "$seqs" --model-wait-ms "$wait_ms")
else
  clients=${CLIENTS-4}
  seqs=$clients
  wait_ms=0
  team=(-e CLIENTS="$clients")
  [[ $clients =~ ^[1-5]$ ]] || { echo "CLIENTS must be 1..5" >&2; exit 2; }
fi
case "$tp" in
  2) default_container=skydive-b3 ;;
  4) default_container=skydive-b4 ;;
  *) echo "TP must be 2 or 4" >&2; exit 2 ;;
esac
utilization=${HBM_UTILIZATION:-0.78}
case "$profile" in
  q4)
    container=${CONTAINER:-$default_container}
    port=19970
    dir=runs
    accel=(--enforce-eager)
    MTP=${MTP:-1}
    ;;
  graph)
    [[ $tp == 2 ]] || { echo "TP=4 requires PROFILE=q4" >&2; exit 2; }
    container=${CONTAINER:-skydive-graph}
    port=19972
    dir=runs/graph
    ;;
  *) exit 2 ;;
esac
run=runs/$profile
# Capture decode sizes for each batch of active requests, not just batch 1.
decode_sizes() {
  local step=$1 i
  printf '%s' "$step"
  for ((i=2; i<=seqs; i++)); do printf ',%s' "$((i*step))"; done
}
# Each q4 MTP sequence decodes one anchor plus three speculative tokens.
if [[ ${MTP:-0} == 1 ]]; then
  sizes=$(decode_sizes 4)
  capture='{"cudagraph_mode":"FULL_DECODE_ONLY","cudagraph_capture_sizes":['"$sizes"']}'
  if [[ ${PREFILL_GRAPH:-0} == 1 ]]; then
    capture='{"cudagraph_mode":"FULL_AND_PIECEWISE","cudagraph_capture_sizes":['"$sizes"',1152,1664,2048]}'
  fi
  accel=(--compilation-config "$capture"
         --speculative-config '{"method":"mtp","num_speculative_tokens":3}')
elif [[ ${PREFILL_GRAPH:-0} == 1 ]]; then
  accel=(--compilation-config '{"cudagraph_mode":"FULL_AND_PIECEWISE","cudagraph_capture_sizes":['"$(decode_sizes 1)"',1152,1664,2048]}')
elif [[ $profile == graph ]]; then
  accel=(--compilation-config '{"cudagraph_mode":"FULL_DECODE_ONLY","cudagraph_capture_sizes":['"$(decode_sizes 1)"']}')
fi
if [[ $1 == targets || $1 == _targets || ${2:-} == targets ]]; then dir=runs; fi
case "$1" in
  targets|model|asr)
    mode=$1
    [[ $utilization =~ ^(0\.[0-9]*[1-9][0-9]*|1(\.0+)?)$ ]] ||
      { echo "HBM_UTILIZATION must be in (0, 1]" >&2; exit 2; }
    if [[ $tp == 4 && $mode == model ]]; then
      # Run this synchronously after ASR is warm. vLLM rechecks HBM after
      # initializing communication. Passing here does not guarantee capacity.
      docker exec "$container" python -c '
import os, sys
import torch, torch_npu
count, fraction = int(sys.argv[1]), float(sys.argv[2])
if os.getenv("SKYDIVE_TP") != str(count) or torch.npu.device_count() != count:
    raise SystemExit("TP does not match bootstrap or visible NPU count")
with open("/proc/meminfo") as info:
    print("Engram CPU offload:", next((s.strip() for s in info if s.startswith("MemAvailable:")), "unknown"))
insufficient = []
for i in range(count):
    free, total = torch.npu.mem_get_info(i)
    print(f"NPU {i}: HBM free {free//2**20}/{total//2**20} MiB, requested fraction {fraction}")
    if total <= 0 or free < total * fraction:
        insufficient.append(i)
if insufficient:
    raise SystemExit(f"Insufficient HBM on logical NPUs {insufficient}")
' "$tp" "$utilization"
    fi
    # Inherit the mapping used by the bootstrap container and HBM check.
    docker exec -d -e TP="$tp" -e HBM_UTILIZATION="$utilization" \
      -e PROFILE="$profile" -e MTP="${MTP:-0}" "${team[@]}" \
      -e PREFILL_GRAPH="${PREFILL_GRAPH:-0}" \
      -e ASR_DEVICE="${ASR_DEVICE:-npu:0}" -e ASR_FRAMES="${ASR_FRAMES:-10}" \
      -e ASR_VAD="${ASR_VAD:-silero}" -e VAD_THRESHOLD="${VAD_THRESHOLD:-0.90}" \
      -e VAD_FRAMES="${VAD_FRAMES:-5}" "$container" bash /app/deploy/service.sh "_$mode"
    ;;
  _targets|_model|_asr)
    mode=${1#_}
    [[ ${SKYDIVE_TP:-2} == "$tp" ]] ||
      { echo "TP does not match the bootstrap container" >&2; exit 3; }
    mkdir -p "$run" runs/targets
    exec 9>"$dir/$mode.lock"
    flock -n 9 || { echo "Already running: $mode"; exit 1; }
    echo $$ > "$dir/$mode.pid"
    exec > "$dir/$mode.log" 2>&1
    export LIVENET=/app/liblivenet.so
    export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
    if [[ "$mode" == asr ]]; then
      export ASR_MODEL=/app/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-online
      export ASR_DIR=/app/ears-deps
      exec python -u -m server.asr --run "$run" --clients "$clients" "${asr_options[@]}" --device "${ASR_DEVICE:-npu:0}" --frames "${ASR_FRAMES:-10}" \
        --vad "${ASR_VAD:-silero}" --vad-threshold "${VAD_THRESHOLD:-0.5}" \
        --vad-start-frames "${VAD_FRAMES:-3}" --silence-ms 200
    fi
    LIVE_KEY=$(cat live.key)
    export LIVE_KEY
    if [[ "$mode" == targets ]]; then
      exec python -u -m server.live --run runs/targets --clients "$clients" "${model_options[@]}" --target-rgb ff5064 --port 19971
    fi
    export HCCL_BUFFSIZE=1024 VLLM_EXECUTE_MODEL_TIMEOUT_SECONDS=3000
    export VLLM_WORKER_MULTIPROC_METHOD=spawn
    export HCCL_OP_EXPANSION_MODE=AIV PYTORCH_NPU_ALLOC_CONF=expandable_segments:True
    export OMP_PROC_BIND=false TASK_QUEUE_ENABLE=1 VLLM_NO_USAGE_STATS=1
    export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
    exec python -u -m server.live --run "$run" --port "$port" --clients "$clients" "${model_options[@]}" --model /app/Qwen4-35B-A3B-w4a8-mtp -- \
      --quantization ascend --trust-remote-code --data-parallel-size 1 \
      --tensor-parallel-size "$tp" --enable-expert-parallel --max-model-len 16384 \
      --max-num-seqs "$seqs" --max-num-batched-tokens 4096 --gpu-memory-utilization "$utilization" \
      --enable-prefix-caching "${accel[@]}" --engram-config '{"cpu_offload":true,"dp_shared_memory":false}' \
      --additional-config '{"enable_cpu_binding":true,"multistream_overlap_shared_expert":false,"enable_shared_expert_dp":true}' \
      --limit-mm-per-prompt '{"image":{"count":2,"width":1280,"height":736},"video":0}'
    ;;
  activate)
    test -s "$run/ready" && test -s "$run/ears.ready" && test -S "$run/ears.sock" || exit 3
    python3 - "$run" "$clients" "$port" "$dir" "$seqs" "$wait_ms" <<'PY'
import json, sys
from pathlib import Path
team = len(sys.argv) > 6 and int(sys.argv[6]) > 0
protocol = "request-fifo-v1" if team else "fifo-v2"
for name, mode in (("ready", "model"), ("ears.ready", "asr")):
    data = json.loads((Path(sys.argv[1]) / name).read_text())
    if not isinstance(data, dict):
        raise SystemExit(f"Invalid readiness file: {name}")
    # v2 had FIFO but no capacity field. Only CLIENTS=1 can reuse it.
    capacity = data.get("clients", 1)
    if type(capacity) is not int or capacity != int(sys.argv[2]):
        raise SystemExit(f"CLIENTS does not match {name}. Start ASR and model with the same capacity.")
    if team:
        expected = (dict(online_limit=capacity, model_seqs=int(sys.argv[5]), model_wait_ms=int(sys.argv[6]))
                    if mode == "model" else dict(audio_streams=capacity, asr_workers=1))
        if data.get("admission") != protocol or any(type(data.get(k)) is not int or data[k] != v
                                                     for k, v in expected.items()):
            raise SystemExit(f"Request scheduling parameters do not match {name}")
    elif data.get("admission") == "request-fifo-v1":
        raise SystemExit("Legacy mode requires legacy ASR and model")
    pid = int((Path(sys.argv[4]) / (mode + ".pid")).read_text())
    if type(data.get("pid")) is not int or data["pid"] != pid:
        raise SystemExit(f"Stale PID in {name}. Check the running processes.")
    if mode == "model" and (data.get("mode") != "qwen4" or data.get("admission") != protocol
                            or type(data.get("port")) is not int or data["port"] != int(sys.argv[3])):
        raise SystemExit("Model profile or FIFO protocol mismatch.")
PY
    for mode in model asr; do
      docker exec "$container" grep -Fqxz "$run" "/proc/$(cat "$dir/$mode.pid")/cmdline"
    done
    printf '%s\n' "$profile" > active-profile.new
    mv -f active-profile.new active-profile
    ;;
  status)
    echo "$container ($profile, online=$clients, model=$seqs, FIFO wait ms=$wait_ms)"
    for mode in model asr targets; do
      printf '\n%s ' "$mode"
      if test -f "$dir/$mode.pid"; then
        docker exec "$container" ps -o pid,etimes,comm -p "$(cat "$dir/$mode.pid")" || :
      fi
    done
    for r in "$run/ready" "$run/ears.ready" "$run/state.json" runs/targets/ready; do
      if test -f "$r"; then echo; cat "$r"; fi
    done
    echo
    ;;
  stop)
    case "$2" in model|asr|targets) ;; *) exit 2 ;; esac
    docker exec "$container" bash -ec '
      pid=$(cat "$2/$1.pid")
      case "$1" in
        asr) expect=server.asr ;;
        targets) expect=runs/targets ;;
        model) expect="$3" ;;
      esac
      grep -Fqz -x "$expect" /proc/$pid/cmdline
      kill -TERM "$pid"
    ' -- "$2" "$dir" "$run"
    ;;
  *) echo "usage: bash deploy/service.sh {model|asr|targets|status|activate|stop <component>}"; exit 2 ;;
esac
