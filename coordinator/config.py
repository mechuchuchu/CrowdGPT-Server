"""Build fresh coordinator settings from the environment at startup."""

import ipaddress
import math
import os

import pool_policy


def _env_int(name, default):
    try: return int(os.getenv(name, str(default)))
    except Exception: return default


def _env_float(name, default):
    try: return float(os.getenv(name, str(default)))
    except Exception: return default


def _parse_cidrs(raw):
    nets = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part: continue
        try: nets.append(ipaddress.ip_network(part, strict=False))
        except Exception: pass
    return nets


def load_hardening(tokens_per_sample, *, public_url=None):
    config = {
        "MIN_TRAIN_TIME_S": _env_int("CROWDGPT_MIN_TRAIN_TIME_S", 900),
        "MIN_SUBMIT_INTERVAL_S": _env_int("CROWDGPT_MIN_SUBMIT_INTERVAL_S", 0),
        "TRUSTED_PROXY_NETS": _parse_cidrs(os.getenv("CROWDGPT_TRUSTED_PROXIES", "")),
        "MAX_SUBMISSIONS_PER_CLIENT_ROUND": _env_int("CROWDGPT_MAX_SUBMISSIONS_PER_CLIENT_ROUND", 0),
        "MAX_SUBMISSIONS_PER_SUBNET_ROUND": _env_int("CROWDGPT_MAX_SUBMISSIONS_PER_SUBNET_ROUND", 500),
        "MAX_LOCAL_STEPS": _env_int("CROWDGPT_MAX_LOCAL_STEPS", 200_000),
        "MAX_TOKENS_PER_STEP": _env_int("CROWDGPT_MAX_TOKENS_PER_STEP", int(128 * tokens_per_sample * 1.25)),
        "MAX_TOKENS_PER_SEC": _env_float("CROWDGPT_MAX_TOKENS_PER_SEC", 1_000_000.0),
        "REQUIRE_TASK_TICKET": os.getenv("CROWDGPT_REQUIRE_TASK_TICKET", "0") == "1",
        "ENGRAM_ROW_NORM_MAX": _env_float("CROWDGPT_ENGRAM_ROW_NORM_MAX", 8.0),
        "ENGRAM_FULL_TRUST_WEIGHT": _env_float("CROWDGPT_ENGRAM_FULL_TRUST_WEIGHT", 0.2),
        "KRUM_F": _env_int("CROWDGPT_KRUM_F", 1),
        # 1.5 GiB holds 2-3 sparse deltas at sparseFrac=0.0625 (~941 MB for a duo). A bigger cohort
        # is compared band by band, which is slower and never skipped.
        "KRUM_RAM_BYTES": _env_int("CROWDGPT_KRUM_RAM_BYTES", 1536 * 1024 * 1024),
        "TOKEN_CAP_FACTOR": _env_float("CROWDGPT_TOKEN_CAP_FACTOR", 3.0),
        "DUP_REL_DIST": _env_float("CROWDGPT_DUP_REL_DIST", 0.02),
        "MIN_FREE_DISK_TASK_BYTES": _env_int("CROWDGPT_MIN_FREE_DISK_TASK_BYTES", 10 * 1024**3),
        "MIN_FREE_DISK_UPLOAD_BYTES": _env_int("CROWDGPT_MIN_FREE_DISK_UPLOAD_BYTES", 4 * 1024**3),
        "MAX_OPEN_UPLOADS": _env_int("CROWDGPT_MAX_OPEN_UPLOADS", 0),   # 0 = no cap, everyone can upload
        # Direct (/fl/submit) uploads one sender may have in flight; its body is stored before the ticket
        # can be read. The client answers 429 by switching to the chunked path. 0 = no cap.
        "DIRECT_UPLOADS_PER_SENDER": _env_int("CROWDGPT_DIRECT_UPLOADS_PER_SENDER", 2),
        "MAX_CONCURRENT_UPLOADS": _env_int("CROWDGPT_MAX_CONCURRENT_UPLOADS", 6),
        "UPLOAD_SLOT_WAIT_S": _env_int("CROWDGPT_UPLOAD_SLOT_WAIT_S", 60),
        # The async finalize runs on a background thread with no proxy in front of it, so it
        # waits for a slot instead of failing fast: the client polls /fl/submit/status until
        # its 900 s deadline (SUBMIT_TRANSIENT_BUDGET_S, client.py `_await_async_finalize`)
        # and treats a stored 503 as a lost round. That budget must also cover assembly
        # (which precedes the wait) and processing after the slot is acquired, so the wait
        # defaults to 480 s, leaving ~420 s of headroom.
        "UPLOAD_SLOT_WAIT_ASYNC_S": _env_int("CROWDGPT_UPLOAD_SLOT_WAIT_ASYNC_S", 480),
        "MAX_PENDING_DELTAS": _env_int("CROWDGPT_MAX_PENDING_DELTAS", 0),
        "LOSS_CHECK_MODE": os.getenv("CROWDGPT_LOSS_CHECK_MODE", "off").strip().lower(),
        "LOSS_CHECK_URL": os.getenv("CROWDGPT_LOSS_CHECK_URL", "").strip(),
        "LOSS_CHECK_TOKEN": os.getenv("CROWDGPT_LOSS_CHECK_TOKEN", "").strip(),
        "LOSS_TOLERANCE": _env_float("CROWDGPT_LOSS_TOLERANCE", 0.0),
        "LOSS_FAIL_OPEN": os.getenv("CROWDGPT_LOSS_FAIL_OPEN", "1") == "1",
        "LOSS_TIMEOUT_S": _env_int("CROWDGPT_LOSS_TIMEOUT_S", 1800),
        "PUBLIC_URL": (public_url or os.getenv("CROWDGPT_PUBLIC_URL") or "https://server.crowdgpt.net").rstrip("/"),
    }
    if config["LOSS_CHECK_MODE"] not in ("off", "log", "enforce"): config["LOSS_CHECK_MODE"] = "off"
    return config


