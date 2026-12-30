"""Run real archived client/server Python modules over ordered memory queues.

This specifically tests connection-level FIFO. QUIC, SSH, physical inputs,
Unix sockets, ASR and the inference engine are outside this experiment.
"""
import argparse
import asyncio
from collections import Counter
import json
import os
from pathlib import Path, PurePosixPath
import queue
import re
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
from unittest.mock import patch
import zipfile


V3_CLIENT = "Skydive-Windows-x64-v3.zip"
V3_SERVER = "skydive-b4-v3.tar.gz"
V3_SHA = "2be64ff4697d78d8c70462efd6d07d7bb80e44d2b190452a3c70b38ac621c14f"
# Order is fixed. Reverse the input modes in the second half of each width.
PROFILES = ("T", "V", "TVTV", "VTVT", "TVTVT", "VTVTV")
CELLS = ("v3-v3", "current-v3", "v3-current", "current-current")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def install(root, name, payload):
    path = PurePosixPath(name)
    require(re.fullmatch(r"[a-zA-Z0-9_/]+\.py", name) and not path.is_absolute()
            and path.parts[0] in {"client", "server", "bench", "deploy", "upstream"}
            and len(payload) < 2**20, "expected a package source file")
    target = root/path
    require(target.resolve().is_relative_to(root.resolve()), "unexpected destination")
    if target.exists():
        require(path.parts[0] == "upstream" and target.read_bytes() == payload, "different wire codec")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as out:
        out.write(payload)


def prepare(folder, client, server):
    folder.mkdir()
    prefix = "Skydive/runtime/app/"
    with zipfile.ZipFile(client) as z:
        for entry in z.infolist():
            if entry.filename.startswith(prefix) and entry.filename.endswith(".py"):
                install(folder, entry.filename[len(prefix):], z.read(entry))
    with tarfile.open(server, "r:gz") as t:
        for entry in t:
            if entry.name.startswith(("server/", "upstream/")) and entry.name.endswith(".py"):
                require(entry.isfile() and entry.size < 2**20, "bad server member")
                install(folder, entry.name, t.extractfile(entry).read())


class Channel:
    """Keep whole wire packets. Count any media sent before a slot is granted."""
    def __init__(self, wire, client):
        self.wire, self.client = wire, client
        self.rx = queue.Queue()
        self.sent = Counter()
        self.closed = self.granted = False
        self.early = self.queued = self.repeated = 0
        self.frames = []

    @classmethod
    def pair(cls, wire):
        a, b = cls(wire, True), cls(wire, False)
        a.peer, b.peer = b, a
        return a, b

    def send(self, kind, packet):
        if self.closed or self.peer.closed:
            raise ConnectionError
        wire = self.wire
        self.sent[kind] += 1
        if self.client:
            control_text = kind == wire.CTRL and "say" in json.loads(packet)
            if not self.granted and (control_text or kind in (wire.FRAME, wire.SAY, wire.AUDIO)):
                self.early += 1
            if kind == wire.FRAME:
                n, _, base, _, _, acted, *_ = wire.parse_frame(packet)
                self.frames.append((n, base, acted))
        elif kind == wire.LOG:
            log = json.loads(packet)
            if "queue" in log:
                self.peer.queued += 1
            if "units" in log:
                self.peer.granted = True
        self.peer.rx.put((kind, packet))
        # Duplicate each final cumulative TOKENS packet, including completions.
        if kind == wire.TOKENS and not self.client and wire.parse_tokens(packet)[-1][2]:
            self.peer.rx.put((kind, packet))
            self.repeated += 1

    def waiting(self):
        return False

    def rtt(self):
        return 1.

    def recv(self, timeout_ms):
        if self.closed:
            raise ConnectionError
        try:
            item = self.rx.get(timeout=timeout_ms/1000)
        except queue.Empty:
            return None
        if item is None:
            raise ConnectionError
        return item

    def close(self):
        if not self.closed:
            self.closed = True
            self.rx.put(None)
            self.peer.rx.put(None)


