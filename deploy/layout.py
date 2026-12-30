"""Package membership shared by both builders and the offline pair check."""
import hashlib

SERVER_NAME = "skydive-team-arm64.tar.gz"
CLIENT_NAME = "Skydive-Windows-x64-team.zip"
SUMS_NAME = "TEAM-SHA256SUMS"
PROTOCOL = "request-fifo-v1"

MODULES = {
    "bench": ("__init__", "parallel"),
    "client": ("__init__", "__main__", "activity", "audio", "capture", "demo", "desktop", "escape",
               "guard", "overlay", "pacing", "panel", "panel_widgets", "pixels", "reference", "session",
               "site_dialog", "strip"),
    "deploy": ("__init__", "blue", "diagnose", "portable_entry", "tunnel", "windows", "sites", "relay"),
}

SERVER = (
    "server/__init__.py", "server/check_model.py", "server/connection.py", "server/frames.py",
    "server/live.py", "server/model.py", "server/replay.py", "server/asr/__init__.py",
    "server/speech_prime.py", "server/vision_cache.py", "server/scheduler.py", "server/asr/worker.py",
    "server/asr/__main__.py", "server/asr/probe.py", "server/asr/score.py",
    "server/asr/stream.py", "server/asr/commands.tsv", "probe.py",
    "deploy/__init__.py", "deploy/gateway.py", "deploy/relay.py", "deploy/tunnel.py",
    "deploy/check_team.py", "deploy/weights.py", "deploy/weights.json", "deploy/asr-requirements.txt",
    "deploy/bootstrap.sh", "deploy/service.sh", "deploy/prepare.py", "deploy/provision.py",
    "deploy/layout.py", "deploy/release.py", "deploy/worker_identity.py", "deploy/diagnose.py",
    "third_party/FlashCUA/LICENSE", "third_party/FlashCUA/NOTICE", "third_party/README.md",
    "upstream/FlashCUA/live/prompt.txt", "upstream/FlashCUA/live/session.py",
    "upstream/FlashCUA/live/wire.py",
)
TESTS = (
    "tests/test_server.py", "tests/test_server_model.py", "tests/test_admission.py",
    "tests/test_asr.py", "tests/test_scheduler.py", "tests/test_ingress.py",
    "tests/test_voice_backpressure.py", "tests/test_vision_cache.py", "tests/test_check_team.py",
    "tests/test_worker_identity.py", "tests/test_diagnose.py",
    "upstream/FlashCUA/ril/frame_codec.py",
)
SHARED = ("upstream/FlashCUA/live/wire.py", "deploy/tunnel.py", "deploy/relay.py", "deploy/diagnose.py")
REUSED = ("deploy/weights.json", "deploy/asr-requirements.txt", "probe.py",
          "upstream/FlashCUA/live/prompt.txt", "upstream/FlashCUA/live/session.py",
          "upstream/FlashCUA/live/wire.py", "liblivenet.new")


def client_source_tag(read):
    """Short Explorer label for the packaged Python modules, not a package checksum."""
    digest = hashlib.sha256()
    for pkg, modules in sorted(MODULES.items()):
        for module in sorted(modules):
            rel = f"{pkg}/{module}.py"
            digest.update(rel.encode("ascii") + b"\0" + hashlib.sha256(read(rel)).digest())
    return "src-" + digest.hexdigest()[:12]