LEGACY_CLIENT_LR = 1e-4
MAX_TARGET_LR = 1e-2
DEFAULT_TARGET_WARMUP_STEPS = 10
MAX_TARGET_WARMUP_STEPS = 32


def load_cross_check():
    config = {
        "ENABLED": os.getenv("CROWDGPT_CROSS_CHECK_ENABLED", "1") == "1",
        "COHORT_SIZE": _env_int("CROWDGPT_COHORT_SIZE", 3),
        "MAX_OVERFLOW": _env_int("CROWDGPT_COHORT_MAX_OVERFLOW", 1),
        "TARGET_BATCH_SIZE": _env_int("CROWDGPT_TARGET_BATCH_SIZE", 2),
        "TARGET_ACCUM_STEPS": _env_int("CROWDGPT_TARGET_ACCUM_STEPS", 8),
        "TARGET_LOCAL_STEPS": _env_int("CROWDGPT_TARGET_LOCAL_STEPS", 500),
        "TARGET_AUTOCAST": os.getenv("CROWDGPT_TARGET_AUTOCAST", "any").strip().lower(),
        "TARGET_OPTIMIZER": os.getenv("CROWDGPT_TARGET_OPTIMIZER", "any").strip().lower(),
        "TARGET_LR": _env_float("CROWDGPT_TARGET_LR", 1e-4),
        "TARGET_WARMUP_STEPS": _env_int("CROWDGPT_TARGET_WARMUP_STEPS", DEFAULT_TARGET_WARMUP_STEPS),
        # v2.0: threshold raised to 5.0 — cross-arch tolerated, same backend/prec/optim
        "DISTANCE_THRESHOLD_RATIO": _env_float("CROWDGPT_CROSS_CHECK_THRESHOLD", 5.0),
        "BAN_THRESHOLD": _env_int("CROWDGPT_BYZANTINE_BAN_THRESHOLD", 3),
    }
    if config["COHORT_SIZE"] < 2: config["COHORT_SIZE"] = 3
    if config["MAX_OVERFLOW"] < 0: config["MAX_OVERFLOW"] = 0
    if config["MAX_OVERFLOW"] > 2: config["MAX_OVERFLOW"] = 2
    if config["TARGET_BATCH_SIZE"] < 0: config["TARGET_BATCH_SIZE"] = 0
    if config["DISTANCE_THRESHOLD_RATIO"] < 1.01: config["DISTANCE_THRESHOLD_RATIO"] = 1.01
    if config["TARGET_AUTOCAST"] not in ("bf16", "fp32", "any"): config["TARGET_AUTOCAST"] = "bf16"
    if config["TARGET_OPTIMIZER"] not in ("adamw_fp32", "adamw8bit", "any"):
        config["TARGET_OPTIMIZER"] = "any"
    if (not math.isfinite(config["TARGET_LR"])
            or config["TARGET_LR"] <= 0.0
            or config["TARGET_LR"] > MAX_TARGET_LR):
        config["TARGET_LR"] = LEGACY_CLIENT_LR
    if config["TARGET_WARMUP_STEPS"] < 0 or config["TARGET_WARMUP_STEPS"] > MAX_TARGET_WARMUP_STEPS:
        config["TARGET_WARMUP_STEPS"] = DEFAULT_TARGET_WARMUP_STEPS
    return config