class ClipStream:
    """Check all the PCM samples from Ears, then supply a scripted sentence."""
    def __init__(self, clips):
        self.reader = asyncio.StreamReader()
        self.transport = self
        self.clips = clips
        self.started = self.closed = False
        self.samples = bytearray()
        self.complete = self.packets = 0

    def get_write_buffer_size(self):
        return 0

    def write(self, packet):
        if not self.started:
            require(packet == bytes(4), "missing stream reset")
            self.started = True
            return
        size, end = struct.unpack_from("<Id", packet)
        require(len(packet) == 652 and size == 648 and not self.closed, "wrong audio chunk")
        self.samples.extend(packet[12:])
        self.packets += 1
        if len(self.samples) in self.clips:
            text = self.clips[len(self.samples)].get(bytes(self.samples))
            if text:
                self.complete += 1
                self.samples.clear()
                message = dict(sentence=text, end=end, last=end-1000)
                self.reader.feed_data((json.dumps(message)+"\n").encode())
        require(len(self.samples) < max(self.clips), "audio did not match a complete clip")

    def close(self):
        self.closed = True
        self.reader.feed_eof()


def load_clips(audio, clip, labels):
    result = {}
    for slot in range(1, 6):
        data, _ = clip(audio/f"{slot}.wav")
        bucket = result.setdefault(len(data), {})
        require(data not in bucket and len(data) % 640 == 0, "expected five distinct clips")
        bucket[data] = "请点击" + labels[slot-1] + "按钮。"
    return result


def policy(replay, board):
    import numpy as np
    from PIL import ImageColor

    class Reading(replay):
        def __init__(self, link, record):
            super().__init__(link, record, [])
            self.target = None

        def _say(self, t, stamp, text):
            indexes = [i for i, label in enumerate(board.LABELS[:5]) if label in text]
            require(len(indexes) == 1, "ambiguous target")
            self.target = ImageColor.getrgb(board.COLORS[indexes[0]])
            self.earliest = stamp
            super()._say(t, stamp, text)

        def program(self, f):
            # Replay itself only checks action progress. Do not ask a client
            # to execute from a picture taken before the instruction ended.
            if f.t < self.earliest:
                return None
            # Read the color from the decoded border. The slot number and
            # target position are not arguments to this policy.
            pixels = np.frombuffer(f.raw, np.uint8).reshape(f.h, f.w, 3)
            found = []
            for x, y, r, b in board.BOXES:
                if tuple(pixels[y+2, x+40]) == self.target:
                    found.append((x, y, r, b))
            require(len(found) == 1, "target not on board")
            x, y, r, b = found[0]
            cx, cy = (x+r)//2, (y+b)//2
            marked = tuple(pixels[cy, x+30]) == self.target
            if self.index == 0 and not marked:
                return f"«click!{cx},{cy}»"
            if self.index == 1 and marked:
                return '«done!"OK"»'
            return '«fail!"inconsistent board"»'

    return Reading


