"use client";
import ActionButton from "@/app/components/ActionButton";
import LoadingSpinner from "@/app/components/LoadingSpinner";
import { useBillEnhancementState } from "@/lib/use-bill-enhancement-state";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import CardTooltip from "@/app/components/CardTooltip";
import { EnhancementEstimateDialog, confirmationFromEstimate, unfinishedPartsLabel } from "@/app/components/EnhancementEstimateDialog";

import {
  ApiError,
  createBillEnhancement,
  getBillEnhancement,
  getBillEnhancementEstimate,
  getBillEnhancements,
  getLatestBillEnhancement,
  getPublicBillReader,
  getPublicCapabilities,
  getSession,
  retryBillEnhancement,
  type BillEnhancement,
  type BillEnhancementEstimate,
  type BillEnhancementsPage,
  type EnhancementCitedSource,
} from "@/lib/api";

function CitedSources({ sources }: { sources: EnhancementCitedSource[] }) {
  if (!sources.length) return null;
  return (
    <details className="mt-2 text-xs text-slate-600 dark:text-green-500">
      <summary className="cursor-pointer underline underline-offset-2">Read bill text</summary>
      <div className="mt-2 space-y-3">
      {sources.map((source, index) => (
        <div key={`${source.source_ref}:${source.start_char}:${index}`} className="border-l-2 border-amber-400 pl-3 text-xs">
          <p className="font-semibold text-amber-800 dark:text-amber-300">
            <span>{source.label}</span>
            {source.section_label ? ` · ${source.section_label}` : ""}
          </p>
          <blockquote className="mt-2 whitespace-pre-wrap text-slate-700 dark:text-green-500">
            {source.quoted_text}
          </blockquote>
        </div>
      ))}
      </div>
    </details>
  );
}

