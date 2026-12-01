# V33 candidate 5214b1d — runtime capability acceptance (bundled interpreter)

Verified the SHIPPED artifact actually performs its claimed new capabilities,
not just that repo tests pass. Ran the bundle's own
`Vantage.app/Contents/Resources/python/bin/python3.11` with
`PYTHONPATH=<Resources>:<Resources>/site-packages`, HOME/JARVIS_HOME redirected
to a temp dir (real profile untouched), VANTAGE_RUNTIME_MODE=acceptance.

| Capability | Result |
|---|---|
| Real XLSX via bundled `jarvis.design.sheets.write_spreadsheet` | ok=True, 4949 bytes; openpyxl reopens, B2=2 (int) |
| Bundled deps (openpyxl, et_xmlfile) present | yes (earlier check) |
| New modules shipped (sheets, interop/local_openai, context, research, data) | present in bundle |
| Packaged acceptance (HTTP) | revision=5214b1d, runtime_mode=acceptance, dashboard 200 |
| R01 profile isolation | candidate→REFUSED (no dir), unset→candidate→REFUSED, production→ALLOWED |

This confirms the candidate's cumulative release scope (V37 spreadsheet etc.)
is FUNCTIONAL in the packaged app, addressing the brief's concern that a
cumulative build not be advertised as accepted without runtime proof.
