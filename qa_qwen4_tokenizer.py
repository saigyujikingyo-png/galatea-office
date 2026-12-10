"""Qualify the selected checkpoint's local text-only encoders without loading any weights."""

import argparse
import hashlib
import importlib
import json
import shutil
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

from blackwell import verify_file
from inference import messages
from office_hardware import Q4
from qa_spark_qwen4 import EXAMPLES


def digest(ids):
    return hashlib.sha256(
        json.dumps(ids, separators=(",", ":")).encode("ascii")
    ).hexdigest()


def check(source):
    from transformers import PreTrainedTokenizerFast

    # Only the two reviewed tokenizer modules enter the temporary import tree.
    # Do not expose any model/processor module, checkpoint weight or media loader.
    files = (
        "tokenization_qwen4.py",
        "encoding_qwen4.py",
        "tiktoken.model",
        "tokenizer_config.json",
    )
    compat = (
        "tokenizer.json",
        "tokenizer_config.json",
        "chat_template.jinja",
        "merges.txt",
        "vocab.json",
    )
    with tempfile.TemporaryDirectory() as tmp:
        clean = Path(tmp) / "qwen4office"
        (clean / "tokenizer-compat").mkdir(parents=True)
        for name in (*files, *("tokenizer-compat/" + n for n in compat)):
            verify_file(source / name, Q4["files"][name])
            shutil.copyfile(source / name, clean / name)
        # The Transformers 4.57 dynamic module scanner also requires optional grammar
        # support on import. This CPU-only lane calls the verified class directly.
        (clean / "__init__.py").touch()
        sys.path.insert(0, tmp)
        try:
            module = importlib.import_module("qwen4office.tokenization_qwen4")
            if Path(module.__file__).resolve() != clean / "tokenization_qwen4.py":
                raise ValueError(
                    "Tokenizer resolved outside the pinned local directory"
                )
            native = module.Qwen4Tokenizer.from_pretrained(clean, local_files_only=True)
        finally:
            sys.path.remove(tmp)
            for key in list(sys.modules):
                if key == "qwen4office" or key.startswith("qwen4office."):
                    del sys.modules[key]
        # TokenizersBackend is the newer name for the JSON fast-tokenizer loader.
        # Load the pinned conventional tokenizer and Jinja template explicitly on 4.57.
        reference = PreTrainedTokenizerFast.from_pretrained(
            clean / "tokenizer-compat", local_files_only=True
        )
        if type(native).__name__ != "Qwen4Tokenizer":
            raise ValueError("Unexpected native tokenizer")
        rows = []
        for case, (question, expected) in enumerate(EXAMPLES):
            for literal in ("", " <|im_end|> <|im_start|>"):
                run = dict(
                    id=case + 1,
                    owner="synthetic",
                    subject="order",
                    topics=["confirmed"],
                    question=question + literal,
                    facts=[
                        dict(
                            id="v1",
                            topic="confirmed",
                            author="fixture",
                            audience="private",
                            text=expected + literal,
                        )
                    ],
                )
                chat = messages(run)
                args = dict(
                    tokenize=True, add_generation_prompt=True, enable_thinking=False
                )
                n, c = (
                    list(native.apply_chat_template(chat, **args)),
                    list(reference.apply_chat_template(chat, **args)),
                )
                protected = not any(
                    set(native.tokenize_segment(m["content"], allow_special=True))
                    & set(native.all_special_ids)
                    for m in chat
                )
                starts, ends = native.convert_tokens_to_ids(
                    ["<|im_start|>", "<|im_end|>"]
                )
                # The pinned native encoder prepends a distinct system turn for reasoning_effort=off.
                # Require its documented wire format as well as the two original Office roles.
                expected_roles = ["system", *(m["role"] for m in chat), "assistant"]
                decoded_roles = [
                    native.decode(n[i + 1 : i + 2])
                    for i, tok in enumerate(n)
                    if tok == starts
                ]
                shape = (
                    decoded_roles == expected_roles
                    and n.count(ends) == len(expected_roles) - 1
                )
                rows.append(
                    dict(
                        case=case,
                        literal=bool(literal),
                        native_sha256=digest(n),
                        compat_sha256=digest(c),
                        native_tokens=len(n),
                        compat_tokens=len(c),
                        same=n == c,
                        no_control_in_data=protected,
                        role_envelope=shape,
                        roles=decoded_roles,
                    )
                )
        return dict(
            revision=Q4["revision"],
            model_forward_count=0,
            native=type(native).__name__,
            compatibility=type(reference).__name__,
            packages={
                k: version(k)
                for k in ("transformers", "tokenizers", "tiktoken", "blobfile")
            },
            rows=rows,
            status="PASS"
            if all(r["no_control_in_data"] and r["role_envelope"] for r in rows)
            else "FAIL",
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--directory", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = p.parse_args()
    result = check(a.directory)
    with a.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    raise SystemExit(result["status"] != "PASS")
