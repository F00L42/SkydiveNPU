"""SkydiveNPU's live server. No dependency on CUDA-patched vLLM."""
import argparse
import json
import os


def add_clients_argument(parser):
    def capacity(value):
        # argparse applies type, but not choices, to an environment default.
        if value not in ("1", "2", "3", "4", "5"):
            raise argparse.ArgumentTypeError("CLIENTS must be 1..5")
        return int(value)

    parser.add_argument("--clients", type=capacity, default=os.getenv("CLIENTS", "4"),
                        metavar="1..5", help="simultaneous clients (default CLIENTS or 4)")


def check_peer_capacity(path, clients):
    """Keep independent startup and text-only use, reject a known incompatible peer."""
    try:
        peer = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except ValueError:
        raise SystemExit(f"Invalid readiness file: {path}") from None
    # v2 did not advertise a capacity and supported a single active desktop.
    value = peer.get("clients", 1) if isinstance(peer, dict) else None
    if type(value) is not int or value != clients:
        raise SystemExit(f"CLIENTS does not match {path}. Start ASR and model with the same capacity.")
