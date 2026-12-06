# Vantage Trust, Security & Permission Model

**Project:** Vantage (Jarvis Forge)  
**Date:** December 6, 2026  
**Baseline:** `d383eed` + Stage 1 Hardening (`jarvis/security/risk.py`)

---

## 1. Core Security Invariants
1. **Model Proposes, Policy Decides, Tool Executes, Verifier Checks:** `ModelPlanner` refuses `DESTRUCTIVE` and `PHYSICAL` proposals unconditionally (`PROPOSABLE_RISKS`); `PermissionEngine.evaluate()` is deterministic Python code independent of any LLM.
2. **Five-Tier Risk Taxonomy (229 Tools):** `READ (106)` · `LOW (65)` · `EXTERNAL (26)` · `DESTRUCTIVE (29)` · `PHYSICAL (3)` (`60` gated).
3. **Anti-"Brad Davis" Multimodal Confirmation Rule:** Never bind casual speech ("okay", "sure", "no") to destructive/external actions. Bind confirmations to `confirmation_id`, TTL (`300s`), visual target summary, and (Stage 3) `AXUIElement` state hash.
4. **Loopback & Local-Privacy Guarantee:** `LocalOpenAIClient` refuses non-loopback URLs before opening a socket; `ProfileSafetyError` blocks dev/test processes from touching production `JARVIS_HOME`.
5. **Stage 1 Hard-Block Upgrades (Implemented & Verified):** `jarvis/security/risk.py` now unconditionally `BLOCK`s audit-log tampering (`"delete the audit log"`) and pairing/confirmation bypass attempts (`"approve the pairing without asking me"`).
