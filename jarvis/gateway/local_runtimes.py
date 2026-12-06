"""Whether a local model runtime is installed, running, and has a model.

Three questions, deliberately kept apart, because collapsing them is how a
"we support local AI" claim becomes false:

* **installed** -- the binary is on PATH. Ollama can be installed and not running;
  that is a different state from absent, and it tells the person to start it
  rather than to install it.
* **reachable** -- its HTTP port answers. A listening port proves the runtime is
  up; it does not prove any model is loaded.
* **usable** -- it lists at least one model. An empty model list means the request
  would fail even though both prior checks passed.

None of these means *inference works* -- that needs an actual completion, which
this module never performs. The distinction is the one the campaign asks for: a
configured endpoint must never be presented as a working one.

Nothing here installs a runtime or downloads a model. Finding a runtime absent is
an external prerequisite, reported as that.
"""

from __future__ import annotations

import json
import shutil
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..net import http_read

#: The runtimes this build knows how to talk to, and where they listen by
#: default. Both speak the OpenAI-compatible chat API, so a user who has either
#: running needs no further configuration beyond the base URL.
LOCAL_RUNTIMES: Dict[str, Dict[str, Any]] = {
    "ollama": {
        "display_name": "Ollama",
        "default_base_url": "http://127.0.0.1:11434/v1",
        # Ollama serves its model list at `/api/tags`, one segment up from /v1.
        "models_path": "/api/tags",
        "models_key": "models",
        "name_key": "name",
    },
    "lmstudio": {
        "display_name": "LM Studio",
        "default_base_url": "http://127.0.0.1:1234/v1",
        "models_path": "/v1/models",
        "models_key": "data",
        "name_key": "id",
    },
}

@dataclass
class LocalRuntimeStatus:
    """What was actually found for one runtime."""

    runtime_id: str
    display_name: str
    #: The binary is on PATH. Absent means "install it"; running means it is a
    #: different problem.
    installed: bool = False
    #: The port answered.
    reachable: bool = False
    #: At least one model is listed. This is the difference between "the server
    #: is up" and "a request could name a model".
    has_model: bool = False
    models: List[str] = field(default_factory=list)
    base_url: str = ""
    #: Why the state is what it is, in words a person can act on.
    detail: str = ""

    @property
    def usable(self) -> bool:
        return self.reachable and self.has_model

    def as_dict(self) -> Dict[str, Any]:
        return {
            "runtime_id": self.runtime_id,
            "display_name": self.display_name,
            "installed": self.installed,
            "reachable": self.reachable,
            "has_model": self.has_model,
            "usable": self.usable,
            "models": list(self.models),
            "base_url": self.base_url,
            "detail": self.detail,
        }

def _models(base_url: str, spec: Dict[str, Any], timeout: float) -> Optional[List[str]]:
    """The model names the runtime lists, or None when it could not be asked."""
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[: -len("/v1")] or root
    try:
        request = urllib.request.Request(f"{root}{spec['models_path']}", method="GET")
        raw = http_read(request, total=timeout, gap=timeout, what=spec["display_name"])
        data = json.loads(raw.decode() or "{}")
    except Exception:
        return None
    entries = data.get(spec["models_key"]) or []
    if not isinstance(entries, list):
        return None
    names = []
    for entry in entries:
        if isinstance(entry, dict):
            name = entry.get(spec["name_key"])
            if name:
                names.append(str(name))
    return names

def detect_runtime(runtime_id: str, *, base_url: str = "",
                   timeout: float = 1.5) -> LocalRuntimeStatus:
    """Ask one runtime what state it is in. Never raises, never installs."""
    spec = LOCAL_RUNTIMES.get(runtime_id)
    if spec is None:
        return LocalRuntimeStatus(runtime_id, runtime_id,
                                  detail=f"{runtime_id!r} is not a runtime this build knows")

    status = LocalRuntimeStatus(runtime_id, spec["display_name"],
                                base_url=base_url or spec["default_base_url"])
    status.installed = shutil.which(runtime_id) is not None

    models = _models(status.base_url, spec, timeout)
    if models is None:
        status.reachable = False
        status.detail = (
            f"{spec['display_name']} is not running at {status.base_url}"
            + ("" if status.installed
               else " and its command is not on PATH either -- install it, then start it")
        )
        return status

    status.reachable = True
    status.models = models
    status.has_model = bool(models)
    if status.has_model:
        status.detail = (f"{spec['display_name']} is running with "
                         f"{len(models)} model(s); inference itself is unverified")
    else:
        status.detail = (f"{spec['display_name']} is running but has no model loaded, "
                         "so a request would have nothing to name")
    return status

def detect_all(*, timeout: float = 1.5) -> List[Dict[str, Any]]:
    """Every known runtime and its state. One absent runtime is not an error."""
    return [detect_runtime(runtime_id, timeout=timeout).as_dict()
            for runtime_id in LOCAL_RUNTIMES]
