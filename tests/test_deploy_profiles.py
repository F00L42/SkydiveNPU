"""Exercise the real Linux launch scripts against local argument recorders."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest


DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


@pytest.fixture(scope="module")
def bash():
    if os.name == "nt":
        default = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe"
        binary = Path(os.environ.get("CODEX_GIT_BASH", default))
        if not binary.is_file():
            pytest.skip("Git Bash unavailable")
        probe = subprocess.run([str(binary), "--noprofile", "--norc", "-c", ":"],
                               capture_output=True, timeout=10)
        if b"NtCreateDirectoryObject" in probe.stderr or probe.returncode == 0xC0000142:
            pytest.skip("MSYS startup blocked by Windows sandbox")
        probe.check_returncode()
    else:
        binary = shutil.which("bash")
        if not binary:
            pytest.skip("Bash unavailable")
    return [str(binary), "--noprofile", "--norc"]


@pytest.fixture
def launch(tmp_path, bash):
    # Run a private copy. Only the mock executables can satisfy each
    # external tool name, even on a machine with working Docker and NPUs.
    (tmp_path / "deploy").mkdir()
    for filename in ("bootstrap.sh", "service.sh", "asr-requirements.txt"):
        shutil.copyfile(DEPLOY / filename, tmp_path / "deploy" / filename)
    (tmp_path / "live.key").write_bytes(b"synthetic-only\n")
    tools = tmp_path / "mock"
    tools.mkdir()
    recorder = r"""printf '%s\0' "$@" >>calls
printf '\0' >>calls
if [[ $1 == exec && $3 == python && $4 == -c && $FAIL_CHECK == 1 ]]; then exit 3; fi
exit 0
"""
    inventory = """for i in 0 1 2 3 4 5 6 7; do
  if [[ $i != "$BUSY" ]]; then echo "No running processes found in NPU $i"; fi
done
"""
    for name, body in dict(docker=recorder, python=recorder, flock="exit 0",
                           **{"npu-smi": inventory}).items():
        script = tools / name
        script.write_bytes(("#!/bin/bash\n" + body + "\n").encode())
        script.chmod(0o700)
    wrapper = tmp_path / "launch.sh"
    wrapper.write_bytes(b"""set -eu
export PATH="$PWD/mock:/usr/bin:/bin"
for cmd in docker python npu-smi flock; do
    [[ $(type -P "$cmd") == "$PWD/mock/$cmd" ]] || exit 99