async def trial(home, audio, modes, rounds):
    from bench import parallel
    from client.session import wire
    from server import live

    require(live.wire is wire, "expected identical archived wire codec")
    n = len(modes)
    home.mkdir()
    (home/"ears.sock").touch()
    clips = load_clips(audio, parallel.clip, parallel.LABELS)
    streams = []
    ports = {}
    probes = []
    endpoints = []
    running = []

    async def audio_connection(path):
        require(Path(path) == home/"ears.sock", "unexpected ASR endpoint")
        stream = ClipStream(clips)
        streams.append(stream)
        return stream.reader, stream

    class InMemory:
        def __init__(self, unused):
            pass

        def connect(self, endpoint):
            return ports[endpoint]

    for slot, mode in enumerate(modes, 1):
        folder = home/str(slot)
        plan = dict(slot=slot, rounds=rounds, go=str(folder/"go.json"), timeout=15)
        if mode == "V":
            plan["wav"] = str(audio/f"{slot}.wav")
        probe = parallel.Probe(plan, folder)
        require(probe.hands is probe.desk and type(probe.desk) is parallel.Board, "synthetic input only")
        probe.relay = f"127.0.0.1:{11000+slot}"
        front, back = Channel.pair(wire)
        ports[probe.relay] = front
        endpoints.append(back)
        probes.append(probe)

    admission = live.Admission(home, policy(live.Replay, parallel), clients=4)
    waiting = 0
    limit = asyncio.get_running_loop().time() + 20 + 12*rounds
    with (patch.object(wire, "Net", InMemory),
          patch.object(asyncio, "open_unix_connection", audio_connection, create=True),
          patch.dict(os.environ, LIVE_KEY="synthetic-memory-only")):
        try:
            # Put slot 5 behind four owners before anyone can finish.
            for back in endpoints:
                await admission.update(back)
            require(len(admission.sessions) == min(4, n) and len(admission.waiters) == max(0, n-4),
                    "wrong initial capacity")
            for probe in probes:
                running.append(asyncio.create_task(asyncio.to_thread(probe.run)))
            while not all(t.done() for t in running) or admission.sessions or admission.waiters:
                if asyncio.get_running_loop().time() > limit:
                    raise TimeoutError("incomplete legacy session")
                waiting = max(waiting, len(admission.waiters))
                for probe in probes:
                    if (probe.out/"ready.json").exists() and not (probe.out/"go.json").exists():
                        parallel.publish(probe.out/"go.json", dict(at=time.time()+.06))
                await admission.update()
                await asyncio.sleep(.01)
        finally:
            for probe in probes:
                probe.close()
            await admission.close()
            for back in endpoints:
                back.close()
            results = await asyncio.gather(*running, return_exceptions=True)
    require(len(results) == n and all(status == "done" for status in results),
            "legacy session failed: " + ",".join(r if type(r) is str and r in {
                "done", "timeout", "barrier_timeout", "disconnected", "error", "fail",
                "stopped", "server_error", "asr_error", "stuck"
            } else "unexpected" for r in results))
    require(len(streams) == modes.count("V") and all(s.complete == rounds and s.closed and not s.samples
                                                     for s in streams), "incomplete PCM")
    require(waiting == max(0, n-4), "queue not exercised")
    channels = list(ports.values())
    frames = packets = duplicates = 0
    for i, (probe, front, status) in enumerate(zip(probes, channels, results, strict=True)):
        report = probe.report(status)
        expected = "wav" if modes[i] == "V" else "text"
        require(report["ok"] and not report["rejects"] and len(report["rounds"]) == rounds
                and all(r["ok"] and r["hits"] == r["clicks"] == 1 and not r["wrong"]
                        and r["mode"] == expected and r["heard_count"] == int(expected == "wav")
                        for r in report["rounds"]), "invalid board result")
        require(front.granted and front.closed and front.peer.closed and not front.early
                and bool(front.queued) == (i >= 4), "unexpected media before grant or wrong queue order")
        require(front.frames[0] == (0, wire.NONE, 0) and front.frames[-1][2] == 2*rounds and
                [f[0] for f in front.frames] == list(range(len(front.frames))), "invalid frame chain")
        require(front.sent[wire.SAY] == (rounds if expected == "text" else 0), "unexpected text send")
        require(front.peer.repeated == 2*rounds, "missing repeated TOKENS")
        frames += len(front.frames)
        packets += front.sent[wire.AUDIO]
        duplicates += front.peer.repeated
    require(packets == sum(s.packets for s in streams), "lost audio packet")
    events = Counter()
    for line in (home/"events.jsonl").read_bytes().splitlines():
        events[json.loads(line)["kind"]] += 1
    require(events["connect"] == events["disconnect"] == n and
            events["action"] == events["did"] == 2*n*rounds and
            events["say"] == modes.count("T")*rounds and events["heard"] == modes.count("V")*rounds
            and not sum(events[k] for k in ("failed", "client_error", "asr_unavailable", "stop")),
            "server events disagree")
    return dict(profile=modes, rounds=rounds, clients=n, promoted=waiting, frames=frames,
                text=events["say"], wav=events["heard"], correct=n*rounds, replies=events["action"],
                did=events["did"], duplicate_packets=duplicates, audio_packets=packets,
                before_grant=sum(c.early for c in channels), closed=events["disconnect"])


