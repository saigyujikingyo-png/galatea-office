"""Measure cached prompt tokens across views of a synthetic order on a dedicated vLLM."""
import argparse
import json
import time
from pathlib import Path

from gpu_witness import call
from inference import messages


def shared_tokens(left, right):
    for index, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return index
    return min(len(left), len(right))


def office_view(order, desk):
    facts = [
        {"id": i + 1, "topic": f"item-{i:02}", "audience": "team",
         "author": "procurement", "confirmed": 1, "text": f"料号 P{i:03} 已核对，共 {18+i} 件。"}
        for i in range(8)
    ]
    return messages({"subject": order, "owner": desk, "facts": facts,
                     "topics": [f["topic"] for f in facts], "question": "P000 有多少件？只回答阿拉伯数字。"})


def run(port):
    rows = []
    for prime_case, other_case, order in [
        ("P314", "U314", ("shared", "different_case")),
        ("V726", "Z726", ("different_case", "shared")),
    ]:
        prime_ids = None
        for label in ("prime", *order):
            desk = "sales" if label == "prime" else "procurement"
            case = other_case if label == "different_case" else prime_case
            start = time.monotonic_ns()
            response = json.loads(call(port, "POST", "/v1/chat/completions", {
                "model": "office-qwen-nvfp4", "messages": office_view(case, desk),
                "temperature": 0, "max_tokens": 12, "return_token_ids": True,
                "chat_template_kwargs": {"enable_thinking": False},
            }))
            elapsed = time.monotonic_ns() - start
            ids = response.get("prompt_token_ids")
            usage = response["usage"]
            if (response.get("model") != "office-qwen-nvfp4" or not isinstance(ids, list)
                    or not ids or any(type(i) is not int for i in ids) or len(ids) != usage["prompt_tokens"]):
                raise ValueError("The endpoint did not return the complete actual prompt token sequence.")
            if label == "prime":
                prime_ids = ids
            detail = usage.get("prompt_tokens_details") or {}
            answer = response["choices"][0]
            cached = detail.get("cached_tokens")
            if cached is not None and (type(cached) is not int or not 0 <= cached <= len(ids)):
                raise ValueError("Invalid native cached-token count.")
            rows.append({"prime_case": prime_case, "condition": label, "request_id": response["id"],
                         "prompt_token_ids": ids, "prompt_tokens": len(ids), "same_prefix_as_prime": shared_tokens(prime_ids, ids),
                         "reported_cached_tokens": cached, "completion_tokens": usage["completion_tokens"],
                         "finish_reason": answer["finish_reason"], "answer": answer["message"]["content"],
                         "elapsed_ms": elapsed / 1e6})
    return {"rows": rows, "scope": "Six sequential requests on one installed server; this counts token reuse, not concurrent throughput."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18984)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    result = run(args.port)
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps([{k: v for k, v in row.items() if k != "prompt_token_ids"} for row in result["rows"]], ensure_ascii=False))
