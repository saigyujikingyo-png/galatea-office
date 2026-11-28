"""Optional single-request kernel witness for a dedicated vLLM torch profiling window."""
import argparse
import gzip
import http.client
import json
import re
import time
from pathlib import Path


def call(port, method, route, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        c.request(method, route, json.dumps(body).encode() if body is not None else None,
                  {"Content-Type": "application/json"})
        r = c.getresponse()
        raw = r.read()
        if not 200 <= r.status < 300:
            raise ValueError(f"{route} returned HTTP {r.status}")
        return raw
    finally:
        c.close()


def files(directory):
    return set(directory.rglob("*.json.gz")) | set(directory.rglob("*.json"))


def run(port, directory):
    before = files(directory)
    models = json.loads(call(port,"GET","/v1/models"))["data"]
    if "office-qwen-nvfp4" not in {m["id"] for m in models}:
        raise ValueError("unexpected model ID")
    if before:
        raise ValueError("use a fresh trace directory for a single dedicated witness")
    call(port,"POST","/start_profile")
    try:
        response = json.loads(call(port,"POST","/v1/chat/completions",{
            "model":"office-qwen-nvfp4","messages":[{"role":"user","content":"请只输出数字 18。"}],
            "temperature":0,"max_tokens":8,"chat_template_kwargs":{"enable_thinking":False}}))
    finally:
        call(port,"POST","/stop_profile")
    end = time.monotonic() + 35
    while not (found := files(directory)-before) and time.monotonic() < end:
        time.sleep(.5)
    counts, traces = {}, []
    for path in sorted(found):
        if path.stat().st_size > 256*1024**2:
            traces.append({"file":str(path.relative_to(directory)),"read":"size-limit"})
            continue
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path,"rb") as file:
            blob = file.read(256*1024**2 + 1)
        if len(blob)>256*1024**2:
            traces.append({"file":str(path.relative_to(directory)),"read":"uncompressed-size-limit"})
            continue
        obj = json.loads(blob)
        events = obj.get("traceEvents",[]) if isinstance(obj,dict) else []
        gpu = [e for e in events if str(e.get("cat","")).lower()=="kernel" and e.get("dur",0)>0]
        for e in gpu:
            name = e.get("name","")
            if (re.search(r"e2m1|nvfp4|nv_float4|float4_e2", name, re.I)
                    and re.search(r"gemm|matmul|block_scaled_mma|blockscaledmma|blockscaledmm",name,re.I)):
                counts[name] = counts.get(name,0)+1
        traces.append({"file":str(path.relative_to(directory)),"read":"complete","gpu_kernel_events":len(gpu)})
    return {"model_response_id":response.get("id"),"response_model":response.get("model"),
            "completion":response["choices"][0]["message"].get("content"),
            "finish_reason":response["choices"][0]["finish_reason"],"usage":response.get("usage"),
            "traces":traces,"explicit_fp4_gemm_events":sum(counts.values()),"matched_gpu_kernel_names":counts}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port",type=int,default=18984)
    p.add_argument("--traces",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    args=p.parse_args()
    result=run(args.port,args.traces)
    with args.out.open("x",encoding="utf-8") as f: json.dump(result,f,indent=2,ensure_ascii=False)
    print(json.dumps({k:v for k,v in result.items() if k!="matched_gpu_kernel_names"}))
    raise SystemExit(0 if result["explicit_fp4_gemm_events"] else 2)
