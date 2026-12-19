"""Settings are built at startup and can be tested without starting server.py."""

import unittest
from unittest.mock import patch

from coordinator import config


class SettingsTests(unittest.TestCase):
    @patch.dict("os.environ", {"CROWDGPT_PUBLIC_URL": "https://env.example/"})
    def test_public_url_precedence(self):
        self.assertEqual(config.load_hardening(512, public_url="https://local.example/")["PUBLIC_URL"],
                         "https://local.example")
        self.assertEqual(config.load_hardening(512)["PUBLIC_URL"], "https://env.example")
        with patch.dict("os.environ", {"CROWDGPT_PUBLIC_URL": ""}):
            self.assertEqual(config.load_hardening(512)["PUBLIC_URL"], "https://server.crowdgpt.net")

    @patch.dict("os.environ", {"CROWDGPT_TRUSTED_PROXIES": "192.0.2.4/24,bad,::1",
                               "CROWDGPT_LOSS_CHECK_MODE": "bad",
                               "CROWDGPT_MAX_CONCURRENT_UPLOADS": "bad"}, clear=True)
    def test_hardening(self):
        limits = config.load_hardening(512)
        self.assertEqual(limits["MAX_TOKENS_PER_STEP"], 81920)
        self.assertEqual(limits["LOSS_CHECK_MODE"], "off")
        self.assertEqual(limits["MAX_CONCURRENT_UPLOADS"], 6)
        self.assertEqual(list(map(str, limits["TRUSTED_PROXY_NETS"])), ["192.0.2.0/24", "::1/128"])
        limits["TRUSTED_PROXY_NETS"].clear()
        self.assertEqual(len(config.load_hardening(512)["TRUSTED_PROXY_NETS"]), 2)

    @patch.dict("os.environ", {"CROWDGPT_TARGET_LR": "nan", "CROWDGPT_TARGET_WARMUP_STEPS": "33",
                               "CROWDGPT_COHORT_MAX_OVERFLOW": "8", "CROWDGPT_POOL_BF16": "bad"}, clear=True)
    def test_invalid_cohort_values(self):
        cohort = config.load_cross_check()
        self.assertEqual(cohort["TARGET_LR"], 1e-4)
        self.assertEqual(cohort["TARGET_WARMUP_STEPS"], 10)
        self.assertEqual(cohort["MAX_OVERFLOW"], 2)
        self.assertEqual(config.load_pool_bf16(), "arch")

    @patch.dict("os.environ", {"CROWDGPT_POOL_SIZE": "1", "CROWDGPT_STEP_BUDGET_FRACTION": "inf",
                               "CROWDGPT_FP32_SOLO_DISSOLVE_S": "60",
                               "CROWDGPT_UNMEASURED_CPU_TOK_S": "-1"}, clear=True)
    def test_pool_bounds(self):
        pools = config.load_matchmaking()
        self.assertEqual(pools["POOL_SIZE"], 2)
        self.assertEqual(pools["STEP_BUDGET_FRACTION"], 0.6)
        self.assertEqual(pools["UNMEASURED_CPU_TOK_S"], 150.)
        self.assertEqual(pools["FP32_SOLO_DISSOLVE_S"],
                         pools["BF16_SOLO_DISSOLVE_S"] + pools["FORMING_TIMEOUT_S"])
