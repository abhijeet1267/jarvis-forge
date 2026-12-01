# F1/F2 independent re-verification on final revision bdc14f8 (2026-12-02)

The Campaign-5 independent review ran BEFORE the F1/F2 fixes. Re-verified on the
final revision:

- **F1** (credential scrub): with PGPASSWORD, MYSQL_PWD, REDISCLI_AUTH,
  DATABASE_URL, MONGODB_URI, DOCKER_AUTH_CONFIG, GITHUB_TOKEN, SECRET_KEY,
  JARVIS_LLM_API_KEY all set to synthetic values, `scrubbed_child_env` drops ALL
  of them; PATH/HOME survive; JARVIS_HOME repointed to .vantage-test-home.
- **F2** (discovery redirect): a local fixture returning 302 → a sink port is
  NOT followed (sink receives zero requests). Redirect refusal holds.

Both fixes are present and effective on bdc14f8. (Evidence: probes above.)
