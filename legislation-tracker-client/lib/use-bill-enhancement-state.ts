"use client";

import { useCallback, useState } from "react";
import type { BillEnhancement } from "./api";

type Snapshot = { job: BillEnhancement | null; reader: BillEnhancement | null };
const empty: Snapshot = { job: null, reader: null };

// Job progress drives the controls. Only an initial lookup or a finished job
// may replace the single publication used by every reading section.
export function useBillEnhancementState() {
  const [state, setState] = useState(empty);
  const update = useCallback((job: BillEnhancement | null, initial = false) => {
    setState(previous => {
      if (!job) return empty;
      const unfinished = job.status === "pending" || job.status === "running" || job.status === "paused";
      if (unfinished && !initial) return { job, reader: previous.reader };
      const candidate = job.active_reader !== undefined ? job.active_reader : job;
      // On a fresh visit during a retry, an older publication of the same
      // bill is fine, but a checkpoint from the current attempt is not.
      if (unfinished && candidate?.published_attempt_id != null &&
          candidate.published_attempt_id === job.latest_attempt?.id) return { job, reader: null };
      const reader = candidate?.status === "succeeded" && candidate.result &&
        (candidate.source_compatible ?? !candidate.stale) ? candidate : null;
      return { job, reader: reader ?? (!initial && !job.stale && job.status !== "succeeded" ? previous.reader : null) };
    });
  }, []);
  return [state, update] as const;
}
