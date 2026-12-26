import base64
import io

from PIL import Image
from probe import sample, hit


def test_grounding():
    for right in (False, True):
        url, box = sample("1280x736", right)
        image = Image.open(io.BytesIO(base64.b64decode(url.split(",")[1])))
        assert image.getpixel((960 if right else 320, 368)) == (255, 0, 0)
        assert hit("«click!750,500»", "1280x736", box) == right
        assert hit("«click!250,500»", "1280x736", box) != right
        for bad in ("«click!1000,500»", "«click!250,500»«click!750,500»", ""):
            assert not hit(bad, "1280x736", box)
