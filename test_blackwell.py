"""Offline checks of model-file verification and GPU witness attribution."""
import hashlib
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import blackwell
import gpu_witness


class BlackwellChecks(unittest.TestCase):
    def setUp(self):
        self.directory = Path(tempfile.mkdtemp(prefix="office-nvfp4-check-", dir=os.environ.get("OFFICE_TEST_ROOT")))

    def test_hf_git_blobs_and_lfs_digests_cannot_be_interchanged(self):
        path = self.directory / "sample"
        path.write_bytes(b"abc")
        blackwell.verify_file(path, {"bytes":3,"sha256":hashlib.sha256(b"abc").hexdigest()})
        blackwell.verify_file(path, {"bytes":3,"git_blob_sha1":hashlib.sha1(b"blob 3\0abc").hexdigest()})
        for bad in ({"bytes":4,"sha256":hashlib.sha256(b"abc").hexdigest()},
                    {"bytes":3,"git_blob_sha1":hashlib.sha1(b"abc").hexdigest()}):
            with self.assertRaises(ValueError):
                blackwell.verify_file(path,bad)

    def test_blackwell_profile_rejects_other_generation(self):
        with patch("blackwell.subprocess.check_output", return_value="Example, 8.9, 24000, 22000"):
            with self.assertRaisesRegex(RuntimeError, "outside"):
                blackwell.board(0)
        with patch("blackwell.subprocess.check_output", return_value="Example, 12.0, 24000, 22000"):
            self.assertEqual(blackwell.board(0)["capability"],"12.0")

    def test_wrong_projection_format_rejects_nvfp4_label(self):
        (self.directory/"config.json").write_text(json.dumps({"quantization_config":{"quant_algo":"NVFP4","quant_method":"modelopt"}}))
        (self.directory/"hf_quant_config.json").write_text(json.dumps({"quantization":{"group_size":16}}))
        pre="model.layers.0.self_attn.q_proj."
        hdr={pre+"weight":{"dtype":"BF16","shape":[256,128]},pre+"weight_scale":{"dtype":"F8_E4M3","shape":[256,16]}}
        data=json.dumps(hdr).encode()
        for name in blackwell.LOCK["files"]:
            if name.endswith(".safetensors"):
                (self.directory/name).write_bytes(struct.pack("<Q",len(data))+data)
        with self.assertRaisesRegex(ValueError, "packed/scale"):
            blackwell.inspect(self.directory,hash_files=False)

    def test_only_gpu_fp4_gemm_events_are_credited(self):
        def fake_call(port,method,route,body=None):
            if route=="/v1/models": return b'{"data":[{"id":"office-qwen-nvfp4"}]}'
            if route=="/v1/chat/completions":return b'{"choices":[{"message":{"content":"18"},"finish_reason":"stop"}]}'
            if route=="/stop_profile":
                events=[{"cat":cat,"name":name,"dur":dur} for cat,name,dur in [
                    ("cpu_op","fp4 e2m1 gemm",20),("kernel","quantize_nvfp4",1),
                    ("kernel","bf16 gemm",20),("kernel","gemm_sm120_e2m1",0),("kernel","gemm_sm120_e2m1",2)]]
                (self.directory/"fixture.json").write_text(json.dumps({"traceEvents":events}))
            return b""
        with patch("gpu_witness.call",side_effect=fake_call):
            result=gpu_witness.run(0,self.directory)
        self.assertEqual(result["explicit_fp4_gemm_events"],1)
        self.assertEqual(result["traces"][0]["gpu_kernel_events"],3)


if __name__=="__main__":
    unittest.main(verbosity=2)