done
exec bash --noprofile --norc "$@"
""")
    calls = tmp_path / "calls"

    def run(*args, expected=0, **variables):
        calls.write_bytes(b"")
        keep = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "SYSTEMDRIVE"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env.update(variables)
        proc = subprocess.run([*bash, "launch.sh", *args], env=env, cwd=tmp_path,
                              capture_output=True, timeout=15)
        assert proc.returncode == expected, (proc.stdout, proc.stderr)
        return [block.split("\0") for block in calls.read_text("utf-8").split("\0\0") if block]

    return run


def option(args, key):
    return args[args.index(key) + 1]


def docker_environment(command):
    return dict(command[i+1].split("=", 1) for i, arg in enumerate(command) if arg == "-e")


def test_pinned_asr_dependencies():
    packages = (DEPLOY / "asr-requirements.txt").read_text("utf-8").splitlines()
    assert len(packages) == len({p.split("==")[0] for p in packages}) == 19
    assert all(p.count("==") == 1 and p.split("==")[1] for p in packages)
    assert "funasr==1.4.30" in packages and "silero-vad==6.3" in packages


def test_bootstrap_defaults_and_explicit_four_card_wheelhouse(launch, tmp_path):
    blue, _, online = launch("deploy/bootstrap.sh")
    assert option(blue, "--name") == "skydive-b3" and "ASCEND_RT_VISIBLE_DEVICES=0,1" in blue
    assert "--index-url" in online and "--no-index" not in online
    (tmp_path / "asr-wheels").mkdir()
    yellow, probe, offline = launch("deploy/bootstrap.sh", TP="4", DEVICES="4,5,6,7")
    assert option(yellow, "--name") == "skydive-b4"
    assert "ASCEND_RT_VISIBLE_DEVICES=0,1,2,3" in yellow and "SKYDIVE_TP=4" in yellow
    assert [x for x in yellow if x.startswith("--device=/dev/davinci") and x[-1].isdigit()] == [
        f"--device=/dev/davinci{i}" for i in range(4, 8)]
    assert probe[:4] == ["exec", "skydive-b4", "python", "-c"]
    assert "--no-index" in offline and "--index-url" not in offline
    assert option(offline, "--find-links") == "/app/asr-wheels"
    assert "--only-binary=:all:" in offline
    for args in (online, offline):
        assert "--no-deps" in args and option(args, "-r") == "/app/deploy/asr-requirements.txt"


@pytest.mark.parametrize("ids", ["", "0,1", "0,1,1,2", "0,1,2,03", "0,1,2,3,", "0,1,2,3,4"])
def test_bootstrap_rejects_wrong_physical_allocation(launch, ids):
    assert not launch("deploy/bootstrap.sh", TP="4", DEVICES=ids, expected=2)


def test_busy_card_and_invalid_tp_stop_before_docker(launch):
    assert not launch("deploy/bootstrap.sh", TP="4", DEVICES="4,5,6,7", BUSY="6", expected=3)
    assert not launch("deploy/service.sh", "model", TP="3", expected=2)
    assert not launch("deploy/service.sh", "model", TP="4", PROFILE="graph", expected=2)
    assert not launch("deploy/service.sh", "model", HBM_UTILIZATION="1.1", expected=2)
    assert not launch("deploy/service.sh", "_model", TP="4", SKYDIVE_TP="2", expected=3)


@pytest.mark.parametrize("settings,container,tp,run,port", [
    ({}, "skydive-b3", "2", "runs/q4", "19970"),
    ({"PROFILE": "graph"}, "skydive-graph", "2", "runs/graph", "19972"),
    ({"TP": "4"}, "skydive-b4", "4", "runs/q4", "19970"),
])
def test_model_worker_receives_requested_topology(launch, settings, container, tp, run, port):
    command = launch("deploy/service.sh", "model", **settings)[-1]
    assert command[-4:] == [container, "bash", "/app/deploy/service.sh", "_model"]
    env = docker_environment(command)
    assert "ASCEND_RT_VISIBLE_DEVICES" not in env  # inherit the bootstrap mapping, including physical 4..7
    if tp == "4":
        env["SKYDIVE_TP"] = tp
    worker, = launch("deploy/service.sh", "_model", **env)
    assert option(worker, "--tensor-parallel-size") == tp
    assert option(worker, "--data-parallel-size") == "1" and "--enable-expert-parallel" in worker
    assert option(worker, "--gpu-memory-utilization") == "0.78"
    assert option(worker, "--run") == run and option(worker, "--port") == port
    assert env["CLIENTS"] == option(worker, "--clients") == option(worker, "--max-num-seqs") == "4"
    graph = json.loads(option(worker, "--compilation-config"))
    step = 1 if settings.get("PROFILE") == "graph" else 4
    assert graph["cudagraph_capture_sizes"] == [step * i for i in range(1, 5)]
    assert json.loads(option(worker, "--engram-config")) == dict(cpu_offload=True, dp_shared_memory=False)
    if settings.get("PROFILE") == "graph":
        assert "--speculative-config" not in worker
    else:
        assert json.loads(option(worker, "--speculative-config")) == dict(method="mtp", num_speculative_tokens=3)


def test_four_card_asr_and_eager_use_same_container_and_run_directory(launch):
    settings = dict(TP="4", CONTAINER="local-b4", MTP="0", HBM_UTILIZATION="0.76")
    asr, = launch("deploy/service.sh", "asr", **settings)
    check, model = launch("deploy/service.sh", "model", **settings)
    assert asr[-4] == model[-4] == check[1] == "local-b4"
    ears, = launch("deploy/service.sh", "_asr", SKYDIVE_TP="4", **docker_environment(asr))
    worker, = launch("deploy/service.sh", "_model", SKYDIVE_TP="4", **docker_environment(model))
    assert option(ears, "--run") == option(worker, "--run") == "runs/q4"
    assert option(ears, "--clients") == option(worker, "--clients") == "4"
    assert option(ears, "--device") == "npu:0" and option(ears, "--silence-ms") == "200"
    assert option(ears, "--vad-threshold") == "0.90" and option(ears, "--vad-start-frames") == "5"
    assert "--enforce-eager" in worker and "--speculative-config" not in worker
    assert option(worker, "--gpu-memory-utilization") == check[-1] == "0.76"


@pytest.mark.parametrize("clients", [1, 2, 3, 4, 5])
def test_client_capacity_propagates_to_graph_and_speech(launch, clients):
    n = str(clients)
    workers = {}
    for mode in ("asr", "model"):
        cmd, = launch("deploy/service.sh", mode, CLIENTS=n)
        env = docker_environment(cmd)
        assert env["CLIENTS"] == n
        worker, = launch("deploy/service.sh", "_" + mode, **env)
        assert option(worker, "--clients") == n
        workers[mode] = worker
    model = workers["model"]
    assert option(model, "--max-num-seqs") == n
    assert model.index("--clients") < model.index("--") < model.index("--max-num-seqs")
    graph = json.loads(option(model, "--compilation-config"))
    assert graph["cudagraph_capture_sizes"] == [4 * i for i in range(1, clients + 1)]


@pytest.mark.parametrize("clients", ["", "0", "-1", "2.5", "6", "02", "1,2"])
def test_invalid_capacity_fails_before_launch(launch, clients):
    assert not launch("deploy/service.sh", "model", CLIENTS=clients, expected=2)


def test_activate_checks_model_asr_pids_and_legacy_capacity(tmp_path, monkeypatch):
    # Run the actual activation check without a container or Unix socket.
    script = (DEPLOY / "service.sh").read_text(encoding="utf8")
    code = script.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
    model = dict(mode="qwen4", port=19970, admission="fifo-v2", pid=11, clients=4)
    asr = dict(pid=12, clients=4)
    (tmp_path / "model.pid").write_text("11")
    (tmp_path / "asr.pid").write_text("12")

    def check(capacity=4, *extra):
        (tmp_path / "ready").write_text(json.dumps(model))
        (tmp_path / "ears.ready").write_text(json.dumps(asr))
        monkeypatch.setattr(sys, "argv", ["-", str(tmp_path), str(capacity), "19970", str(tmp_path), *extra])
        exec(code, {})

    check()
    for status, key, invalid in ((asr, "clients", 1), (model, "clients", 3),
                                 (asr, "pid", 55), (model, "pid", 10),
                                 (model, "port", 19972), (model, "port", 19970.0),
                                 (model, "admission", "legacy")):
        original = status[key]
        status[key] = invalid
        with pytest.raises(SystemExit):
            check()
        status[key] = original
    del asr["clients"], model["clients"]
    with pytest.raises(SystemExit, match="CLIENTS"):
        check()
    check(1)
    model.update(clients=8, admission="request-fifo-v1", online_limit=8, model_seqs=4, model_wait_ms=5000)
    asr.update(clients=8, admission="request-fifo-v1", audio_streams=8, asr_workers=1)
    check(8, "4", "5000")
    with pytest.raises(SystemExit):
        check(8, "5", "5000")
    asr["audio_streams"] = 4
    with pytest.raises(SystemExit):
        check(8, "4", "5000")


def test_separate_online_audio_and_turn_capacity(launch):
    options = dict(TP="4", ONLINE_LIMIT="8", MODEL_SEQS="4")
    for mode in ("model", "asr", "targets"):
        cmd = launch("deploy/service.sh", mode, **options)[-1]
        env = docker_environment(cmd)
        assert "CLIENTS" not in env
        worker, = launch("deploy/service.sh", "_" + mode, SKYDIVE_TP="4", **env)
        assert option(worker, "--clients") == "8"
        if mode == "asr":
            assert "--request-fifo" in worker
        else:
            assert option(worker, "--model-seqs") == "4"
            assert option(worker, "--model-wait-ms") == "5000"
        if mode == "model":
            assert option(worker, "--max-num-seqs") == "4"
            graph = json.loads(option(worker, "--compilation-config"))
            assert graph["cudagraph_capture_sizes"] == [4, 8, 12, 16]


@pytest.mark.parametrize("invalid", [
    dict(CLIENTS="4"), dict(ONLINE_LIMIT="17"), dict(MODEL_SEQS="9"),
    dict(MODEL_WAIT_MS="60001"), dict(ONLINE_LIMIT="0"), dict(MODEL_SEQS=""),
])
def test_invalid_team_config(launch, invalid):
    assert not launch("deploy/service.sh", "model", expected=2, **{"ONLINE_LIMIT": "8", **invalid})


def test_hbm_check_is_synchronous_and_evaluates_every_npu(launch, monkeypatch):
    check, = launch("deploy/service.sh", "model", TP="4", HBM_UTILIZATION="0.76",
                    FAIL_CHECK="1", expected=3)
    assert check[:4] == ["exec", "skydive-b4", "python", "-c"]
    assert check[-2:] == ["4", "0.76"]
    inspected = []

    def memory(i):
        inspected.append(i)
        return (75 if i == 2 else 76, 100)

    monkeypatch.setenv("SKYDIVE_TP", "4")
    monkeypatch.setattr(sys, "argv", ["-c", *check[-2:]])
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(
        npu=SimpleNamespace(device_count=lambda: 4, mem_get_info=memory)))
    monkeypatch.setitem(sys.modules, "torch_npu", SimpleNamespace())
    with pytest.raises(SystemExit, match=r"Insufficient HBM.*\[2\]"):
        exec(check[4], {"open": lambda path: io.StringIO("MemAvailable: 50000000 kB\n")})
    assert inspected == [0, 1, 2, 3]




@pytest.mark.parametrize("component", ["model", "asr", "targets"])
def test_stop_validates_component_in_the_selected_container(launch, component):
    args, = launch("deploy/service.sh", "stop", component, PROFILE="q4", TP="4")
    assert args[:5] == ["exec", "skydive-b4", "python", "-I", "-S"]
    assert args[5:] == ["/app/deploy/worker_identity.py", "stop", component, "q4"]
