# Enhancement maintenance

- [x] Retire the three executors that the current configuration bypasses for new enhancements: the batched reader without the `claims-1` contract, the `2.0-source-first` executor, and the legacy enhancement executor.

  Retired the `2.0-source-first` executor (backend modules, settings flag, provider methods, frontend renderer), the legacy `1.1–1.3` executor (planner fallback, worker path, `glossary.py`), and the non-`claims-1` batched reader executor (`LLM_CLAIM_READER_ENABLED` toggle, non-`claims-1` loop in `reader_batches.py`, `reader_work.py`). Kept shared batching used by `claims-1`, read-only validation/display for previously published `1.1–1.4` readers, and provider-charge reconciliation fences.
