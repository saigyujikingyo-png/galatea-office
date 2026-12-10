"""Topology identification is a preflight result, never an inference success."""

from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import office_hardware as h


class Preflight(TestCase):
    def test_host_without_runtime_retains_not_run(self):
        with (
            TemporaryDirectory() as tmp,
            patch.object(h, "local_probe", return_value=None),
        ):
            out = h.preflight(h.Q4, Path(tmp), "dual-rtx")
        self.assertFalse(
            out["topology_matches"]
            or out["checkpoint_verified"]
            or out["image_present"]
        )
        self.assertFalse(out["gpu_queried"] or out["image_queried"])
        self.assertEqual(out["forward"], "NOT_RUN")

    def test_each_hardware_class_has_its_own_denominator(self):
        rtx = "NVIDIA RTX PRO 4000 Blackwell, 12.0, fixture\n"
        spark = "NVIDIA GB10, 12.1, fixture\n"
        for boards, arch, expected in [
            (rtx, "x86_64", (False, False)),
            (rtx * 2, "x86_64", (True, False)),
            (spark, "aarch64", (False, True)),
            (spark * 2, "aarch64", (False, False)),
        ]:
            with (
                self.subTest(boards=boards),
                TemporaryDirectory() as tmp,
                patch.object(h.platform, "machine", return_value=arch),
                patch.object(
                    h,
                    "local_probe",
                    side_effect=lambda cmd: CompletedProcess(
                        cmd, 0, boards if cmd[0] == "nvidia-smi" else "image", ""
                    ),
                ),
            ):
                results = [
                    h.preflight(h.Q4, Path(tmp), profile)
                    for profile in ("dual-rtx", "spark")
                ]
            self.assertEqual(tuple(r["topology_matches"] for r in results), expected)
            self.assertTrue(
                all(
                    r["forward"] == "NOT_RUN" and not r["checkpoint_verified"]
                    for r in results
                )
            )
