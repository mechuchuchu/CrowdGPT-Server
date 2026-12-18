"""Row-major Q4 Engram encoding and decoding for uploads."""

import numpy as np
import torch

_ENGRAM_IO_ROWS = 4096      # 4096 * 1536 * 4 B = 25 MB fp32 working set
ENGRAM_Q4_BLOCK = 128       # per-block symmetric 4-bit quantization group size
ENGRAM_Q4_LEVELS = 7        # signed levels in [-7, +7], stored as nibble (q + 8) in [1, 15]


def _engram_q4_row_bytes(dim: int) -> int:
    """Wire size in bytes of one row-major q4 engram row of width ``dim``."""
    if dim <= 0:
        raise ValueError(f"Invalid engram dim: {dim}")
    n_blocks = (dim + ENGRAM_Q4_BLOCK - 1) // ENGRAM_Q4_BLOCK
    packed_bytes = (dim + 1) // 2
    return n_blocks * 2 + packed_bytes


def _encode_engram_q4_rows(rows_f32: torch.Tensor) -> bytes:
    """Encode ``(n_rows, dim)`` float32 engram deltas into row-major q4 bytes.

    Each row is ``n_blocks`` little-endian float16 scales followed by ``(dim + 1) // 2``
    packed uint8 nibble bytes (low nibble = even column, high nibble = odd column,
    ``nibble = q + 8`` for ``q in [-7, +7]``). Row-major layout lets the coordinator
    stream-decode bounded ``_ENGRAM_IO_ROWS`` chunks directly to disk.
    """
    t = rows_f32 if isinstance(rows_f32, torch.Tensor) else torch.as_tensor(rows_f32)
    if t.ndim != 2:
        raise ValueError(f"Expected 2D tensor, got shape {tuple(t.shape)}")
    n_rows, dim = int(t.shape[0]), int(t.shape[1])
    row_bytes = _engram_q4_row_bytes(dim)
    if n_rows == 0:
        return b""
    n_blocks = (dim + ENGRAM_Q4_BLOCK - 1) // ENGRAM_Q4_BLOCK
    pad_dim = n_blocks * ENGRAM_Q4_BLOCK
    out = np.empty((n_rows, row_bytes), dtype=np.uint8)
    for start in range(0, n_rows, _ENGRAM_IO_ROWS):
        end = min(n_rows, start + _ENGRAM_IO_ROWS)
        blk = t[start:end].detach().to(device="cpu", dtype=torch.float32)
        m = end - start
        if pad_dim > dim:
            padded = torch.zeros((m, pad_dim), dtype=torch.float32)
            padded[:, :dim] = blk
        else:
            padded = blk
        grouped = padded.view(m, n_blocks, ENGRAM_Q4_BLOCK)
        max_abs = grouped.abs().amax(dim=2)
        scales_f16 = (max_abs / float(ENGRAM_Q4_LEVELS)).clamp(max=65504.0).to(torch.float16)
        scales_eff = scales_f16.float()
        inv = torch.where(scales_eff > 0.0, 1.0 / scales_eff.clamp_min(1e-30), torch.zeros_like(scales_eff))
        if dim == pad_dim:
            q = torch.round(grouped * inv.unsqueeze(2)).clamp(-ENGRAM_Q4_LEVELS, ENGRAM_Q4_LEVELS).view(m, dim)
        else:
            inv_col = inv.repeat_interleave(ENGRAM_Q4_BLOCK, dim=1)[:, :dim]
            q = torch.round(blk * inv_col).clamp(-ENGRAM_Q4_LEVELS, ENGRAM_Q4_LEVELS)
        u = (q.to(torch.int16) + 8).to(torch.uint8)
        if dim % 2 == 1:
            u_pad = torch.full((m, dim + 1), 8, dtype=torch.uint8)
            u_pad[:, :dim] = u
            u = u_pad
        packed = (u[:, 0::2] | (u[:, 1::2] << 4)).numpy()
        scale_bytes = scales_f16.numpy().astype("<f2", copy=False).view(np.uint8).reshape(m, n_blocks * 2)
        out[start:end, :n_blocks * 2] = scale_bytes
        out[start:end, n_blocks * 2:] = packed
    return out.tobytes()


def _decode_engram_q4_rows(raw_bytes, n_rows: int, dim: int) -> torch.Tensor:
    """Decode ``n_rows`` row-major q4 engram rows of width ``dim`` into float32."""
    if n_rows < 0:
        raise ValueError(f"Invalid n_rows: {n_rows}")
    row_bytes = _engram_q4_row_bytes(dim)
    if n_rows == 0:
        if len(raw_bytes) != 0:
            raise ValueError(f"Expected 0 bytes for 0 rows, got {len(raw_bytes)}")
        return torch.empty((0, dim), dtype=torch.float32)
    expected = n_rows * row_bytes
    if len(raw_bytes) != expected:
        raise ValueError(f"Expected {expected} q4 bytes for {n_rows}x{dim}, got {len(raw_bytes)}")
    n_blocks = (dim + ENGRAM_Q4_BLOCK - 1) // ENGRAM_Q4_BLOCK
    packed_bytes = (dim + 1) // 2
    scale_len = n_blocks * 2
    mat = np.frombuffer(raw_bytes, dtype=np.uint8).reshape(n_rows, row_bytes)
    scales_np = np.ascontiguousarray(mat[:, :scale_len]).view("<f2").astype(np.float32)
    if bool((scales_np < 0.0).any()):
        raise ValueError("Negative q4 engram block scale")
    packed = torch.from_numpy(np.array(mat[:, scale_len:], dtype=np.uint8, copy=True))
    low = (packed & 0x0F).to(torch.int16) - 8
    high = ((packed >> 4) & 0x0F).to(torch.int16) - 8
    q = torch.stack((low, high), dim=2).reshape(n_rows, packed_bytes * 2)[:, :dim].clamp_(
        -ENGRAM_Q4_LEVELS, ENGRAM_Q4_LEVELS
    ).float()
    scales_t = torch.from_numpy(scales_np)
    if dim % ENGRAM_Q4_BLOCK == 0:
        q.view(n_rows, n_blocks, ENGRAM_Q4_BLOCK).mul_(scales_t.unsqueeze(2))
    else:
        q.mul_(scales_t.repeat_interleave(ENGRAM_Q4_BLOCK, dim=1)[:, :dim])
    return q
