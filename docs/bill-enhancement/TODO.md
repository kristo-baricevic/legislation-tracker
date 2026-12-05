# Enhancement maintenance

- [ ] Retire the three executors that the current configuration bypasses for new enhancements: the batched reader without the `claims-1` contract, the `2.0-source-first` executor, and the legacy enhancement executor.

  Trace planner flags, queued attempts, worker retries and recovery commands before deleting each executor. Migrate or drain work that still depends on it. Keep shared batching used by `claims-1`. Verify that previously published readers still open, retries respect existing provider-charge reservations, and a newly confirmed enhancement completes through `claims-1`.
