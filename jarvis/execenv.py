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
    # Well-known DB/registry/auth credential names that have NO underscore
    # separator before the secret word, so the _SECRET_SUFFIXES rule below
    # misses them. Independent review (2026-12-01, LOW) proved PGPASSWORD,
    # MYSQL_PWD, REDISCLI_AUTH, DATABASE_URL and DOCKER_AUTH_CONFIG survived
    # into a child; a backend launched from such a shell would leak DB/registry
    # credentials to model-reachable untrusted code.
    "PGPASSWORD", "MYSQL_PWD", "REDISCLI_AUTH", "DATABASE_URL", "MONGODB_URI",
    "DOCKER_AUTH_CONFIG", "DATABASE_PASSWORD", "DATABASE_USER",
    "AWS_SESSION_TOKEN", "AZURE_CLIENT_SECRET", "GITHUB_TOKEN", "GH_TOKEN",
})

#: Suffixes that mark a variable as credential-bearing regardless of vendor.
#: Independent review (F1, 2026-12-01) showed GITHUB_TOKEN / SLACK_BOT_TOKEN /
#: DB_PASSWORD / SECRET_KEY / anything *_API_TOKEN survived the prefix/name
#: allowlist because it only knew specific vendors. A child running untrusted
#: code should not inherit ANY variable whose name marks it as a secret, so the
#: rule is suffix-based and vendor-agnostic. Kept SEPARATE from the sanitised
#: allowlist below so a legitimate non-secret can be re-admitted explicitly.
#: ``_KEY`` covers _API_KEY/_ACCESS_KEY/_PRIVATE_KEY/SECRET_KEY in one rule;
#: no _KEY-suffixed variable in a normal shell is a non-secret (verified).
_SECRET_SUFFIXES = ("_TOKEN", "_SECRET", "_PASSWORD", "_PASSWD", "_KEY",
                    "_CREDENTIAL", "_CREDENTIALS")

#: Explicit non-secret carve-outs: names that match a suffix but are safe to
#: inherit (kept tiny and reviewed). e.g. PYTEST_CURRENT_TEST is not a secret.
_SECRET_SUFFIX_EXEMPT = frozenset({
    "PYTEST_CURRENT_TEST", "PYTEST_VERSION",
})

def _is_secret_var(key: str) -> bool:
    """Whether ``key`` names or carries a credential and must not reach a child."""
    upper = key.upper()
    if upper in _SECRET_NAMES or upper.startswith(_SECRET_PREFIXES):
        return True
    if upper in _SECRET_SUFFIX_EXEMPT:
        return False
    return upper.endswith(_SECRET_SUFFIXES)


def scrubbed_child_env(workdir: Optional[os.PathLike] = None) -> dict:
    """Return a copy of ``os.environ`` safe to hand a child that may run untrusted code.

    ``workdir`` is where the throwaway ``JARVIS_HOME`` is placed; defaults to the
    current working directory.
    """
    env = dict(os.environ)
    for key in list(env):
        if _is_secret_var(key):
            env.pop(key, None)
    base = Path(workdir) if workdir is not None else Path.cwd()
    env["JARVIS_HOME"] = str(base / ".vantage-test-home")
    return env
