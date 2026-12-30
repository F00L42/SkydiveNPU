"""Compare Win32 callback events and the 3 ms fallback, without opening a device.

One producer posts identical synthetic 20 ms PCM blocks to two driver stubs.
Times start at the synthetic buffer completion. No electronics or ASR included.
"""
import argparse
import ctypes as C
import json
import math
from pathlib import Path
import statistics
import sys
import threading
import time

from client.audio import BufferSignal, DONE, Header, Microphone


class Signal(BufferSignal):
    calls = 0

    def wait(self, header, stopped):
        self.calls += 1
        return super().wait(header, stopped)


def times(values):
    values = sorted(values)
    return dict(median=round(statistics.median(values), 3),
                p95=round(values[math.ceil(.95 * len(values))-1], 3), max=round(values[-1], 3))


class SimulatedDriver:
    """The producer owns all free headers. A stamp accompanies each one."""
    def __init__(self, event):
        self.delay, self.posted = [], {}
        self.polls = 0
        self.drained = threading.Event()
        device = self.device = Microphone(self.consume)
        if event:
            device.signal = Signal()
        else:
            original = device.stop.wait

            def poll(timeout):
                self.polls += 1
                return original(timeout)

            device.stop.wait = poll
        device.api = self
        for _ in range(8):
            buf = C.create_string_buffer(640)
            device.buffers.append(buf)
            device.headers.append(Header(C.addressof(buf), 640))
        device.worker = threading.Thread(target=device._stream, daemon=True)

    def waveInAddBuffer(self, handle, pointer, size):
        pointer._obj.flags = 0
        return 0

    def post(self, n):
        header = self.device.headers[n % 8]
        if header.flags & DONE:
            raise TimeoutError("synthetic audio ring overrun")
        C.c_uint32.from_address(header.data).value = n
        self.posted[n] = time.perf_counter_ns()
        header.recorded, header.flags = header.length, DONE
        if self.device.signal:
            self.device.signal.wake()

    def consume(self, data, end):
        at = time.perf_counter_ns()
        n = int.from_bytes(data[:4], "little")
        if n != len(self.delay) or len(data) != 640:
            raise OSError("Out-of-order playback")
        self.delay.append((at-self.posted.pop(n)) / 1e6)
        if len(self.delay) == self.count:
            self.drained.set()

    def report(self):
        return dict(chunks=len(self.delay), waits=self.device.signal.calls if self.device.signal else self.polls,
                    dispatch_ms=times(self.delay), failed=self.device.failed)


def measure(count):
    drivers = (SimulatedDriver(False), SimulatedDriver(True))
    try:
        for driver in drivers:
            driver.count = count
            driver.device.worker.start()
        start = time.perf_counter()
        for i in range(count):
            time.sleep(max(0, start + (i+1)*.020 - time.perf_counter()))
            for driver in drivers[::(-1 if i % 2 else 1)]:
                driver.post(i)
        for driver in drivers:
            if not driver.drained.wait(1) or driver.device.failed:
                raise RuntimeError("Incomplete or out-of-order synthetic stream")
        return dict(mode="Synthetic 20 ms buffers, two real Windows threads, no device or ASR",
                    duration_s=round(time.perf_counter()-start, 3), polling=drivers[0].report(),
                    event=drivers[1].report())
    finally:
        for driver in drivers:
            driver.device.close()
            if driver.device.worker.ident is not None:
                driver.device.worker.join()
            driver.device._dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, default=1200)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "win32" or not 100 <= args.chunks <= 9000 or args.out.exists():
        parser.error("Use Windows with a new output file and 100..9000 chunks")
    result = measure(args.chunks)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
