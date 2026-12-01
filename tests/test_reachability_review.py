"""Independent product review (2026-11-30), branch feat/v28.

Each test PASSES when the system is correct and fails when the claim under
review is false. Review findings per prompt:

P1  PROJECT BRAIN: FAIL.
    The route exists (POST /brain/index, POST /brain/ask) and the module exists,
    but the UI never exposes a way to build a brain index -- CreateStudioView has
    no brain tab, and no API call builds or queries a brain. The brain is
    reachable but not usable.

P2  CODING AGENT: FAIL.
    agent_cli_path() returns None (no claude binary). The tool fails honestly with
    "Claude Code is not installed".

P3  WORKTREES: FAIL.
    No git-worktree creation anywhere in jarvis/; the only hit is a comment in
    jarvis/api/workspace_routes.py that describes /workspaces as "a controlled
    worktree" -- there is no such feature.

P4  GENERATED-CODE SAFETY: PASS.
    jarvis/core/generative_canvas.py (added in fff2ff3) interprets calculator
    expressions from an AST allowlist (numbers, names, +-*/%**, parentheses);
    nothing is passed to eval(). RCE probes are refused.

P5  VERIFICATION HONESTY: PASS.
    mission_runner._verifier_from_spec returns None for unknown/malformed
    specs; _verify_all records that as ConditionStatus.UNKNOWN, never VERIFIED.

P6  NATIVE NAVIGATION: PASS (overloaded, as expected).
    ContentView.swift has 54 NavItem cases in 8 sidebar groups (61 total
    declarations). Grouped; still a very large sidebar.

"""