async def inside(folder, audio, rounds):
    sys.path.insert(0, str(folder/"sources"))
    from bench import parallel
    from client import session
    from server import live, connection, replay

    for module in (parallel, session, live, connection, replay, session.wire):
        require(Path(module.__file__).resolve().is_relative_to(folder/"sources"), "unexpected import")
    results = []
    for modes in PROFILES:
        print("profile", modes, flush=True)
        results.append(await trial(folder/modes, audio, modes, rounds))
    (folder/"result.json").write_text(json.dumps(results, allow_nan=False), "utf8")


def total(rows, rounds):
    fields = {"clients", "promoted", "frames", "text", "wav", "correct", "replies", "did",
              "duplicate_packets", "audio_packets", "before_grant", "closed"}
    require(type(rounds) is int and 1 <= rounds <= 20, "unexpected round count")
    require([row["profile"] for row in rows] == list(PROFILES), "missing legacy profile")
    summary = Counter()
    for row in rows:
        profile = row["profile"]
        n = len(profile)
        require(set(row) == fields | {"profile", "rounds"} and
                all(type(row[k]) is int and row[k] >= 0 for k in fields | {"rounds"}),
                "expected fixed legacy counts")
        require(row["clients"] == row["closed"] == n and row["rounds"] == rounds and
                row["correct"] == n*rounds and row["text"] == profile.count("T")*rounds and
                row["wav"] == profile.count("V")*rounds and row["before_grant"] == 0 and
                row["replies"] == row["did"] == row["duplicate_packets"] == 2*n*rounds and
                row["promoted"] == max(0, n-4) and row["frames"] > 2*n*rounds and
                (row["audio_packets"] > 0) == ("V" in profile), "inconsistent legacy measurements")
        summary.update({k: row[k] for k in sorted(fields)})
    return dict(summary)


def run(v3, kit_dir, audio, out, rounds):
    from bench import windows_offline
    from deploy import kit, layout, release

    require(1 <= rounds <= 20, "choose 1..20 rounds")
    archived = {V3_CLIENT: V3_SHA, V3_SERVER: kit.V3}
    for name, digest in archived.items():
        item = v3/name
        require(not item.is_symlink() and release.digest(item) == digest, "unexpected v3 package")
    current = windows_offline.source_check(kit_dir)
    out.mkdir(parents=True, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("SKYDIVE_", "BLUE_", "LIVE_", "LIVENET", "PYTHON", "ASR_"))}
    cells = {}
    for cell in CELLS:
        print("legacy", cell, rounds, flush=True)
        client, server = cell.split("-")
        front = v3/V3_CLIENT if client == "v3" else kit_dir/layout.CLIENT_NAME
        back = v3/V3_SERVER if server == "v3" else kit_dir/layout.SERVER_NAME
        with tempfile.TemporaryDirectory(dir=out) as temp:
            folder = Path(temp)
            prepare(folder/"sources", front, back)
            subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--cell",
                            str(folder), str(audio), str(rounds)], env=env, check=True, timeout=90+90*rounds)
            rows = json.loads((folder/"result.json").read_bytes())
        cells[cell] = dict(totals=total(rows, rounds), profiles=rows)
        print("verified", cell, cells[cell]["totals"]["correct"], "tasks", flush=True)
    require(windows_offline.source_check(kit_dir) == current and all(
        release.digest(v3/name) == digest for name, digest in archived.items()), "source changed")
    result = dict(schema="legacy-compatibility-v1", client_first=True, rounds=rounds,
                  scope="archived Python, memory queues, synthetic input, PCM match and board replay",
                  legacy=archived, packages=current, cells=cells)
    with (out/"legacy-compatibility-v1.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "--cell" and sys.flags.isolated:
        asyncio.run(inside(Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])))
        return
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--v3", type=Path, required=True, help="directory with original v3 archives")
    p.add_argument("--kit", type=Path, required=True, help="trusted local kit built from this source")
    p.add_argument("--audio", type=Path, required=True, help="board-audio from bench.windows_offline")
    p.add_argument("--rounds", type=int, default=6)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    run(a.v3.resolve(), a.kit.resolve(), a.audio.resolve(), a.out.absolute(), a.rounds)


if __name__ == "__main__":
    main()
