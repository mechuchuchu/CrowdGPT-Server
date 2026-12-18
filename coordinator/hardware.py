"""Classify reported device names and summarize pools without consulting live state."""

import re


def _infer_compute_cap(gpu_name: str, backend: str) -> str:
    """Fallback cc inference from GPU name when the client doesn't send
    X-Client-Compute-Cap. Client header (when present) is authoritative."""
    b = (backend or "").upper()
    if b == "ROCM": return "gfx_unknown"
    if b == "XPU": return _infer_xpu_family(gpu_name)
    g = (gpu_name or "").lower().strip()
    if not g: return ""
    if any(x in g for x in ("gb10","dgx spark")):                          return "sm_121"
    if any(x in g for x in ("gb200","b100","b200","grace blackwell")):     return "sm_100"
    if "rtx pro" in g and "blackwell" in g:                                 return "sm_120"
    if any(x in g for x in ("5090","5080","5070","5060","5050","rtx 50")): return "sm_120"
    if any(x in g for x in ("h100","h200","gh200","hopper")):              return "sm_90"
    if any(x in g for x in ("4090","4080","4070","4060","4050","rtx 40",
                            "l4 ","l40","rtx 6000 ada")) or g.endswith(" l4"): return "sm_89"
    if "a100" in g:                                                         return "sm_80"
    if any(x in g for x in ("3090","3080","3070","3060","3050","rtx 30",
                            "a6000","a5000","a4000","a10g","a10","a30","a40")): return "sm_86"
    if any(x in g for x in ("2080","2070","2060","rtx 20","t4","titan rtx",
                            "quadro rtx")):                                 return "sm_75"
    if "v100" in g:                                                         return "sm_70"
    if any(x in g for x in ("1080","1070","1060","1050","titan x")):        return "sm_61"
    return ""


def _infer_xpu_family(gpu_name: str) -> str:
    """Intel GPU generation for an XPU client. Clients send no compute cap for
    XPU, and bf16 pools in "arch"/"strict" mode reject an empty one, so without
    this every bf16 XPU client sat alone in its own pool."""
    g = (gpu_name or "").lower()
    if "max" in g and "data center" in g:            return "xe_hpc"
    if "flex" in g and "data center" in g:           return "xe_hpg"
    if re.search(r"\barc\D*\bb\d{2,3}\b", g):        return "xe2_hpg"   # Battlemage: B570, B580, Pro B60
    if re.search(r"\barc\D*\ba\d{2,3}m?\b", g):      return "xe_hpg"    # Alchemist: A380, A770, Pro A60
    if re.search(r"\b1[34]0v\b", g):                 return "xe2_lpg"   # Lunar Lake iGPU
    if "arc" in g:                                   return "xe_lpg"    # Meteor/Arrow Lake iGPU "Arc Graphics"
    return "xpu_unknown"



def _gpu_arch_class(gpu_name: str) -> str:
    g = (gpu_name or "").lower().strip()
    if not g: return "unknown"
    if any(x in g for x in ("gb10","gb200","b100","b200","dgx spark","grace blackwell")): return "blackwell_dc"
    if "rtx pro" in g and "blackwell" in g: return "blackwell_rtx"   # RTX PRO 4000-6000 Blackwell, sm_120
    if any(x in g for x in ("5090","5080","5070","5060","5050","rtx 50")): return "blackwell_rtx"
    if any(x in g for x in ("h100","h200","gh200","hopper")): return "hopper"
    if any(x in g for x in ("4090","4080","4070","4060","4050","rtx 40","l4 ","l40","rtx 6000 ada")) or g.endswith(" l4"): return "ada"
    if any(x in g for x in ("3090","3080","3070","3060","3050","rtx 30","a100","a6000","a5000","a4000","a10g","a10","a30","a40")): return "ampere"
    if any(x in g for x in ("2080","2070","2060","rtx 20","t4","titan rtx","quadro rtx")): return "turing"
    if any(x in g for x in ("1080","1070","1060","1050","titan x","titan v")): return "pascal"
    if "v100" in g: return "volta"
    if "arc" in g: return "intel_arc"
    if any(x in g for x in ("radeon","mi250","mi300","mi210","mi100")): return "rocm"
    return "unknown"


def _gpu_card_class(gpu_name: str) -> str:
    g = (gpu_name or "").lower().strip()
    if not g: return "unknown"
    if any(x in g for x in ("gb10","dgx spark","grace blackwell")): return "gb10"
    if "rtx pro" in g:   # RTX PRO Blackwell: 6000, 5000, 4500, 4000, 2000
        for x in ("6000", "5000", "4500", "4000", "2000"):
            if f"rtx pro {x}" in g: return f"rtx pro {x}"
    for x in ("5090","5080","5070","5060","5050","h100","h200","gh200",
              "4090","4080","4070","4060","4050","3090","3080","3070","3060","3050",
              "2080","2070","2060","1660","1650","1080","1070","1060","1050"):
        if x in g: return x
    if "l40" in g: return "l40"
    if "l4 " in g or g.endswith(" l4"): return "l4"
    for x in ("a100","a6000","a5000","a4000","a10g","a10","a30","a40"):
        if x in g: return x
    if "t4" in g: return "t4"
    if "v100" in g: return "v100"
    return _gpu_arch_class(gpu_name)


def _pool_hardware_breakdown(pool_list) -> dict:
    breakdown = {}
    for pool in pool_list:
        sig = pool.get("hardware_sig", ())
        if len(sig) < 5: continue
        key = f"{sig[0]}-{sig[2]}-{sig[4]}"
        counts = breakdown.setdefault(key, {
            "forming": 0, "training": 0, "idle": 0, "completing": 0, "clients": 0
        })
        status = pool.get("status")
        if status in counts:
            counts[status] += 1
        counts["clients"] += len(pool.get("clients", []))
    return breakdown


def _force_fp32_arch(gpu_name: str) -> bool:
    a = _gpu_arch_class(gpu_name)
    return a in ("pascal", "turing", "volta", "hopper", "blackwell_dc", "unknown")
