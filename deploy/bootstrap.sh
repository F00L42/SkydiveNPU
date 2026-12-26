#!/usr/bin/env bash
# Run once on the assigned A2 host, from /opt/skydive-stage1. No existing
# container, Python environment, driver or host networking settings are modified.
set -eu
umask 077
cd "$(dirname "$0")/.."
root=$(pwd -P)
image=${IMAGE:-quay.io/ascend/vllm-ascend@sha256:ae75908c842954031d3f13fc15501e8c943e58eeb1d8473a0d8861ec6414bda0}
tp=${TP:-2}
case "$tp" in
  2) container=${CONTAINER:-skydive-b3}; ids=${DEVICES:-0,1}; visible=0,1 ;;
  4) container=${CONTAINER:-skydive-b4}; ids=${DEVICES:-}; visible=0,1,2,3 ;;
  *) echo "TP must be 2 or 4" >&2; exit 2 ;;
esac
# Physical IDs must be allocated explicitly for a new four-device installation.
[[ $ids =~ ^(0|[1-9][0-9]*)(,(0|[1-9][0-9]*))*$ ]] ||
  { echo "Set DEVICES to $tp allocated physical NPU IDs" >&2; exit 2; }
IFS=, read -ra devices <<< "$ids"
[[ ${#devices[@]} == "$tp" ]] || { echo "DEVICES must match TP=$tp" >&2; exit 2; }
declare -A seen=()
for i in "${devices[@]}"; do
    [[ -z ${seen[$i]:-} ]] || { echo "Duplicate device $i" >&2; exit 2; }
    seen[$i]=1
done
map=()
test -s deploy/asr-requirements.txt || { echo "Missing deploy/asr-requirements.txt" >&2; exit 2; }
report=$(npu-smi info)
for i in "${devices[@]}"; do
    grep -Eq "No running processes found in NPU $i([[:space:]]|$)" <<< "$report" ||
      { echo "Device $i busy or unable to verify"; exit 3; }
    map+=(--device="/dev/davinci$i")
done
docker run -d --name "$container" --network host --shm-size=48g \
  "${map[@]}" --device=/dev/davinci_manager --device=/dev/devmm_svm --device=/dev/hisi_hdc \
  -v /usr/local/Ascend/driver:/usr/local/Ascend/driver:ro -v /usr/local/dcmi:/usr/local/dcmi:ro \
  -v /usr/local/bin/npu-smi:/usr/local/bin/npu-smi:ro -v /etc/ascend_install.info:/etc/ascend_install.info:ro \
  -v "$root:/app" -w /app -e ASCEND_RT_VISIBLE_DEVICES="$visible" -e SKYDIVE_TP="$tp" \
  --entrypoint /bin/bash "$image" -c 'exec sleep infinity'
docker exec "$container" python -c 'import os, torch, torch_npu
count = int(os.environ["SKYDIVE_TP"])
if torch.npu.device_count() != count:
    raise SystemExit("Unexpected NPU count")
for i in range(count):
    print(torch.ones(1, device=f"npu:{i}"))
import cann_ops_transformer
from vllm_ascend.ops.gbsa import generic_block_sparse_attention'
if [[ -d "$root/asr-wheels" ]]; then
  # The project root is mounted at /app. An incomplete bundle must fail offline.
  source_args=(--no-index --find-links /app/asr-wheels --only-binary=:all:)
else
  source_args=(--index-url https://mirrors.huaweicloud.com/repository/pypi/simple --retries 3 --timeout 40)
fi
docker exec "$container" python -m pip install --no-deps --target /app/ears-deps \
  "${source_args[@]}" -r /app/deploy/asr-requirements.txt
