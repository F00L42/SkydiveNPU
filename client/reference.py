"""Use the pinned wire codec and RIL reader unchanged on both ends."""
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
# Keep logs and preferences beside the portable launcher, outside the runtime.
_base = Path(sys.executable).resolve().parent
ROOT = _base if APP == _base / "runtime" / "app" else APP
FLASH = APP / "upstream" / "FlashCUA"
# Keep our packages ahead of live/client.py and live/server.py. A Windows
# spawned process also inherits this path before importing its entry point.
sys.path[:0] = [str(APP), str(FLASH / "live"), str(FLASH / "ril")]
import wire  # noqa: E402, F401
from frame_codec import delta_frame  # noqa: E402, F401
from ril import MODIFIERS, Reader, character, problem  # noqa: E402, F401

DLL = FLASH / "live" / "net" / "target" / "release" / "livenet.dll"
