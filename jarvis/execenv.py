"""The environment a child process spawned by Vantage is allowed to have.

A subprocess Vantage starts may run untrusted code: a model-authored project's
tests (``local_agent_loop``), a coding agent pointed at a worktree
(``coding_agent``), an allowlisted interpreter (``run_allowlisted_command``), or
a workflow shell step. On 2026-12-01 a test child spawned with the inherited
``os.environ`` could read ``$JARVIS_HOME/api_token`` -- the master backend token
-- because ``JARVIS_HOME`` pointed at the real profile, and could print provider
keys that happened to be exported.

:func:`scrubbed_child_env` closes the two inherited-credential doors:

* every variable that names or carries a credential / provider key is dropped;
* ``JARVIS_HOME`` is repointed at a throwaway directory under the workdir, so a
  child that looks for ``$JARVIS_HOME/api_token`` finds nothing.

``PATH``/``HOME``/locale survive so ordinary commands and tests still run.

This is deliberately **not** claimed as a sandbox: a determined child can still
read an absolute path on the same filesystem, and a process that genuinely must
talk to the backend needs the real ``JARVIS_HOME``. It removes the *inherited*
credential door, which is the one that was open. A caller that truly needs the
real home (the companion gateway, the persistence service) must opt out
explicitly rather than inherit it by accident.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

#: Name prefixes whose variables never belong in a child process.
_SECRET_PREFIXES = (
    "JARVIS_LLM", "OPENAI_", "ANTHROPIC_", "GEMINI_", "GOOGLE_API_",
    "AWS_", "AZURE_", "HF_", "HUGGINGFACE_",
)

#: Exact names that carry a token and must be dropped regardless of prefix.
_SECRET_NAMES = frozenset({
    "API_TOKEN", "MASTER_TOKEN", "ACCESS_TOKEN",
    "JARVIS_API_TOKEN", "JARVIS_MASTER_TOKEN",
})

def scrubbed_child_env(workdir: Optional[os.PathLike] = None) -> dict:
    """Return a copy of ``os.environ`` safe to hand a child that may run untrusted code.

    ``workdir`` is where the throwaway ``JARVIS_HOME`` is placed; defaults to the
    current working directory.
    """
    env = dict(os.environ)
    for key in list(env):
        upper = key.upper()
        if upper in _SECRET_NAMES or upper.startswith(_SECRET_PREFIXES):
            env.pop(key, None)
    base = Path(workdir) if workdir is not None else Path.cwd()
    env["JARVIS_HOME"] = str(base / ".vantage-test-home")
    return env
