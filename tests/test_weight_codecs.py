"""Dense wire conversions can be exercised without starting the coordinator."""

import unittest

import numpy as np
import torch

from coordinator.codecs import weights


class WeightCodecTests(unittest.TestCase):
    def test_formats(self):
        values = np.array([-2., 0., 0.5, 1.], dtype=np.float32)
        expected = torch.from_numpy(values)
        for fmt, size in (("bf16", 2), ("fp16", 2), ("fp8", 1), ("fp32", 4)):
            with self.subTest(fmt=fmt):
                raw = values.tobytes() if fmt == "fp32" else getattr(weights, f"compress_weights_{fmt}")(values)
                self.assertEqual(len(raw), size * len(values))
                actual = weights._decode_delta_chunk(bytearray(raw), fmt)
                self.assertTrue(torch.equal(actual, expected))
        self.assertEqual(weights.compress_weights_bf16(values), weights._encode_float32_to_bf16_bytes(expected))

    def test_fp16_clips_overflow(self):
        raw = weights.compress_weights_fp16(np.array([-1e6, 1e6]))
        np.testing.assert_array_equal(np.frombuffer(raw, dtype=np.float16), [-65504., 65504.])
