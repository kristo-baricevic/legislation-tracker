"use client";
import { useId } from "react";
import { ModalHeader, ModalTitle, ModalActions, ModalButton } from "./ModalControls";
import StackDialog from "./ModalStack";
import type { BillEnhancementEstimate, EnhancementConfirmation } from "@/lib/api";

export function unfinishedPartsLabel(count: number) {
  return `${count.toLocaleString()} unfinished ${count === 1 ? "part" : "parts"}`;
}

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
  const unfinishedCount = estimate.unfinished_part_count ?? 0;
  const unfinishedOnly = unfinishedCount > 0;
  const coverage = !unfinishedOnly && estimate.reader_coverage;
  const externalDefinitionsOnly = coverage && coverage.unavailable_count > 0 && coverage.unavailable.length === coverage.unavailable_count && coverage.unavailable.every(item => item.reason === "external_definition");
  const budget = estimate.aggregate_budget;
  const input = estimate.estimated_input_tokens;
  const output = budget?.maximum_output ?? estimate.max_output_tokens;
  return <StackDialog identity={titleId} titleId={titleId} size="confirmation" className="text-sm" onClose={() => { if (!submitting) onCancel(); }}>
    <div className="grid gap-4">
      <ModalHeader>
        <ModalTitle id={titleId}>{unfinishedOnly ? "Retry unfinished parts?" : "Confirm enhancement"}</ModalTitle>
        {title && <p className="m-0 text-base">{title}</p>}
      </ModalHeader>
      <div className="grid gap-2 leading-5 [&>p]:m-0">
        {unfinishedOnly && <p>{unfinishedPartsLabel(unfinishedCount)}</p>}
        {!unfinishedOnly && !!estimate.claim_review_batches && <p>Review the bill text in {estimate.claim_review_batches} {estimate.claim_review_batches === 1 ? "batch" : "batches"}.</p>}
        {coverage && <p>Enhance {coverage.selected_count.toLocaleString()} of {coverage.total_count.toLocaleString()} items.{externalDefinitionsOnly ? ` The bill refers to other laws for ${coverage.unavailable_count === 1 ? "1 definition" : `${coverage.unavailable_count} definitions`}.` : coverage.unavailable_count > 0 && ` ${coverage.unavailable_count} will keep their original wording.`}</p>}
        {estimate.coverage_notice && <p>{estimate.coverage_notice}</p>}
        {estimate.glossary_coverage && <p>All {estimate.glossary_coverage.eligible_definitions} eligible definitions in {estimate.glossary_coverage.batch_count} glossary batches</p>}
        <p className="font-medium">{estimate.cost_status === "free" ? "This model has no token charges." : "Your provider may charge your account."} {budget && `Up to ${budget.maximum_calls.toLocaleString()} calls.`}</p>
        {unknownOutcome && <p className="font-semibold text-amber-900">The previous request may have completed. Continuing could charge you twice.</p>}
        {input != null && <p>{input.toLocaleString()} {unfinishedOnly ? "maximum input tokens" : "estimated input tokens"}</p>}
        {output != null && <p>{output.toLocaleString()} maximum output tokens</p>}
        {!budget && <p>Limits apply per call, with up to one additional citation-repair request.</p>}
        {estimate.requested_model && <p>{[estimate.provider, estimate.requested_model].filter(Boolean).join(" · ")}</p>}
      </div>
      <ModalActions>
      <ModalButton autoFocus type="button" onClick={onCancel} disabled={submitting} >Cancel</ModalButton>
      <ModalButton type="button" onClick={submitEnhancement} disabled={submitting} variant="primary">
        {submitting ? "Starting…" : unfinishedOnly ? "Confirm retry" : "Confirm and enhance"}
      </ModalButton>
      </ModalActions>
    </div>
  </StackDialog>;
}
