import unittest

from coordinator import hardware


class PoolHardwareBreakdownTest(unittest.TestCase):
    def test_counts_supported_statuses_and_ignores_unknown_statuses(self):
        sig = ("CUDA", 8, "fp32", "adamw", "ada")
        pools = [
            {"hardware_sig": sig, "status": "forming", "clients": ["a"]},
            {"hardware_sig": sig, "status": "training", "clients": ["b", "c"]},
            {"hardware_sig": sig, "status": "idle", "clients": ["d"]},
            {"hardware_sig": sig, "status": "completing", "clients": ["e"]},
            {"hardware_sig": sig, "status": "unexpected", "clients": ["f"]},
            {"hardware_sig": ("CUDA",), "status": "training", "clients": ["ignored"]},
        ]
        self.assertEqual(hardware._pool_hardware_breakdown(pools), {
            "CUDA-fp32-ada": {
                "forming": 1, "training": 1, "idle": 1, "completing": 1, "clients": 6,
            },
        })

    def test_classifies_intel_arc_for_hardware_grouping(self):
        self.assertEqual(
            hardware._gpu_arch_class("Intel(R) Arc(TM) A750 Graphics"),
            "intel_arc",
        )


if __name__ == "__main__":
    unittest.main()
