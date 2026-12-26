set -eu
uname -sm
cat /etc/os-release | head -4
free -h
df -hT -x tmpfs -x overlay -x devtmpfs | head -22
command -v cargo rustc docker python3 gcc || :
npu-smi info
head -8 /usr/local/Ascend/driver/version.info || :
docker ps --format '{{.Names}} {{.Image}}' | head -35
docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep -Ei 'vllm|qwen|ascend|rust|asr' | head -50
ls -d /root/.cargo/bin/ /mnt/* /data* /opt/* /home/* /models/* 2>/dev/null | head -90
find /opt /data* /mnt /home /root/.cache /model* -maxdepth 6 -type d \( -iname '*qwen4*' -o -iname '*asr*' -o -iname '*paraformer*' -o -iname '*zipformer*' -o -iname '*funasr*' -o -iname '*qwen*vl*' \) 2>/dev/null | head -60
