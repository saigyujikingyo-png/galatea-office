"""Read the locked safetensors headers and index. These are disk bytes, not VRAM measurements."""

import argparse
import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blackwell import verify_file
from office_hardware import Q4


def inspect(root):
    names = Q4["files"]
    idx = "model.safetensors.index.json"
    verify_file(root / idx, names[idx])
    index = json.loads((root / idx).read_bytes())
    actual, groups, types = {}, collections.Counter(), collections.Counter()
    shard_bytes = total = 0
    shards = sorted({n for n in names if n.endswith(".safetensors")})
    for shard in shards:
        path = root / shard
        verify_file(path, names[shard])
        with path.open("rb") as f:
            length = int.from_bytes(f.read(8), "little")
            if not 0 < length <= 32 << 20:
                raise ValueError("Invalid header length")
            header = json.loads(f.read(length))
        header.pop("__metadata__", None)
        end = 0
        for name, x in sorted(header.items(), key=lambda item: item[1]["data_offsets"]):
            a, b = x["data_offsets"]
            if name in actual or a != end or a > b:
                raise ValueError("Duplicate name, offset gap or overlap")
            actual[name], end = shard, b
            category = (
                "ngram_embedding" if ".ngram_embedding." in name else "other_tensors"
            )
            groups[category] += b - a
            types[x["dtype"]] += b - a
        if length + 8 + end != path.stat().st_size:
            raise ValueError("Shard size disagrees with index")
        total += end
        shard_bytes += path.stat().st_size
    if actual != index["weight_map"] or total != index["metadata"]["total_size"]:
        raise ValueError(
            "Independent tensor accounting disagrees with the locked index"
        )
    return dict(
        revision=Q4["revision"],
        verified_shards=len(shards),
        indexed_tensors=len(actual),
        payload_bytes=total,
        shard_file_bytes=shard_bytes,
        header_bytes=shard_bytes - total,
        all_locked_files_bytes=Q4["checkpoint_bytes"],
        by_name=groups,
        by_storage_dtype=types,
        device_residency="NOT_MEASURED",
        gpu_forwards=0,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = inspect(args.directory)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2, sort_keys=True)
        f.write("\n")