function EnhancementResult({ enhancement }: { enhancement: BillEnhancement }) {
  const result = enhancement.result;
  if (!result) return null;
  if (result.schema_version === "1.4") {
    const policyChanges = result.source_review?.policy_changes ?? [];
    const financialItems = result.source_review?.financial_items ?? [];
    const additionalChanges = result.source_review?.additional_changes ?? [];
    const explanations = result.explanations ?? [];
    const coverageGaps = result.coverage_gaps ?? [];
    const hasContent =
      result.summary.length > 0 ||
      policyChanges.length > 0 ||
      financialItems.length > 0 ||
      additionalChanges.length > 0 ||
      explanations.length > 0;
    if (!hasContent) {
      return <p className="mt-3 text-sm text-slate-600 dark:text-green-500">No displayable analysis content in this result.</p>;
    }
    return (
      <div className="mt-3 max-w-3xl space-y-5 font-sans leading-relaxed text-slate-900 dark:text-green-200">
        {coverageGaps.length > 0 && (
          <p className="text-xs text-amber-900 dark:text-amber-300">
            {coverageGaps.length} source {coverageGaps.length === 1 ? "passage" : "passages"} had unfinished coverage.
          </p>
        )}
        {result.summary.length > 0 && (
          <section>
            <h3 className="text-sm font-semibold">Summary</h3>
            <div className="mt-2 space-y-3">
              {result.summary.map((item, index) => (
                <div key={`summary-${index}`}>
                  <p>{item.text}</p>
                  <CitedSources sources={item.cited_sources} />
                </div>
              ))}
            </div>
          </section>
        )}
        {policyChanges.length > 0 && (
          <section>
            <h3 className="text-sm font-semibold">Policy changes ({policyChanges.length})</h3>
            <ul className="mt-2 space-y-4">
              {policyChanges.map((item, index) => (
                <li key={`policy-${index}`}>
                  {item.title && <p className="font-semibold">{item.title}</p>}
                  <p>{item.text}</p>
                  <CitedSources sources={item.cited_sources} />
                </li>
              ))}
            </ul>
          </section>
        )}
        {financialItems.length > 0 && (
          <section>
            <h3 className="text-sm font-semibold">Money ({financialItems.length})</h3>
            <ul className="mt-2 space-y-4">
              {financialItems.map((item, index) => (
                <li key={`money-${index}`} className="border-l-2 border-amber-400 pl-3">
                  <p className="font-semibold">
                    {item.label}
                    {item.amount_display ? ` · ${item.amount_display}` : ""}
                  </p>
                  <p>{item.text}</p>
                  <CitedSources sources={item.cited_sources} />
                </li>
              ))}
            </ul>
          </section>
        )}
        {additionalChanges.length > 0 && (
          <section>
            <h3 className="text-sm font-semibold">Additional changes ({additionalChanges.length})</h3>
            <ul className="mt-2 space-y-3">
              {additionalChanges.map((item, index) => (
                <li key={`additional-${index}`}>
                  <p>{item.text}</p>
                  <CitedSources sources={item.cited_sources} />
                </li>
              ))}
            </ul>
          </section>
        )}
        {explanations.length > 0 && (
          <section>
            <h3 className="text-sm font-semibold">Explanations ({explanations.length})</h3>
            <ul className="mt-2 space-y-3">
              {explanations.map((item) => (
                <li key={item.target_id}>
                  <p>{item.status === "explained" ? item.text : item.original_text}</p>
                  {item.status === "unresolved" && <p className="text-xs text-slate-600 dark:text-green-500">{item.unresolved_reason}</p>}
                  <CitedSources sources={item.cited_sources} />
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    );
  }
  return (
    <div className="mt-5 max-w-3xl space-y-6 font-sans leading-relaxed text-slate-900 dark:text-green-200">
      {enhancement.coverage_notice && <p className="text-sm text-amber-900 dark:text-amber-300">{enhancement.coverage_notice}</p>}
      {result.overview.length > 0 && (
        <section>
          <h3 className="text-base font-semibold">Summary</h3>
          <ul className="mt-2 space-y-4">
            {result.overview.map((item, index) => (
              <li key={`${item.text}-${index}`}>
                <p>{item.text}</p>
                <CitedSources sources={item.cited_sources} />
              </li>
            ))}
          </ul>
        </section>
      )}
      {result.key_impacts.length > 0 && (
        <section className="mt-6">
          <h3 className="text-base font-semibold">What would change</h3>
          <ul className="mt-2 list-disc space-y-3 pl-5">
            {result.key_impacts.map((item, index) => (
              <li key={`${item.text}-${index}`}>
                <p>{item.text}</p>
                <CitedSources sources={item.cited_sources} />
              </li>
            ))}
          </ul>
        </section>
      )}
      {result.obligations.length > 0 && (
        <details className="mt-6 border-t border-slate-300 pt-4 dark:border-green-900/70">
          <summary className="cursor-pointer font-semibold">Requirements and conditions ({result.obligations.length})</summary>
          <ul className="mt-2 space-y-4">
            {result.obligations.map((item, index) => (
              <li key={`${item.action}-${index}`}>
                <p>{item.funding_text ?? <><strong>{item.actor}</strong> {({ required: "must", prohibited: "must not", permitted: "may", unspecified: "" } as const)[item.modality]} {item.action}</>}</p>
                {!item.funding_text && item.conditions && <p className="mt-1 text-sm text-slate-600 dark:text-green-500">{item.conditions}</p>}
                <CitedSources sources={item.cited_sources} />
              </li>
            ))}
          </ul>
        </details>
      )}
      {(["funding", "timing"] as const).map((kind) => result.funding_and_timing.some((item) => item.kind === kind) && (
        <section key={kind} className="mt-6">
          <h3 className="text-base font-semibold">{kind === "funding" ? "Money and its purpose" : "Dates and deadlines"}</h3>
          <ul className="mt-2 space-y-4">
            {result.funding_and_timing.filter((item) => item.kind === kind).map((item, index) => (
              <li key={`${item.text}-${index}`} className="border-l-2 border-amber-400 pl-4">
                <p>{item.text}</p>
                <CitedSources sources={item.cited_sources} />
              </li>
            ))}
          </ul>
        </section>
      ))}
      {result.uncertain_language.length > 0 && (
        <details className="mt-6 border-t border-slate-300 pt-4 dark:border-green-900/70">
          <summary className="cursor-pointer font-semibold">Wording to review ({result.uncertain_language.length})</summary>
          <ul className="mt-2 space-y-4">
            {result.uncertain_language.map((item, index) => (
              <li key={`${item.text}-${index}`}>
                <p>{item.text}</p>
                <p className="mt-1 text-sm text-slate-600 dark:text-green-500">Why it matters: {item.why_it_matters}</p>
                <CitedSources sources={item.cited_sources} />
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}


function EnhancementUnavailable({ reason }: { reason: string | null }) {
  if (reason === "reconciliation_required") return "The previous provider request may have been charged. Its outcome must be reconciled before retrying.";
  if (reason === "concrete_model_required") {
    return <p>Select a specific free model in <Link href="/settings" className="underline">Settings</Link> and validate it before enhancing this bill.</p>;
  }
  if (reason === "unsupported_jurisdiction") {
    return (
      <p className="mt-4 text-sm text-slate-700 dark:text-green-500">
        AI enhancement is currently available only for federal bills.
      </p>
    );
  }
  if (reason === "source_unavailable") {
    return (
      <p className="mt-4 text-sm text-slate-700 dark:text-green-500">
        AI enhancement is unavailable because no stored bill text or usable cited provisions are available yet.
      </p>
    );
  }
  if (reason === "request_too_large") {
    return (
      <p className="mt-4 text-sm text-slate-700 dark:text-green-500">
        The stored bill material cannot fit within the configured request safety limits.
      </p>
    );
  }
  return (
    <p className="mt-4 text-sm text-slate-700 dark:text-green-500">
      Configure and validate an enabled provider key in <Link href="/settings" className="font-semibold underline">Settings</Link> before enhancing this bill.
    </p>
  );
}

function historyDate(value: string): string {
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(value));
}

import { useAiGlossary, ReaderModeSwitch } from "./ai-glossary-context";
import { subscribePersonalizedChanges } from "@/lib/personalized-scope";

function ControlsSlot({ targetId, children }: { targetId?: string; children: ReactNode }) {
  const [target, setTarget] = useState<HTMLElement | null>(null);
  useEffect(() => { setTarget(targetId ? document.getElementById(targetId) : null); }, [targetId]);
  if (!targetId) return <>{children}</>;
  return target ? createPortal(children, target) : null;
}

export default function BillEnhancementPanel({
  billId,
  jurisdiction,
  title,
  controlsTargetId,
}: {
  billId: number;
  jurisdiction: string;
  title?: string;
  controlsTargetId?: string;
}) {
  const [signedIn, setSignedIn] = useState<boolean | null>(null);
  const [isSuperuser, setIsSuperuser] = useState(false);
  const [featureAvailable, setFeatureAvailable] = useState<boolean | null>(null);
  const [estimate, setEstimate] = useState<BillEnhancementEstimate | null>(null);
  const [{ job: enhancement, reader: activeReader }, setEnhancement] = useBillEnhancementState();
  const [selectedHistoryId, setSelectedHistoryId] = useState<number | null>(null);
  const [selectedHistory, setSelectedHistory] = useState<BillEnhancement | null>(null);
  const [historyLoadingId, setHistoryLoadingId] = useState<number | null>(null);
  const [historyNotice, setHistoryNotice] = useState<{ id: number; message: string; attempts?: BillEnhancement["attempts"] } | null>(null);
  const historySelection = useRef(0);
  const [history, setHistory] = useState<BillEnhancementsPage | null>(null);
  const [historyPage, setHistoryPage] = useState(1);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [loading, setLoading] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [sessionRevision, setSessionRevision] = useState(0);
  const [liveFailure, setLiveFailure] = useState(false);
  const generation = useRef(0);
  useEffect(() => subscribePersonalizedChanges(change => {
    // Following interests does not change the bill's reader or account.
    // Only an actual session change should clear the mounted analysis.
    if (change.kind !== "session") return;
    generation.current += 1;
    setSignedIn(null);
    setIsSuperuser(false);
    setEnhancement(null);
    setSessionRevision(value => value + 1);
  }), [setEnhancement]);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<"create" | "retry" | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const isFederal = jurisdiction.trim().toLowerCase() === "federal";
  const { setEnhancement: publishGlossary, setAnalysisPending, setMode } = useAiGlossary();
  const displayedReader = selectedHistory ?? activeReader;
  useEffect(() => {
    // Publish the chosen reader and release the placeholder together. Never
    // interpret an unresolved lookup as "no enhancement" on the initial paint.
    setAnalysisPending(signedIn === null || featureAvailable === null || loading);
    if (signedIn === null || !featureAvailable) publishGlossary(null);
    else publishGlossary(displayedReader);
  }, [displayedReader, signedIn, featureAvailable, loading, publishGlossary, setAnalysisPending]);
  useEffect(() => {
    publishGlossary(null);
    return () => publishGlossary(null);
  }, [billId, publishGlossary]);

  useEffect(() => {
    let active = true;
    generation.current += 1;
    setSignedIn(null);
    setIsSuperuser(false);
    setFeatureAvailable(null);
    setEstimate(null);
    setEnhancement(null);
    setSelectedHistoryId(null);
    setSelectedHistory(null);
    setHistoryLoadingId(null);
    setHistoryNotice(null);
    historySelection.current += 1;
    setHistory(null);
    setHistoryPage(1);
    setError(null);
    setConfirming(null);
    setLoading(false);
    setPreparing(false);
    setSubmitting(false);
    setLiveFailure(false);

    async function load() {
      if (Number.isNaN(billId)) {
        setFeatureAvailable(false);
        return;
      }
      const session = await getSession().catch(() => null);
      const authenticated = Boolean(session);
      if (!active) return;
      setSignedIn(authenticated);
      setIsSuperuser(session?.user.is_superuser === true);
      try {
        const capabilities = await getPublicCapabilities();
        if (!active) return;
        setFeatureAvailable(capabilities.llm_enhancements);
        if (!capabilities.llm_enhancements || !isFederal) return;
      } catch {
        if (active) setFeatureAvailable(false);
        return;
      }

      setLoading(true);
      try {
        const latest = authenticated ? await getLatestBillEnhancement(billId) : await getPublicBillReader(billId);
        if (!active) return;
        setEnhancement(latest, true);
      } catch (reason) {
        if (!active) return;
        if (reason instanceof ApiError && reason.status === 401) setSignedIn(false);
        else setError("Could not load AI enhancement.");
      } finally {
        if (active) setLoading(false);
      }
    }

    void load();
    return () => {
      active = false;
      generation.current += 1;
    };
  }, [billId, isFederal, sessionRevision, setEnhancement]);

  async function prepareEnhancement(rerun = false, unfinishedOnly = false) {
    if (preparing || confirming || submitting) return;
    const owner = generation.current;
    setPreparing(true);
    setError(null);
    setLiveFailure(false);
    try {
      const nextEstimate = rerun ? await getBillEnhancementEstimate(billId, true) : await getBillEnhancementEstimate(billId);
      if (owner !== generation.current) return;
      const matching = nextEstimate.matching_enhancement;
      if (unfinishedOnly && enhancement && matching?.id === enhancement.id && nextEstimate.can_enhance) {
        const freshCount = nextEstimate.unfinished_part_count ?? 0;
        if (freshCount !== enhancement.unfinished_part_count) {
          setEnhancement({ ...enhancement, unfinished_part_count: freshCount, has_unfinished_parts: freshCount > 0 });
        }
        if (freshCount <= 0) return;
      }
      if (unfinishedOnly && nextEstimate.can_enhance && (!nextEstimate.matching_enhancement?.latest_attempt?.retry_allowed
        || nextEstimate.matching_enhancement.id !== enhancement?.id)) {
        setError("This partial result can’t be retried with the current settings.");
        return;
      }
      setEstimate(nextEstimate);
      if (nextEstimate.unavailable_reason === "shared_enhancement_available" && nextEstimate.matching_enhancement) {
        const shared = await getBillEnhancement(billId, nextEstimate.matching_enhancement.id);
        if (owner === generation.current) { setEnhancement(shared); setEstimate(null); }
        return;
      }
      if (nextEstimate.can_enhance) {
        setConfirming(nextEstimate.matching_enhancement?.latest_attempt?.retry_allowed ? "retry" : "create");
      }
    } catch (reason) {
      if (owner !== generation.current) return;
      if (reason instanceof ApiError && reason.status === 401) setSignedIn(false);
      else setError("Could not prepare AI enhancement.");
    } finally {
      if (owner === generation.current) setPreparing(false);
    }
  }

  useEffect(() => {
    if (signedIn !== true || !isSuperuser || featureAvailable !== true || !isFederal) return;
    let active = true;
    setHistoryLoading(true);
    void getBillEnhancements(billId, { page: historyPage, pageSize: 20 })
      .then((nextHistory) => {
        if (active) setHistory(nextHistory);
      })
      .catch((reason) => {
        if (!active) return;
        if (reason instanceof ApiError && reason.status === 401) setSignedIn(false);
        else setError("Could not load enhancement history.");
      })
      .finally(() => {
        if (active) setHistoryLoading(false);
      });
    return () => {
      active = false;
    };
  }, [billId, featureAvailable, historyPage, isFederal, signedIn, isSuperuser]);

  const shouldPoll = Boolean(
    enhancement && ["pending", "running"].includes(enhancement.status),
  );
  const enhancementId = enhancement?.id ?? null;
  const pollDelaySeconds = Math.max(1, enhancement?.poll_after_seconds ?? 2);
  useEffect(() => {
    if (enhancementId == null || !shouldPoll) return;
    let active = true;
    let timer: number | undefined;

    const schedule = (delaySeconds: number) => {
      timer = window.setTimeout(poll, delaySeconds * 1000);
    };
    const poll = async () => {
      try {
        const updated = await getBillEnhancement(billId, enhancementId);
        if (!active) return;
        setError(null);
        setEnhancement(updated);
        setLiveFailure(["failed", "refused", "outcome_unknown"].includes(updated.status));
        setHistory((current) => current ? {
          ...current,
          results: current.results.map((item) => item.id === updated.id ? updated : item),
        } : current);
        if (["pending", "running"].includes(updated.status)) {
          schedule(Math.max(1, updated.poll_after_seconds ?? 2));
        }
      } catch (reason) {
        if (!active) return;
        if (reason instanceof ApiError && reason.status === 401) {
          setSignedIn(false);
          return;
        }
        setError("Could not refresh AI enhancement.");
        schedule(pollDelaySeconds);
      }
    };

    schedule(pollDelaySeconds);
    return () => {
      active = false;
      if (timer != null) window.clearTimeout(timer);
    };
  }, [billId, enhancementId, pollDelaySeconds, shouldPoll, setEnhancement]);

  function clearSelectedHistory() {
    historySelection.current += 1;
    setSelectedHistoryId(null);
    setSelectedHistory(null);
    setHistoryLoadingId(null);
    setHistoryNotice(null);
  }

  async function selectHistoryItem(item: BillEnhancement) {
    if (activeReader?.id === item.id) {
      clearSelectedHistory();
      setMode("ai");
      return;
    }
    const owner = generation.current;
    const requestId = ++historySelection.current;
    setHistoryLoadingId(item.id);
    setHistoryNotice(null);
    try {
      const selected = await getBillEnhancement(billId, item.id);
      if (owner !== generation.current || requestId !== historySelection.current) return;
      const canDisplay =
        selected.status === "succeeded" &&
        Boolean(selected.result) &&
        (selected.source_compatible ?? !selected.stale);
      if (!canDisplay) {
        const message = !selected.result
          ? selected.status === "succeeded"
            ? "Cannot display: saved result did not pass current validation checks."
            : `No saved analysis for this run (${selected.status.replaceAll("_", " ")}).`
          : "Cannot display on the bill page: this result is for an older bill version.";
        setHistoryNotice({ id: item.id, message, attempts: selected.attempts });
        return;
      }
      setSelectedHistoryId(selected.id);
      setSelectedHistory(selected);
      setMode("ai");
    } catch (reason) {
      if (owner !== generation.current || requestId !== historySelection.current) return;
      if (reason instanceof ApiError && reason.status === 401) setSignedIn(false);
      else setHistoryNotice({ id: item.id, message: "Could not load the selected enhancement." });
    } finally {
      if (owner === generation.current && requestId === historySelection.current) {
        setHistoryLoadingId(null);
      }
    }
  }

  async function submitEnhancement() {
    const owner = generation.current;
    if (!estimate || !confirming) return;
    const confirmation = confirmationFromEstimate(estimate);
    const matching = estimate.matching_enhancement;
    if (!confirmation || (!matching && confirming === "retry")) return;
    setSubmitting(true);
    setError(null);
    try {
      const updated = confirming === "retry" && matching
        ? await retryBillEnhancement(billId, matching.id, confirmation)
        : await createBillEnhancement(billId, confirmation);
      if (owner !== generation.current) return;
      setEnhancement(updated);
      clearSelectedHistory();
      setLiveFailure(["failed", "refused", "outcome_unknown"].includes(updated.status));
      setHistoryPage(1);
      setHistory((current) => current ? {
        ...current,
        count: current.results.some((item) => item.id === updated.id)
          ? current.count
          : current.count + 1,
        results: [updated, ...current.results.filter((item) => item.id !== updated.id)].slice(0, 20),
      } : current);
      setConfirming(null);
    } catch (reason) {
      if (owner !== generation.current) return;
      const refreshableConflict = reason instanceof ApiError && reason.status === 409;
      if (refreshableConflict) {
        setConfirming(null);
        try {
          const [nextEstimate, latest] = await Promise.all([
            getBillEnhancementEstimate(billId),
            getLatestBillEnhancement(billId),
          ]);
          if (owner !== generation.current) return;
          setEstimate(nextEstimate);
          setEnhancement(latest);
          setError("The bill or credential changed. Review the refreshed estimate and confirm again.");
        } catch (refreshReason) {
          if (owner !== generation.current) return;
          if (refreshReason instanceof ApiError && refreshReason.status === 401) setSignedIn(false);
          else setError("Could not refresh AI enhancement.");
        }
      } else {
        setError("Could not start AI enhancement.");
      }
    } finally {
      if (owner === generation.current) setSubmitting(false);
    }
  }

  if (signedIn === null || featureAvailable === null || !featureAvailable) return null;
  if (!isFederal) {
    return (
      <section className="mb-6 border-l-4 border-amber-500 bg-white/70 p-4 dark:border-amber-400 dark:bg-green-950/20">
        <h2 className="text-lg font-semibold text-slate-950 dark:text-green-300">AI enhancement</h2>
        <EnhancementUnavailable reason="unsupported_jurisdiction" />
      </section>
    );
  }
  if (!signedIn) {
    return (
      <ControlsSlot targetId={controlsTargetId}>
        {enhancement?.result ? <ReaderModeSwitch /> : !loading && <Link href="/login" className="inline-block rounded-md bg-slate-900 px-4 py-2 text-sm font-semibold text-white dark:bg-green-500 dark:text-black">
          Enhance
        </Link>}
      </ControlsSlot>
    );
  }
  if (loading) {
    return <ControlsSlot targetId={controlsTargetId}><button type="button" disabled aria-busy="true" aria-label="Loading AI status…" className="rounded-md border px-4 py-2 text-sm opacity-50">Enhance</button></ControlsSlot>;
  }
  if (estimate && !estimate.feature_available) return null;

  const retryable = Boolean(enhancement?.latest_attempt?.retry_allowed);
  const isActive = enhancement && ["pending", "running"].includes(enhancement.status);
  const canStartNewIdentity = Boolean(enhancement?.stale || (enhancement?.shared && ["failed", "refused", "outcome_unknown"].includes(enhancement.status)));
  const blockedByReconciliation = !canStartNewIdentity && enhancement?.status === "outcome_unknown" && enhancement.latest_attempt?.retry_allowed === false;
  const canPrepareEstimate = !enhancement || retryable || canStartNewIdentity || blockedByReconciliation;
  const hasSavedReader = Boolean(activeReader?.result);
  const unfinishedCount = enhancement?.unfinished_part_count ?? 0;
  const partialRetry = hasSavedReader && activeReader?.id === enhancement?.id && activeReader?.result_completeness === "partial" && enhancement?.result_completeness === "partial" && unfinishedCount > 0 && retryable && !canStartNewIdentity && !isActive;
  const canRerun = hasSavedReader && enhancement?.status === "succeeded" && !partialRetry && !canStartNewIdentity;
  const failed = Boolean(enhancement && ["failed", "refused", "outcome_unknown"].includes(enhancement.status));
  const action = <button type="button"
            aria-live="polite" aria-busy={preparing || Boolean(isActive)} disabled={preparing || Boolean(isActive) || !(canPrepareEstimate || canRerun)}
            onClick={() => void prepareEnhancement(canRerun, partialRetry)}
            className="rounded-md bg-slate-900 px-4 py-2 text-sm font-semibold text-white enabled:hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-offset-2 disabled:opacity-50 dark:bg-green-500 dark:enabled:hover:bg-green-400 dark:text-black">
            {isActive && <span aria-hidden="true" className="mr-2 inline-block size-3 rounded-full border-2 border-current border-r-transparent align-middle motion-safe:animate-spin" />}
            {preparing ? "Preparing AI estimate…" : partialRetry ? "Retry unfinished parts" : canRerun ? "Re-run enhancement" : blockedByReconciliation ? "Check current model estimate" : enhancement?.status === "pending" ? "Queued…" : isActive ? "Enhancing…" : enhancement?.status === "paused" && !canStartNewIdentity ? "Continue" : retryable && !canStartNewIdentity ? "Retry AI enhancement" : hasSavedReader && canStartNewIdentity ? "Enhance current version" : "Enhance"}
          </button>;
  return (
    <>
      <ControlsSlot targetId={controlsTargetId}>
        <div className="flex flex-wrap items-center gap-3">
          <ReaderModeSwitch />
          {(!hasSavedReader || isActive || canPrepareEstimate || canRerun) &&
            (partialRetry ? <CardTooltip text={unfinishedPartsLabel(unfinishedCount)}>{action}</CardTooltip> : action)}
          {partialRetry && <button type="button" disabled={preparing || submitting || Boolean(confirming)}
            className="rounded-md border px-4 py-2 text-sm enabled:hover:bg-wash" onClick={() => void prepareEnhancement(true)}>Re-run enhancement</button>}
          {selectedHistory && (
            <span role="status" className="inline-flex items-center gap-2 rounded-md border border-amber-400 bg-amber-50 px-3 py-1.5 text-xs text-amber-950 dark:border-amber-600 dark:bg-amber-950/30 dark:text-amber-200">
              Viewing #{selectedHistory.id} ({historyDate(selectedHistory.created_at)})
              <button type="button" className="font-semibold underline" onClick={clearSelectedHistory}>
                Return to latest
              </button>
            </span>
          )}
        </div>
        {!blockedByReconciliation && failed && liveFailure && !error && <p role="alert" className="mt-1 text-sm text-red-700">{enhancement?.status === "outcome_unknown" ? "Enhancement status unknown." : "Enhancement failed."}</p>}
        {blockedByReconciliation && (
          <p role="status" className="mt-1 text-sm"><EnhancementUnavailable reason="reconciliation_required" /></p>
        )}
        {estimate && !estimate.can_enhance && (!blockedByReconciliation || estimate.unavailable_reason !== "reconciliation_required") && (
          <EnhancementUnavailable reason={estimate.unavailable_reason} />
        )}
        {error && <p role="alert" className="mt-2 text-sm text-red-700 dark:text-red-400">{error}</p>}
      </ControlsSlot>
      {confirming && estimate && <EnhancementEstimateDialog estimate={estimate} title={title}
        unknownOutcome={confirming === "retry" && estimate.matching_enhancement?.status === "outcome_unknown"}
        submitting={submitting} submitEnhancement={submitEnhancement} onCancel={() => setConfirming(null)} />}
    {isSuperuser && <details key={billId} className="mt-8 mb-6 border-l-4 border-amber-500 bg-white/80 px-4 py-2 shadow-sm dark:border-amber-400 dark:bg-green-950/20 dark:shadow-none sm:px-5">
      <summary className="cursor-pointer py-1 text-sm font-semibold">Enhancement history</summary>

      {isActive && <p role="status" className="mt-4 text-sm text-slate-700 dark:text-green-500">The confirmed request is {enhancement.status}. This panel will update automatically.</p>}
      {enhancement?.result && (
        <>
          {enhancement.stale && <p className="mt-4 border border-amber-400 bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950/20 dark:text-amber-300">This result is for an older bill source or execution version.</p>}
          {enhancement.result.schema_version === "1.4"
            ? <p className="mt-3 text-sm">Matching explanations appear directly in the bill page.</p>
            : <details className="mt-3 text-sm">
              <summary className="cursor-pointer underline">View saved analysis</summary>
              <p className="mt-2">Archived report. Use the reading-version buttons above to switch the bill page.</p>
              <EnhancementResult enhancement={enhancement} />
            </details>}
          <p className="mt-5 text-xs leading-5 text-slate-600 dark:text-green-600">{enhancement.disclaimer}</p>
          <details className="mt-3 text-xs text-slate-600 dark:text-green-500">
            <summary className="cursor-pointer">Generation details</summary>
            <p className="mt-2">Requested {enhancement.requested_model}; resolved {enhancement.latest_attempt?.resolved_model ?? "unknown"}; provider-reported usage {enhancement.usage.total_tokens ?? "unknown"} total tokens.</p>
          </details>
        </>
      )}


      {enhancement?.attempts && enhancement.attempts.length > 0 && (
        <details className="mt-5 border-t border-slate-300 pt-4 text-xs dark:border-green-900/70">
          <summary className="font-semibold">Attempt history</summary>
          <ol className="mt-3 space-y-2">
            {enhancement.attempts.map((attempt) => (
              <li key={attempt.id}>
                Attempt {attempt.sequence}: {attempt.status} · {attempt.usage.total_tokens ?? "unknown"} total tokens
                {attempt.resolved_model ? ` · ${attempt.resolved_model}` : ""}
                {attempt.failure_category ? ` · ${attempt.failure_category.replaceAll("_", " ")}` : ""}
                {attempt.failure_detail && <p className="mt-1 break-all">{attempt.failure_detail.code} · {attempt.failure_detail.path}</p>}
              </li>
            ))}
          </ol>
        </details>
      )}
      {(historyLoading || history) && (
        <div className="mt-5 border-t border-slate-300 pt-4 text-sm dark:border-green-900/70">
          <LoadingSpinner active={historyLoading && !history} label="Loading enhancement history…" />
          {history && history.results.length === 0 && <p className="mt-2 text-slate-600 dark:text-green-600">No prior enhancements.</p>}
          {history && history.results.length > 0 && (
            <ol className="mt-3 space-y-2">
              {history.results.map((item) => {
                const isViewing = displayedReader?.id === item.id;
                const isLoadingRow = historyLoadingId === item.id;
                const rowNotice = historyNotice?.id === item.id ? historyNotice : null;
                const completenessLabel =
                  item.result_completeness && item.result_completeness !== "none"
                    ? ` (${item.result_completeness})`
                    : "";
                return (
                <li key={item.id} className={`border p-3 ${isViewing ? "border-slate-900 bg-slate-50/70 dark:border-green-500 dark:bg-green-950/30" : "border-slate-300 dark:border-green-900/70"}`}>
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <span>
                      #{item.id} · {historyDate(item.created_at)} · {item.status.replaceAll("_", " ")}{completenessLabel} · {item.requested_model}
                    </span>
                    <div className="flex items-center gap-2">
                      {selectedHistoryId === item.id && (
                        <button
                          type="button"
                          onClick={clearSelectedHistory}
                          className="text-xs underline"
                        >
                          Return to latest
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={isViewing || isLoadingRow}
                        aria-pressed={isViewing}
                        onClick={() => void selectHistoryItem(item)}
                        aria-label={`View enhancement from ${historyDate(item.created_at)}`}
                        className="border border-slate-600 px-3 py-1 font-semibold hover:bg-slate-100 disabled:cursor-default disabled:opacity-60 dark:border-green-700 dark:hover:bg-green-950/40"
                      >
                        {isLoadingRow ? "Loading…" : isViewing ? "Viewing" : "View result"}
                      </button>
                    </div>
                  </div>
                  {rowNotice && (
                    <div role="status" className="mt-2 border-t border-slate-200 pt-2 text-xs text-slate-700 dark:border-green-900/50 dark:text-green-400">
                      <p>{rowNotice.message}</p>
                      {rowNotice.attempts && rowNotice.attempts.some((a) => a.failure_detail || a.failure_category) && (
                        <ul className="mt-1 space-y-0.5">
                          {rowNotice.attempts.map((attempt) => (
                            <li key={attempt.id}>
                              Attempt {attempt.sequence}: {attempt.status}
                              {attempt.failure_category ? ` · ${attempt.failure_category.replaceAll("_", " ")}` : ""}
                              {attempt.failure_detail?.message ? ` — ${attempt.failure_detail.message}` : ""}
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}
                </li>
                );
              })}
            </ol>
          )}
          {history && (history.previous || history.next) && (
            <nav aria-label="Enhancement history pagination" className="mt-3 flex items-center justify-between gap-3">
              <ActionButton type="button" disabled={!history.previous || historyLoading} onClick={() => setHistoryPage((page) => Math.max(1, page - 1))} className="border border-slate-600 px-3 py-1 font-semibold disabled:opacity-50">Previous</ActionButton>
              <span>Page {historyPage}</span>
              <ActionButton type="button" disabled={!history.next || historyLoading} onClick={() => setHistoryPage((page) => page + 1)} className="border border-slate-600 px-3 py-1 font-semibold disabled:opacity-50">Next</ActionButton>
            </nav>
          )}
        </div>
      )}
    </details>}
    </>
  );
}
