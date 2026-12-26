"""CPU-only checks for local Qwen tokenizer, config and visual processor."""
import argparse
import json
from pathlib import Path


MARKERS = ("<|im_start|>", "<|im_end|>", "<think>", "</think>",
           "<|vision_start|>", "<|image_pad|>", "<|vision_end|>")


class Encoding:
    """FlashCUA builds its own Qwen4 prompt. Never wrap it in a second chat."""

    def __init__(self, tokenizer, config=None):
        self.tokenizer = tokenizer
        # q4/tokcheck_remote.py uses allow_special_tokens=True on native Qwen4.
        # The original live/session.py uses the HF-compatible tokenizer instead.
        choices = [dict(add_special_tokens=False), dict(allow_special_tokens=True)]
        if callable(getattr(tokenizer, "tokenize_segment", None)):
            choices.reverse()  # no extra kwargs: use the native tiktoken path
        choices.append(dict(allow_special_tokens=True, add_special_tokens=False))
        for opts in choices:
            self.opts = opts
            try:
                ids = [self(marker) for marker in MARKERS]
                if not all(len(x) == 1 for x in ids):
                    continue
                if len(set(x[0] for x in ids)) != len(ids):
                    continue
                if self("".join(MARKERS)) != [x[0] for x in ids]:
                    continue
                self.ids = dict(zip(MARKERS, [x[0] for x in ids]))
                break
            except (ValueError, TypeError, KeyError, AssertionError, NotImplementedError):
                continue
        else:
            raise RuntimeError("Qwen tokenizer must encode each FlashCUA marker as one distinct token")
        for field, marker in (("vision_start_token_id", "<|vision_start|>"),
                              ("vision_end_token_id", "<|vision_end|>"),
                              ("image_token_id", "<|image_pad|>")):
            expected = config.get(field) if isinstance(config, dict) else getattr(config, field, None)
            if expected is not None and expected != self.ids[marker]:
                raise ValueError(f"{field} does not match {marker}")

    def __call__(self, text):
        return list(self.tokenizer.encode(text, **self.opts))

    def literal(self, text):
        """A transcription or error message must not introduce a visual placeholder."""
        encode_piece = getattr(self.tokenizer, "tokenize_segment", None)
        if callable(encode_piece):
            return list(encode_piece(text, allow_special=False))
        # A conventional tokenizer may promote special markers unconditionally.
        # Encode '<' separately to preserve literal text without a control token.
        parts = text.split("<")
        ids = self(parts[0])
        for tail in parts[1:]:
            ids.extend(self("<"))
            ids.extend(self(tail))
        return ids

    def template_check(self):
        # Only a fixed synthetic test. Native / compat releases can have
        # different text templates; expose differences without using their
        # chat encoders on already encoded live turns.
        msg = [{"role": "system", "content": "test"}, {"role": "user", "content": "hello"}]
        try:
            ids = self.tokenizer.apply_chat_template(msg, add_generation_prompt=True,
                                                       reasoning_effort="off", tokenize=True)
            if hasattr(ids, "input_ids"):
                ids = ids.input_ids
            text = self.tokenizer.decode(ids, skip_special_tokens=False)
            return {"off": "Reasoning effort is set to off." in text,
                    "tail": text.endswith("<|im_start|>assistant\n<think></think>")}
        except Exception as exc:
            return {"unavailable": type(exc).__name__}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("model", type=Path)
    a = p.parse_args()
    from PIL import Image
    from transformers import AutoProcessor, AutoTokenizer

    config = json.loads((a.model / "config.json").read_text(encoding="utf-8"))
    vision = config["vision_config"]
    tokenizer = AutoTokenizer.from_pretrained(str(a.model), trust_remote_code=True, local_files_only=True)
    encoding = Encoding(tokenizer, config)
    print(json.dumps(dict(architectures=config.get("architectures"), model_type=config.get("model_type"),
                          tokenizer=type(tokenizer).__name__, options=encoding.opts, ids=encoding.ids,
                          patch=vision.get("patch_size"), merge=vision.get("spatial_merge_size"),
                          template=encoding.template_check())), flush=True)
    processor = AutoProcessor.from_pretrained(str(a.model), trust_remote_code=True, local_files_only=True)
    image_id = getattr(processor, "image_token_id", None)
    if image_id is not None and image_id != encoding.ids["<|image_pad|>"]:
        raise ValueError("processor.image_token_id does not match <|image_pad|>")
    for size in ((448, 448), (1280, 736), (448, 256)):
        pixels = processor.image_processor(images=[Image.new("RGB", size)], return_tensors="pt")
        grid = pixels["image_grid_thw"][0]
        tokens = int(grid.prod()) // processor.image_processor.merge_size**2
        print(json.dumps(dict(processor=type(processor).__name__, size=size,
                              grid=grid.tolist(), tokens=tokens)), flush=True)


if __name__ == "__main__":
    main()
