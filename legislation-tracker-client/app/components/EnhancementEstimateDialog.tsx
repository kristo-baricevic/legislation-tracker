"use client";
import { useId } from "react";
import StackDialog from "./ModalStack";
import type { BillEnhancementEstimate, EnhancementConfirmation } from "@/lib/api";

export function confirmationFromEstimate(estimate: BillEnhancementEstimate): EnhancementConfirmation | null {
  if (!estimate.source_fingerprint || !estimate.request_fingerprint || estimate.credential_revision == null) return null;
  return {
    ...(estimate.rerun_after ? { rerun_after: estimate.rerun_after } : {}),
    source_fingerprint: estimate.source_fingerprint,
    request_fingerprint: estimate.request_fingerprint,
    credential_revision: estimate.credential_revision,
  };
}


export function EnhancementEstimateDialog({ estimate, title, unknownOutcome, submitting, submitEnhancement, onCancel }: {
  estimate: BillEnhancementEstimate; title?: string; unknownOutcome?: boolean; submitting: boolean;
  submitEnhancement: () => void; onCancel: () => void;
}) {
  const titleId = useId();
  const coverage = estimate.reader_coverage;
  const externalDefinitionsOnly = coverage && coverage.unavailable_count > 0 && coverage.unavailable.length === coverage.unavailable_count && coverage.unavailable.every(item => item.reason === "external_definition");
  const budget = estimate.aggregate_budget;
  const input = estimate.estimated_input_tokens;
  const output = budget?.maximum_output ?? estimate.max_output_tokens;
  return <StackDialog identity={titleId} titleId={titleId} size="confirmation" className="rounded-xl border border-slate-300 bg-white p-6 text-sm text-slate-900 shadow-xl backdrop:bg-black/40" onClose={() => { if (!submitting) onCancel(); }}>
    <h2 id={titleId} className="text-xl font-semibold">Confirm enhancement</h2>
    {title && <p className="mt-1 text-base">{title}</p>}
    {coverage && <p className="mt-4">Enhance {coverage.selected_count.toLocaleString()} of {coverage.total_count.toLocaleString()} items.{externalDefinitionsOnly ? ` The bill refers to other laws for ${coverage.unavailable_count === 1 ? "1 definition" : `${coverage.unavailable_count} definitions`}.` : coverage.unavailable_count > 0 && ` ${coverage.unavailable_count} will keep their original wording.`}</p>}
    {estimate.coverage_notice && <p className="mt-2">{estimate.coverage_notice}</p>}
    <p className="mt-4 font-medium">{estimate.cost_status === "free" ? "This model has no token charges." : "Your provider may charge your account."} {budget && `Up to ${budget.maximum_calls.toLocaleString()} calls.`}</p>
    {unknownOutcome && <p className="mt-2 font-semibold text-amber-900">The previous request may have completed. Continuing could charge you twice.</p>}
    {(input != null || output != null) && <p className="mt-2 text-slate-700">
      {input != null && <span>{input.toLocaleString()} estimated input tokens</span>}
      {input != null && output != null && " · "}
      {output != null && <span>{output.toLocaleString()} maximum output tokens</span>}
    </p>}
    <details className="mt-4 border-y border-slate-200 py-3">
      <summary className="cursor-pointer font-medium">Estimate details</summary>
      <div className="mt-2 space-y-1 text-slate-700">
        {estimate.requested_model && <p>{[estimate.provider, estimate.requested_model].filter(Boolean).join(" · ")}</p>}
        {!budget && <p>Limits apply per call, with up to one additional citation-repair request.</p>}
        {estimate.glossary_coverage && <p>All {estimate.glossary_coverage.eligible_definitions} eligible definitions in {estimate.glossary_coverage.batch_count} glossary batches</p>}
      </div>
    </details>
    <div className="mt-5 flex flex-wrap justify-end gap-3">
      <button autoFocus type="button" onClick={onCancel} disabled={submitting} className="rounded-md border border-slate-400 px-4 py-2 font-semibold disabled:opacity-50">Cancel</button>
      <button type="button" onClick={submitEnhancement} disabled={submitting} className="rounded-md bg-slate-900 px-4 py-2 font-semibold text-white disabled:opacity-50">
        {submitting ? "Starting…" : "Confirm and enhance"}
      </button>
    </div>
  </StackDialog>;
}
