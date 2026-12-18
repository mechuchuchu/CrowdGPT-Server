"""Dense weight and delta conversions. Callers validate the wire format first."""

import numpy as np
import torch


def float32_to_bf16_array(a):
    return torch.from_numpy(a.astype(np.float32)).to(torch.bfloat16).view(torch.uint16).numpy()


def float32_to_fp16_array(a):
    return np.clip(np.ascontiguousarray(a, dtype=np.float32), -65504.0, 65504.0).astype(np.float16).view(np.uint16)


def float32_to_fp8_array(a):
    return torch.from_numpy(a.astype(np.float32)).to(torch.float8_e4m3fn).view(torch.uint8).numpy()


def compress_weights_bf16(w):
    return float32_to_bf16_array(w).tobytes()


def compress_weights_fp16(w):
    return float32_to_fp16_array(w).tobytes()


def compress_weights_fp8(w):
    return float32_to_fp8_array(w).tobytes()


def _decode_delta_chunk(buf: bytearray, fmt: str) -> torch.Tensor:
    if fmt == "fp8": return torch.frombuffer(buf, dtype=torch.uint8).view(torch.float8_e4m3fn).to(torch.float32)
    if fmt == "fp16": return torch.frombuffer(buf, dtype=torch.uint16).view(torch.float16).to(torch.float32)
    if fmt == "fp32": return torch.frombuffer(buf, dtype=torch.float32)
    return torch.frombuffer(buf, dtype=torch.uint16).view(torch.bfloat16).to(torch.float32)


def _encode_float32_to_bf16_bytes(t: torch.Tensor) -> bytes:
    return t.to(torch.bfloat16).view(torch.uint16).numpy().tobytes()
