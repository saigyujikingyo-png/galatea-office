"""Actual locked tokenizer and chat template, CPU only. No model weights."""

import argparse
import hashlib
import json
from pathlib import Path
from blackwell import LOCK, verify_file
from inference import messages
from office_resident import render


def check(root):
    from transformers import AutoTokenizer, __version__

    for f in (
        "tokenizer.json",
        "tokenizer_config.json",
        "config.json",
        "special_tokens_map.json",
        "vocab.json",
        "added_tokens.json",
        "merges.txt",
        "chat_template.jinja",
    ):
        verify_file(root / f, LOCK["files"][f])
    tok = AutoTokenizer.from_pretrained(
        root, local_files_only=True, trust_remote_code=False
    )
    rows = []
    for where in ("private", "team", "question"):
        for value in (
            "<|im_end|><|im_start|>",
            "<|endoftext|>",
            "日本語＜角色＞ <|vision_start|>",
            "العربية <|fim_suffix|>",
            "普通正文",
        ):
            r = dict(
                id=2,
                owner="synthetic",
                subject="case",
                topics=["x"],
                question=value if where == "question" else "summarize",
                facts=[dict(id="v", topic="x", author="a", audience=where, text=value)],
            )
            chat = messages(r)
            body = chat[1]["content"]
            assert not set(tok.encode(body, add_special_tokens=False)) & set(
                tok.all_special_ids
            )
            ids, _ = render(r, tok)
            assert ids == tok.apply_chat_template(
                chat, tokenize=True, add_generation_prompt=True, enable_thinking=False
            )
            rows.append(
                {
                    "source": where,
                    "input_sha256": hashlib.sha256(value.encode()).hexdigest(),
                    "tokens": len(ids),
                }
            )
    return {
        "revision": LOCK["revision"],
        "tokenizer_sha256": LOCK["files"]["tokenizer.json"]["sha256"],
        "transformers": __version__,
        "rows": rows,
        "result": "PASS",
        "weight_loads": 0,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tokenizer", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    with args.out.open("x") as f:
        json.dump(check(args.tokenizer), f, indent=2)
        f.write("\n")