def load_pool_bf16():
    # bf16 in cross-checked pools. bf16 matmuls differ between GPU models/kernels, and over a few hundred
    # steps the tiny differences grow, so honest members get flagged as divergent.
    #   "off"    every cross-checked pool trains in fp32 (clients with bf16 are told to disable autocast)
    #   "arch"   (default) bf16 only between members of the SAME GPU generation (same arch class AND same compute
    #            capability, e.g. Ada with Ada); anything else -> fp32
    #   "strict" like "arch" but also the same card model (4090 with 4090 only)
    #   "on"     previous behaviour (bf16 pools may mix generations)
    # Power-solo pools are not cross-checked, so they keep the client's native precision in every mode.
    config = (os.getenv("CROWDGPT_POOL_BF16", "arch") or "arch").strip().lower()
    if config not in ("off", "arch", "strict", "on"): config = "arch"
    return config


def load_matchmaking():
    config = {
        # A pool is a DUO.  The rescue seat made it a trio whenever anybody was starved, and a
        # trio needs 3/3 deltas before it can complete: measured on 2026-12-02 with 22 clients,
        # 4 of the 6 training pools were trios and none of them completed, while every
        # submission landed as "1/3" or "2/3".  A third client only has a job when the two
        # members DISAGREE (arbitration), never as an up-front seat.
        "POOL_SIZE":         _env_int("CROWDGPT_POOL_SIZE", 2),
        "POOL_OVERFLOW_MAX": _env_int("CROWDGPT_POOL_OVERFLOW_MAX", 0),
        "STARVED_ADMIT_S":   _env_int("CROWDGPT_STARVED_ADMIT_S", 600),
        # POOL_TIMEOUT_S is the *ticket* TTL and stays longer than a round on purpose: a CPU peer
        # legitimately needs hours, and shortening it here would answer its upload with 403
        # ticket_expired.  POOL_COMPLETE_S is the separate completion deadline: a duo must
        # resolve inside its round instead of waiting for a member that will never deliver.
        "POOL_TIMEOUT_S":    _env_int("CROWDGPT_POOL_TIMEOUT_S", 4 * 60 * 60),
        "POOL_COMPLETE_S":   _env_int("CROWDGPT_POOL_COMPLETE_S", 75 * 60),
        # Share of POOL_COMPLETE_S a pool's slowest MEASURED member may spend training (clients
        # that send X-Client-Tokens-Per-Sec).  The rest is for the weight download, the upload
        # and the partner.  0 turns the throughput cap off; values above 1 are clamped to 1.
        "STEP_BUDGET_FRACTION": _env_float("CROWDGPT_STEP_BUDGET_FRACTION", 0.6),
        # Assumed tok/s for a member that sent NO measured throughput (first task on a
        # device, or a client too old to send X-Client-Tokens-Per-Sec).  Such a member
        # used to be ignored by both step caps, so a fast-looking peer (or nobody)
        # sized its task and a slow unmeasured member trained flat-out into the
        # round/pool deadline and had its work discarded.  Now it BINDS at this
        # assumed rate -- the slowest GPU/CPU measured in the fleet (890M iGPU ~450
        # tok/s, CPU ~150 tok/s) -- until its first measured task replaces the
        # assumption.  0 restores the old ignore-unmeasured behaviour.
        "UNMEASURED_TOK_S": _env_float("CROWDGPT_UNMEASURED_TOK_S", 450.0),
        "UNMEASURED_CPU_TOK_S": _env_float("CROWDGPT_UNMEASURED_CPU_TOK_S", 150.0),
        "FORMING_TIMEOUT_S": _env_int("CROWDGPT_FORMING_TIMEOUT_S", 30 * 60),
        "HW_BS_TOLERANCE":   _env_float("CROWDGPT_HW_BS_TOLERANCE", 1.0),
        # v2.2: solo BF16 pools dissolve after BF16_SOLO_DISSOLVE_S.
        "BF16_SOLO_DISSOLVE_S": _env_int("CROWDGPT_BF16_SOLO_DISSOLVE_S", 30 * 60),
        # v2.2: solo FP32 pools dissolve after FP32_SOLO_DISSOLVE_S.
        # Default = 60 min so bf16 clients in solo bf16 pools (dissolving at 30 min)
        # have time to free up and join a still-forming fp32 pool before it dissolves.
        # Prevents the pathological loop where 1 fp32 + 1 bf16 client both dissolve
        # at the same time, both retry, both create solo pools, repeat forever.
        "FP32_SOLO_DISSOLVE_S": _env_int("CROWDGPT_FP32_SOLO_DISSOLVE_S", 60 * 60),
        # After waiting solo for FALLBACK_WAIT_S, allow cross-generation bf16 peers to pair in
        # forced-fp32 and adamw8bit/adamw_fp32 peers to pair in forced-adamw_fp32 so multi-GPU
        # and mixed-hardware fleets don't deadlock for 30 min. Same-actor guard and mandatory
        # cross-check remain strictly enforced. 0 disables fallback.
        "FALLBACK_WAIT_S": _env_int("CROWDGPT_MATCH_FALLBACK_S", 90),
        # When a duo is left with one useful member (the other went silent, handed its task back,
        # or is too slow for POOL_COMPLETE_S), the empty seat is offered with the SAME task to
        # another client instead of discarding the delta already delivered.  Unlike the old
        # overflow seat this never grows the pool's target: it still closes at POOL_SIZE deltas.
        "RESCUE_ENABLED":     os.getenv("CROWDGPT_POOL_RESCUE", "1") != "0",
        # Round time a rescue seat needs to be worth opening, after ROUND_END_MARGIN_S.
        "RESCUE_MIN_LEFT_S":  _env_int("CROWDGPT_RESCUE_MIN_LEFT_S", 15 * 60),
        # Added to a candidate's projected training time for the weight download.
        "RESCUE_DL_MARGIN_S": _env_int("CROWDGPT_RESCUE_DL_MARGIN_S", 300),
    }
    if config["FALLBACK_WAIT_S"] < 0: config["FALLBACK_WAIT_S"] = 0
    if config["POOL_SIZE"] < 2: config["POOL_SIZE"] = 2
    if config["BF16_SOLO_DISSOLVE_S"] < 60: config["BF16_SOLO_DISSOLVE_S"] = 60
    if config["FP32_SOLO_DISSOLVE_S"] < 60: config["FP32_SOLO_DISSOLVE_S"] = 60
    _sbf = config["STEP_BUDGET_FRACTION"]
    config["STEP_BUDGET_FRACTION"] = min(1.0, max(0.0, _sbf)) if math.isfinite(_sbf) else 0.6
    for _uk, _ud in (("UNMEASURED_TOK_S", 450.0), ("UNMEASURED_CPU_TOK_S", 150.0)):
        _uv = config[_uk]
        config[_uk] = _uv if (math.isfinite(_uv) and _uv >= 0) else _ud
    # Sanity: fp32 solo must outlast bf16 solo, otherwise the mixed-client
    # infinite-loop case comes back. If someone configured them backwards,
    # bump FP32 to BF16 + FORMING_TIMEOUT_S.
    if config["FP32_SOLO_DISSOLVE_S"] <= config["BF16_SOLO_DISSOLVE_S"]:
        config["FP32_SOLO_DISSOLVE_S"] = (
            config["BF16_SOLO_DISSOLVE_S"] + config["FORMING_TIMEOUT_S"]
        )
    config["POOL_OVERFLOW_MAX"] = pool_policy.resolve_overflow_max(config["POOL_OVERFLOW_MAX"])
    config["STARVED_ADMIT_S"] = pool_policy.resolve_starved_s(config["STARVED_ADMIT_S"])
    return config
