"""Test image grounding without capturing the desktop or executing input."""
import argparse
import base64
import io
import json
import re
import time

import httpx
from PIL import Image, ImageDraw


def sample(size, right):
    w, h = map(int, size.split("x"))
    x, y, r = (3*w//4 if right else w//4), h//2, min(w, h)//12
    box = (x-r, y-r, x+r, y+r)
    canvas = Image.new("RGB", (w, h), "white")
    ImageDraw.Draw(canvas).rectangle(box, fill="red")
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    return url, box


def hit(text, size, box):
    match = re.fullmatch(r"«click!([0-9]{1,3}),([0-9]{1,3})»", text.strip())
    if not match:
        return False
    x, y = [round(int(c)*(int(s)-1)/999) for c, s in zip(match.groups(), size.split("x"))]
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:18440/v1")
    parser.add_argument("--model", default="Qwen4-35B-A3B")
    parser.add_argument("--size", choices=["448x448", "1024x576", "1280x736", "1920x1088"],
                        default="448x448")
    args = parser.parse_args()
    ok = True
    with httpx.Client(base_url=args.url, timeout=120, trust_env=False) as client:
        for right in (False, True):
            url, box = sample(args.size, right)
            content = [
                {"type": "image_url", "image_url": {"url": url}},
                {"type": "text", "text": "Click the center of the red square. Use normalized "
                 "integer coordinates 0 to 999 from top left. Output only «click!X,Y»."},
            ]
            start = time.perf_counter()
            response = client.post("chat/completions", json={
                "model": args.model, "messages": [{"role": "user", "content": content}],
                "temperature": 0, "max_tokens": 128,
                "chat_template_kwargs": {"enable_thinking": False},
            })
            elapsed = round(1000*(time.perf_counter()-start), 1)
            response.raise_for_status()
            choice = response.json()["choices"][0]
            text = choice["message"]["content"] or ""
            passed = hit(text, args.size, box) and choice["finish_reason"] == "stop"
            ok &= passed
            print(json.dumps(dict(size=args.size, right=right, passed=passed,
                                  http_ms=elapsed, output=text, finish=choice["finish_reason"])))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
