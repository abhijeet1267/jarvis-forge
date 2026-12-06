"""Local AI Studio / LM Studio model manager (list, load, unload, server start).

Uses LM Studio's ``lms`` CLI (auto-discovered on PATH or ``~/.lmstudio/bin/lms``)
plus live server inspection so Vantage can manage local Apple Silicon models
without requiring users to jump into a terminal.

Safety & honesty invariants:
* Strictly validates model identifiers before invoking ``lms`` (never ``shell=True``).
* Never fabricates loaded status — always re-queries live state after load/unload.
* Reports exact missing prerequisite if ``lms`` is not installed.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .local_runtimes import detect_runtime
from .system_pressure import read_system_pressure

_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._/@:-]{1,160}$")


def find_lms_binary() -> Optional[str]:
    """Locate the LM Studio `lms` CLI even when launched from a GUI app bundle."""
    on_path = shutil.which("lms")
    if on_path:
        return on_path
    candidates = (
        Path.home() / ".lmstudio" / "bin" / "lms",
        Path("/opt/homebrew/bin/lms"),
        Path("/usr/local/bin/lms"),
    )
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _run_lms(args: Sequence[str], *, timeout: float = 15.0) -> tuple[int, str, str]:
    binary = find_lms_binary()
    if not binary:
        return 127, "", "LM Studio CLI (`lms`) was not found on PATH or ~/.lmstudio/bin/lms."
    try:
        proc = subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"lms {' '.join(args)} timed out after {int(timeout)}s."
    except Exception as exc:
        return 1, "", str(exc)


def parse_lms_ls_output(stdout: str) -> List[Dict[str, Any]]:
    """Parse `lms ls --json` or fallback tabular `lms ls` output into model dicts."""
    text = (stdout or "").strip()
    if not text:
        return []
    # 1. JSON format (preferred when supported by installed lms version)
    if text.startswith("[") or text.startswith("{"):
        try:
            data = json.loads(text)
            rows = data if isinstance(data, list) else data.get("models", [])
            models: List[Dict[str, Any]] = []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                model_id = str(
                    item.get("modelKey")
                    or item.get("path")
                    or item.get("id")
                    or item.get("name")
                    or ""
                ).strip()
                if not model_id:
                    continue
                size_bytes = item.get("sizeBytes")
                size_str = str(item.get("size") or "")
                if not size_str and isinstance(size_bytes, (int, float)) and size_bytes > 0:
                    gb = size_bytes / (1024 ** 3)
                    size_str = f"{gb:.2f} GB" if gb >= 1.0 else f"{size_bytes / (1024 ** 2):.1f} MB"
                models.append(
                    {
                        "id": model_id,
                        "kind": str(item.get("type") or "llm").lower(),
                        "params": str(item.get("paramsString") or item.get("params") or ""),
                        "arch": str(item.get("architecture") or item.get("arch") or ""),
                        "size": size_str,
                    }
                )
            if models:
                return models
        except json.JSONDecodeError:
            pass

    # 2. Tabular `lms ls` output fallback (e.g. "LLM   PARAMS   ARCH   SIZE   DEVICE")
    models = []
    kind = "llm"
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("You have "):
            continue
        if line.startswith("LLM "):
            kind = "llm"
            continue
        if line.startswith("EMBEDDING "):
            kind = "embedding"
            continue
        parts = re.split(r"\s{2,}", line)
        if not parts:
            continue
        model_id = parts[0].strip()
        if not _MODEL_ID_RE.match(model_id):
            continue
        params = ""
        arch = ""
        size = ""
        rest = [p.strip() for p in parts[1:] if p.strip()]
        size_re = re.compile(r"^\d+(?:\.\d+)?\s*(?:KB|MB|GB|TB)$", re.I)
        size_idx = next((idx for idx, val in enumerate(rest) if size_re.match(val)), -1)
        if size_idx >= 0:
            size = rest[size_idx]
            before_size = rest[:size_idx]
            if len(before_size) >= 2:
                params, arch = before_size[0], before_size[1]
            elif len(before_size) == 1:
                arch = before_size[0]
        else:
            params = rest[0] if len(rest) > 0 else ""
            arch = rest[1] if len(rest) > 1 else ""
            size = rest[2] if len(rest) > 2 else ""
        models.append(
            {
                "id": model_id,
                "kind": kind,
                "params": params,
                "arch": arch,
                "size": size,
            }
        )
    return models


def parse_lms_ps_output(stdout: str) -> List[str]:
    """Parse `lms ps --json` or text output into a list of loaded model identifiers."""
    text = (stdout or "").strip()
    if not text:
        return []
    if text.startswith("[") or text.startswith("{"):
        try:
            data = json.loads(text)
            rows = data if isinstance(data, list) else data.get("models", [])
            out: List[str] = []
            for item in rows:
                if isinstance(item, dict):
                    ident = str(
                        item.get("identifier")
                        or item.get("modelKey")
                        or item.get("id")
                        or ""
                    ).strip()
                    if ident:
                        out.append(ident)
                elif isinstance(item, str) and item.strip():
                    out.append(item.strip())
            return out
        except json.JSONDecodeError:
            pass
    loaded: List[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith(("no models", "identifier", "model")):
            continue
        token = re.split(r"\s{2,}", line)[0].strip()
        if _MODEL_ID_RE.match(token):
            loaded.append(token)
    return loaded


def list_local_models() -> Dict[str, Any]:
    """Return installed LM Studio models, currently loaded models, and live RAM headroom."""
    lms_path = find_lms_binary()
    runtime = detect_runtime("lmstudio", timeout=1.5)
    loaded_set: set[str] = set()
    ps_authoritative = False

    installed: List[Dict[str, Any]] = []
    detail = ""
    if lms_path:
        rc, out, err = _run_lms(["ls", "--json"], timeout=10.0)
        if rc != 0 or not out.strip():
            rc, out, err = _run_lms(["ls"], timeout=10.0)
        if rc == 0:
            installed = parse_lms_ls_output(out)
        else:
            detail = (err or out).strip()[:240]

        # LM Studio's /v1/models lists all installed models (JIT-loadable), not
        # just models resident in RAM. `lms ps` is authoritative for loaded state.
        ps_rc, ps_out, _ = _run_lms(["ps", "--json"], timeout=8.0)
        if ps_rc != 0:
            ps_rc, ps_out, _ = _run_lms(["ps"], timeout=8.0)
        if ps_rc == 0:
            ps_authoritative = True
            loaded_set = set(parse_lms_ps_output(ps_out))
    else:
        detail = "LM Studio CLI (`lms`) not found; install LM Studio CLI to load/unload models."

    if not ps_authoritative:
        loaded_set = set(runtime.models)

    # Merge any loaded model not already in installed list (e.g. server running without lms ls).
    seen = {m["id"] for m in installed}
    for model_id in sorted(loaded_set):
        if model_id not in seen:
            installed.append(
                {"id": model_id, "kind": "llm", "params": "", "arch": "", "size": ""}
            )

    for entry in installed:
        entry["loaded"] = entry["id"] in loaded_set

    pressure = read_system_pressure()
    return {
        "lms_installed": bool(lms_path),
        "lms_path": lms_path or "",
        "server_running": runtime.reachable,
        "base_url": runtime.base_url,
        "loaded_models": sorted(loaded_set),
        "models": installed,
        "free_memory_gb": pressure.get("free_memory_gb"),
        "total_memory_gb": pressure.get("total_memory_gb"),
        "thermal_state": pressure.get("thermal_state", "unknown"),
        "detail": detail or runtime.detail,
    }


def start_local_server() -> Dict[str, Any]:
    """Start the local LM Studio HTTP server and verify reachability."""
    rc, out, err = _run_lms(["server", "start"], timeout=15.0)
    runtime = detect_runtime("lmstudio", timeout=2.0)
    ok = rc == 0 or runtime.reachable
    return {
        "ok": ok,
        "server_running": runtime.reachable,
        "detail": (out or err or runtime.detail).strip()[:300],
    }


def load_local_model(model_id: str) -> Dict[str, Any]:
    """Load one local LM Studio model into unified memory and verify it is loaded."""
    target = (model_id or "").strip()
    if not _MODEL_ID_RE.match(target):
        return {
            "ok": False,
            "model": target,
            "loaded": False,
            "detail": f"Invalid model identifier: {target!r}",
        }
    # Ensure server is running before loading so OpenAI endpoint answers immediately.
    if not detect_runtime("lmstudio", timeout=1.0).reachable:
        _run_lms(["server", "start"], timeout=15.0)

    rc, out, err = _run_lms(["load", target, "--yes"], timeout=90.0)
    inventory = list_local_models()
    is_loaded = target in inventory["loaded_models"]
    return {
        "ok": rc == 0 and is_loaded,
        "model": target,
        "loaded": is_loaded,
        "detail": (
            f"Loaded {target} into local memory."
            if is_loaded
            else (err or out or f"Could not verify {target} is loaded.").strip()[:300]
        ),
        "inventory": inventory,
    }


def unload_local_model(model_id: str = "", *, unload_all: bool = False) -> Dict[str, Any]:
    """Unload one local LM Studio model (or all loaded models) and verify."""
    if unload_all:
        rc, out, err = _run_lms(["unload", "--all"], timeout=30.0)
        inventory = list_local_models()
        ok = rc == 0 and not inventory["loaded_models"]
        return {
            "ok": ok,
            "model": "--all",
            "loaded": bool(inventory["loaded_models"]),
            "detail": (
                "Unloaded all local models."
                if ok
                else (err or out or "Some models remain loaded.").strip()[:300]
            ),
            "inventory": inventory,
        }

    target = (model_id or "").strip()
    if not _MODEL_ID_RE.match(target):
        return {
            "ok": False,
            "model": target,
            "loaded": False,
            "detail": f"Invalid model identifier: {target!r}",
        }
    rc, out, err = _run_lms(["unload", target], timeout=30.0)
    inventory = list_local_models()
    still_loaded = target in inventory["loaded_models"]
    return {
        "ok": rc == 0 and not still_loaded,
        "model": target,
        "loaded": still_loaded,
        "detail": (
            f"Unloaded {target} from local memory."
            if not still_loaded
            else (err or out or f"{target} is still loaded.").strip()[:300]
        ),
        "inventory": inventory,
    }


__all__ = [
    "find_lms_binary",
    "parse_lms_ls_output",
    "parse_lms_ps_output",
    "list_local_models",
    "start_local_server",
    "load_local_model",
    "unload_local_model",
]
