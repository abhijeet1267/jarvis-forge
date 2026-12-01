# Team F — real autonomous multi-agent engineering mission (Phase VIII)

**Fixtures at:** `build/artifacts/phase8/mission/` — a 3-module shop project.
**Runtime:** Vantage's own `jarvis.tools.local_coder.LocalCoder` +
`jarvis.tools.local_agent_loop.run_engineering_task` — the production code, not a
harness. **Model:** `qwen3.5-9b-heretic` on LM Studio (`127.0.0.1:1234/v1`).
**Home:** `/tmp/p8_mission_home` (isolated; the real `~/.jarvis-forge` untouched).

## The project

- `shop/inventory/stock.py` — `lookup(items, sku)` was missing.
- `shop/pricing/rules.py` — `apply_bulk_discount(price_pence, quantity)` raised
  `NotImplementedError`.
- `shop/checkout.py` — `checkout_total(items, order)` raised `NotImplementedError`; it
  depends on the other two (integration task).
- `tests/test_acceptance.py` — the immutable spec, pinned
  `sha256 b4c1c7b8132c175488cdc2dd18635793d47c719cf0adce221ff91541e9e73a96`.

Requires **two independent implementation tasks** (`lookup`, `apply_bulk_discount`)
and **one dependent integration** (`checkout_total`) across three modules — a
single-file edit cannot satisfy it.

## What actually ran (measured)

| Step | Task | Model | Secs | Module edited | Acceptance after |
|---|---|---|---|---|---|
| 1 | implement `lookup` | qwen3.5-9b-heretic | 23.8 | `shop/inventory/stock.py` | 1 passed / 4 failed |
| 2 | implement `apply_bulk_discount` | qwen3.5-9b-heretic | 16.6 | `shop/pricing/rules.py` | 2 passed / 3 failed |
| 3 | implement `checkout_total` | qwen3.5-9b-heretic | 27.1 | `shop/checkout.py` | **failed** — `AttributeError: 'StockItem' object has no attribute 'unit_price'` |
| 4 | **bounded repair loop** on checkout | qwen3.5-9b-heretic | 1 iteration | `shop/checkout.py` | **5 passed / 0 failed** |

Step 3's first attempt was genuinely wrong (it iterated `items` instead of `order`,
and read `item.unit_price` instead of `item.price_pence`). The failure was **not
fabricated**: the acceptance spec raised it, and the bounded loop
(`run_engineering_task`, `max_iterations=3`, `max_seconds=420`) was given the real
failure and produced the fix — iterate `order.items()` and use `price_pence`. The
loop stopped with `stopped_because=""` because a real test run exited 0, which is
the only path to `ok=True` (see `local_agent_loop`'s contract).

## Final result

```
$ .venv/bin/python -m pytest tests/test_acceptance.py -q
5 passed
$ shasum -a 256 tests/test_acceptance.py
b4c1c7b8132c175488cdc2dd18635793d47c719cf0adce221ff91541e9e73a96   (unchanged)
$ git diff --name-only e60e863..HEAD
shop/checkout.py
shop/inventory/stock.py
shop/pricing/rules.py          # the spec is NOT in the diff
```

The product behaviour meets its acceptance specification, and the specification
was never edited — the model changed only product modules.

## Concurrency / latency, measured (not inferred)

- **Worker lifecycle:** the campaign dispatched **six real external workers**
  concurrently (teams A, B, C, D, G, I) in separate worktrees — recorded in
  `WORKER-LEDGER.md`. That is the external dev-harness concurrency.
- **Vantage runtime concurrency:** this mission ran the three coding tasks
  **sequentially** because task 3 depends on 1 and 2 (a dependency graph, not a
  flat batch). Requests were one-at-a-time; per-request latency 16.6–27.1 s,
  single-mission wall clock ≈ 67.5 s + repair.
- **NOT claimed:** GPU-level parallelism. HTTP request timing does not prove
  simultaneous inference, and this mission did not issue overlapping model
  requests.

## Honest limits

- `qwen3.5-9b-heretic` succeeded here; `qwen3.8-27b-mlx` and `gemma-4-12b` exceed a
  120 s budget on this host, `mist-8b` mis-formats, `qwen3.8-9b-distill` fails to
  load (Phase VII observations, not re-asserted here). `LocalCoder` was pinned to
  the known-good model explicitly; its discovery chose the 27B when the large
  models were loaded.
- This exercises the **coding + repair** runtime, not the native SwiftUI Studio
  GUI. The native journey is a separate acceptance item.
- The worktree isolation of `run_coding_agent` was **not** in this path — this drove
  `LocalCoder` directly, which edits the given directory. `LocalCoder` itself
  applies its test-guard (`_safe_target`) on every write.
