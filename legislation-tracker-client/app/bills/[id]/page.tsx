"use client";
import LoadingSpinner from "@/app/components/LoadingSpinner";

import { Suspense, useEffect, useRef, useState } from "react";
import { FollowedTopicsProvider } from "../../components/FollowedTopics";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import {
  getBill,
  getApiBase,
  getContracts,
  getMyTracking,
  getSession,
  getVote,
  getVotes,
  trackBill,
  type BillDetailSummary,
  type TrackingSummary,
  type VoteDetailItem,
  type VoteListItem,
  untrackBill,
} from "@/lib/api";
import { ReaderIdentityProvider, ReaderSummary } from "./reader-explanation";
import type { BillContractSummary } from "@/lib/contracts";
import { dashboardSession, peekDashboardValue } from "@/lib/dashboard-cache";
import { isUnhelpfulOfficialTitle } from "@/lib/reader-guide";
import { ContractSection } from "./contract-section";
import { DocumentReader } from "./document-reader";
import BillEnhancementPanel from "./bill-enhancement-panel";
import { latestActionLabel } from "@/lib/bill-format";
import { stageFor } from "@/lib/bill-stage";
import { AiGlossaryProvider, BillAnalysisBoundary } from "./ai-glossary-context";
import BillChangeExperience, { BillHistory } from "./bill-change-experience";
import SimilarBills from "./similar-bills";
import { VotingRecord } from "./voting-record";
import RepresentativeAvatarBadge from "../../components/RepresentativeAvatarBadge";
import { ReaderTabsProvider, ReaderTabBar, ReaderTabPanel } from "./reader-tabs";
import { isLegalNlpV21ContractSummary } from "@/lib/contracts";

function BillDetailInner({ routeId }: { routeId: string }) {
  const listQuery = useSearchParams().get("list");
  const backToBills = listQuery ? `/bills?${new URLSearchParams(listQuery)}` : "/bills";
  const id = parseInt(routeId, 10);
  const [bill, setBill] = useState<BillDetailSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [hasAccount, setHasAccount] = useState(false);
  const [followedTopicIds, setFollowedTopicIds] = useState<number[]>([]);
  const [trackedBillIds, setTrackedBillIds] = useState<number[]>([]);
  const [pendingSimilarBills, setPendingSimilarBills] = useState<Set<number>>(new Set());
  const [isTracked, setIsTracked] = useState(false);
  const [trackingLoading, setTrackingLoading] = useState(false);
  const [trackingReady, setTrackingReady] = useState(false);
  const [trackingRetry, setTrackingRetry] = useState(0);
  const [trackingError, setTrackingError] = useState<string | null>(null);
  const [comparisonContracts, setComparisonContracts] = useState<BillContractSummary[] | null>(null);
  const [votes, setVotes] = useState<VoteListItem[] | null>(null);
  const [votePage, setVotePage] = useState(1);
  const [voteLoadedPage, setVoteLoadedPage] = useState(1);
  const [voteHasNext, setVoteHasNext] = useState(false);
  const [voteHistoryLoading, setVoteHistoryLoading] = useState(true);
  const [voteHistoryError, setVoteHistoryError] = useState<string | null>(null);
  const [voteHistoryRetry, setVoteHistoryRetry] = useState(0);
  const [selectedVote, setSelectedVote] = useState<VoteDetailItem | null>(null);
  const [loadingVoteId, setLoadingVoteId] = useState<number | null>(null);
  const [voteError, setVoteError] = useState<string | null>(null);
  const voteRequestId = useRef(0);
  const processing = !bill?.latest_contract && (bill?.processing_status === "pending" || bill?.processing_status === "processing");
  const [refreshError, setRefreshError] = useState(false);

  useEffect(() => {
    if (Number.isNaN(id)) {
      setBill(null);
      setError("Invalid bill ID");
      setLoading(false);
      return;
    }
    let cancelled = false;
    setBill(null);
    setError(null);
    setLoading(true);
    setComparisonContracts(null);
    getBill(id, { contractView: "summary" })
      .then((data) => {
        if (!cancelled) setBill(data);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load bill");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [id]);

  useEffect(() => {
    if (!processing) return;
    let cancelled = false;
    let busy = false;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      if (cancelled || busy) return;
      clearTimeout(timer);
      busy = true;
      try {
        const updated = await getBill(id, { contractView: "summary" });
        if (!cancelled) { setBill(updated); setRefreshError(false); }
      } catch {
        if (!cancelled) setRefreshError(true);
      } finally {
        busy = false;
        if (!cancelled) timer = setTimeout(refresh, 5000);
      }
    }
    timer = setTimeout(refresh, 5000);
    window.addEventListener("focus", refresh);
    return () => { cancelled = true; clearTimeout(timer); window.removeEventListener("focus", refresh); };
  }, [id, processing]);

  useEffect(() => {
    if (bill?.id !== id) return;
    let cancelled = false;
    getContracts(id, { page: 1, view: "summary" })
      .then((contracts) => {
        if (!cancelled) setComparisonContracts(contracts.results);
      })
      .catch(() => {
        if (!cancelled) setComparisonContracts([]);
      });
    return () => {
      cancelled = true;
    };
  }, [id, bill?.id, bill?.latest_contract?.id]);

  useEffect(() => {
    if (Number.isNaN(id)) return;
    let cancelled = false;
    setVoteHistoryLoading(true);
    setVoteHistoryError(null);
    getVotes(id, { page: votePage })
      .then((voteResult) => {
        if (!cancelled) {
          setVotes(voteResult.results);
          setVoteLoadedPage(votePage);
          setVoteHasNext(Boolean(voteResult.next));
        }
      })
      .catch(() => {
        if (!cancelled) {
          setVoteHistoryError("Could not load vote history. Try again.");
        }
      })
      .finally(() => {
        if (!cancelled) setVoteHistoryLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [id, voteHistoryRetry, votePage]);

  useEffect(() => {
    let cancelled = false;
    setTrackingError(null);
    setTrackingReady(false);
    // Check the server's tracking revision before trusting a warm dashboard
    // snapshot. Follows may have changed on another device.
    void (peekDashboardValue<TrackingSummary>("tracking") ? dashboardSession() : getSession())
      .then((session) => {
        if (cancelled) return;
        const signedIn = Boolean(session);
        setHasAccount(signedIn);
        if (!signedIn || Number.isNaN(id)) { setFollowedTopicIds([]); setTrackedBillIds([]); return; }
        const saved = peekDashboardValue<TrackingSummary>("tracking");
        void (saved ? Promise.resolve(saved) : getMyTracking({membershipOnly: true}))
          .then((summary) => {
            if (!cancelled) {
              const billIds = summary.bills.map((item) => item.bill.id);
              setTrackedBillIds(billIds);
              setIsTracked(billIds.includes(id));
              setTrackingReady(true);
              setFollowedTopicIds(summary.topics?.map(item => item.topic.id) ?? []);
            }
          })
          .catch((e) => {
            if (!cancelled) {
              setTrackingError(
                e instanceof Error ? e.message : "Failed to load tracking status",
              );
            }
          });
      })
      .catch(() => {
        if (!cancelled) setHasAccount(false);
      });
    return () => {
      cancelled = true;
    };
  }, [id, trackingRetry]);

  async function toggleBillTracking() {
    if (!bill || !trackingReady || trackingLoading) return;
    setTrackingLoading(true);
    setTrackingError(null);
    try {
      if (isTracked) {
        await untrackBill(bill.id);
        setIsTracked(false);
        setTrackedBillIds((ids) => ids.filter((item) => item !== bill.id));
      } else {
        await trackBill(bill.id);
        setIsTracked(true);
        setTrackedBillIds((ids) => (ids.includes(bill.id) ? ids : [...ids, bill.id]));
      }
    } catch (e) {
      setTrackingError(
        e instanceof Error ? e.message : "Failed to update tracking",
      );
    } finally {
      setTrackingLoading(false);
    }
  }

  async function toggleSimilarBillTracking(targetBillId: number) {
    if (!trackingReady || pendingSimilarBills.has(targetBillId)) return;
    const currentlyTracked = trackedBillIds.includes(targetBillId);
    setPendingSimilarBills((prev) => new Set(prev).add(targetBillId));
    setTrackingError(null);
    try {
      if (currentlyTracked) {
        await untrackBill(targetBillId);
        setTrackedBillIds((ids) => ids.filter((item) => item !== targetBillId));
        if (bill?.id === targetBillId) setIsTracked(false);
      } else {
        await trackBill(targetBillId);
        setTrackedBillIds((ids) => (ids.includes(targetBillId) ? ids : [...ids, targetBillId]));
        if (bill?.id === targetBillId) setIsTracked(true);
      }
    } catch (e) {
      setTrackingError(
        e instanceof Error ? e.message : "Failed to update tracking",
      );
    } finally {
      setPendingSimilarBills((prev) => {
        const next = new Set(prev);
        next.delete(targetBillId);
        return next;
      });
    }
  }

  async function viewVotePositions(voteId: number) {
    const requestId = ++voteRequestId.current;
    setLoadingVoteId(voteId);
    setVoteError(null);
    setSelectedVote(null);
    try {
      const vote = await getVote(voteId);
      if (requestId === voteRequestId.current) {
        setSelectedVote(vote);
      }
    } catch {
      if (requestId === voteRequestId.current) {
        setVoteError("Could not load member positions. Try again.");
      }
    } finally {
      if (requestId === voteRequestId.current) {
        setLoadingVoteId(null);
      }
    }
  }

  function changeVoteHistoryPage(update: (current: number) => number) {
    voteRequestId.current += 1;
    setSelectedVote(null);
    setLoadingVoteId(null);
    setVoteError(null);
    setVotePage(update(voteLoadedPage));
  }

  function renderContent() {
    if (loading) return null;

    if (error || !bill) {
      return (
        <div className="min-h-[calc(100vh-4rem)] w-full bg-background px-4 py-6 font-sans text-slate-900 dark:text-green-300 sm:px-6 lg:px-8">
          <div className="w-full">
            <p className="text-red-700 dark:text-red-400">{error ?? "Bill not found"}</p>
            <Link
              href={backToBills}
              className="mt-4 inline-block cursor-pointer text-blue-900 underline dark:text-green-400"
            >
              ← Back to bills
            </Link>
          </div>
        </div>
      );
    }

    const summaryDocument = bill.documents.find(document => document.is_active_version);
    const sourceDocument = bill.latest_contract?.document != null
      ? bill.documents.find(document => document.id === bill.latest_contract?.document)
      : summaryDocument ?? bill.documents[0];
    const sourceLinkClass = "inline-flex items-center rounded-full border border-slate-300 px-3 py-2 text-sm font-medium text-slate-800 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 dark:border-green-800 dark:text-green-300 dark:hover:bg-green-950/40";
    return (
      <div className="min-h-[calc(100vh-4rem)] w-full bg-background px-4 py-6 font-sans text-slate-900 dark:text-green-300 sm:px-6 lg:px-8">
        <div className="w-full">
          <Link
            href={backToBills}
            className="mb-6 inline-block cursor-pointer text-blue-900 underline hover:text-blue-950 dark:text-green-500 dark:hover:text-green-400"
          >
            ← Back to bills
          </Link>

          <header className="mb-6 flex flex-col gap-3 border-b border-slate-300 pb-4 dark:border-green-900/70 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <h1 className="mb-2 text-2xl font-semibold text-slate-900 dark:text-green-400">
                {bill.bill_number} · {bill.jurisdiction === "federal" ? "Congress" : "Session"} {bill.session}
              </h1>
              {!isUnhelpfulOfficialTitle(bill.title) && <p className="text-2xl font-semibold text-slate-800 dark:text-green-200">{bill.title}</p>}
              <p className="mt-2 text-sm text-slate-600 dark:text-green-500">{stageFor(bill.status)?.label ?? bill.status}</p>
            </div>
            <div className="flex shrink-0 flex-col items-start gap-3 sm:items-end">
              {(bill.congress_gov_url || sourceDocument?.text_url) && <nav aria-label="Bill source links" className="flex flex-wrap gap-2 sm:justify-end">
                {bill.congress_gov_url && <a href={bill.congress_gov_url} target="_blank" rel="noopener noreferrer" className={sourceLinkClass}>Congress.gov <span aria-hidden="true" className="ml-1">↗</span></a>}
                {sourceDocument?.text_url && <Link href={`/documents/${sourceDocument.id}`} className={sourceLinkClass}>Full bill text</Link>}
              </nav>}
              {hasAccount ? (
                <button
                  type="button"
                  onClick={() => trackingReady ? void toggleBillTracking() : setTrackingRetry(value => value + 1)}
                  aria-label={!trackingReady && !trackingError ? "Loading follow status" : undefined}
                  aria-busy={!trackingReady || trackingLoading}
                  disabled={!trackingReady && !trackingError} aria-disabled={(!trackingReady && !trackingError) || trackingLoading}
                  className="cursor-pointer border border-slate-800 px-3 py-2 text-sm font-semibold text-slate-950 hover:bg-slate-200 disabled:cursor-not-allowed disabled:opacity-50 dark:border-green-700 dark:text-green-300 dark:hover:bg-green-950/40"
                >
                  {!trackingReady ? trackingError ? "Retry follow status" : "Track bill" : isTracked ? "Tracked bill" : "Track bill"}
                </button>
              ) : (
                <Link
                  href="/login"
                  className="text-sm text-blue-900 underline hover:text-blue-950 dark:text-green-500 dark:hover:text-green-400"
                >
                  Log in to track this bill
                </Link>
              )}
              {trackingError && (
                <p className="mt-2 max-w-48 text-sm text-red-700 dark:text-red-300">
                  {trackingError}
                </p>
              )}
            </div>
          </header>



          <div id="bill-ai-controls" className="mb-5" />
          <DocumentReader documentId={summaryDocument?.id ?? null} enabled={!bill.latest_contract || !isLegalNlpV21ContractSummary(bill.latest_contract)}>
          {bill.latest_contract ? (
            isLegalNlpV21ContractSummary(bill.latest_contract)
              ? <ContractSection contract={bill.latest_contract} bill={bill} />
              : <BillAnalysisBoundary><ContractSection contract={bill.latest_contract} bill={bill} /></BillAnalysisBoundary>
          ) : (
            <BillAnalysisBoundary>
            <section className="mb-6 rounded-lg border border-dashed border-slate-400 p-4 text-sm text-slate-700 dark:border-green-900/60 dark:text-green-600">
              <h2 className="mb-2 text-base font-semibold text-slate-900 dark:text-green-500">
                Summary
              </h2>
              <ReaderIdentityProvider value={{documentId: sourceDocument?.id ?? null, contractId: null, contractHash: null}}>
              <ReaderSummary><p>
                {bill.summary_preview || summaryDocument?.reader_summary || (processing ? "The summary will appear here when processing finishes." : "We have not retrieved enough source text to summarize this bill yet.")}
              </p>
              {!bill.summary_preview && summaryDocument?.reader_summary && <Link href={`/documents/${summaryDocument.id}`} className="mt-2 inline-block underline">Read summary source text</Link>}</ReaderSummary></ReaderIdentityProvider>
            </section>
            </BillAnalysisBoundary>
          )}

          {(!bill.latest_contract || !isLegalNlpV21ContractSummary(bill.latest_contract)) && <><ReaderTabBar /><ReaderTabPanel tab="changes"><p className="mb-6">Detailed changes are not available for this analysis.</p></ReaderTabPanel><ReaderTabPanel tab="money"><p className="mb-6">A separate financial breakdown is not available for this version. Check the analysis and full bill text.</p></ReaderTabPanel><ReaderTabPanel tab="terms"><p className="mb-6">A separate glossary is not available for this version.</p></ReaderTabPanel></>}
          </DocumentReader>
          {processing && <p role="status" className="mb-4 text-sm text-slate-600 dark:text-green-500">Preparing this bill’s analysis. This page updates automatically.{refreshError ? " Could not check progress; retrying automatically." : ""}</p>}
          <ReaderTabPanel tab="votes">
          <dl className="mb-6 flex items-start justify-between gap-x-6 overflow-x-auto py-1 [&>div]:shrink-0 [&_dd]:mt-1">
            <div>
              <dt className="text-sm text-slate-600 dark:text-green-500">Session</dt>
              <dd>{bill.session}</dd>
            </div>
            <div>
              <dt className="text-sm text-slate-600 dark:text-green-500">Status</dt>
              <dd className="max-w-48">{stageFor(bill.status)?.label ?? bill.status}</dd>
            </div>
            <div>
              <dt className="text-sm text-slate-600 dark:text-green-500">Sponsor</dt>
              <dd>{bill.sponsor ? (
                <RepresentativeAvatarBadge id={bill.sponsor} name={bill.sponsor_name || "Sponsor"} congress={bill.session}
                  representative={bill.sponsor_bioguide_id || bill.sponsor_image_url ? { bioguide_id: bill.sponsor_bioguide_id ?? "", image_url: bill.sponsor_image_url } : undefined}
                  notes={[]} linkToPage />
              ) : (bill.sponsor_name || "—")}</dd>
            </div>
            {bill.introduced_at && (
              <div>
                <dt className="text-sm text-slate-600 dark:text-green-500">Introduced</dt>
                <dd>{bill.introduced_at}</dd>
              </div>
            )}
            {stageFor(bill.status) && stageFor(bill.status)!.label.toLowerCase() !== bill.status.toLowerCase() && <div className="min-w-56 flex-1">
              <dt className="text-sm text-slate-600 dark:text-green-500">Latest action</dt>
              <dd>{latestActionLabel(bill.status)}</dd>
            </div>}
          </dl>
          <LoadingSpinner active={voteHistoryLoading && votes === null} label="Loading vote history…" />
          {voteHistoryError && (
            <div
              role="alert"
              className="mb-3 flex flex-wrap items-center gap-3 rounded border border-red-200 bg-red-50 p-3 text-sm text-red-800 dark:border-red-800 dark:bg-red-950/30 dark:text-red-300"
            >
              <span>{voteHistoryError}</span>
              <button
                type="button"
                onClick={() => setVoteHistoryRetry((attempt) => attempt + 1)}
                className="cursor-pointer border border-current px-2 py-1 font-semibold"
              >
                Retry vote history
              </button>
            </div>
          )}
          {((votes && votes.length > 0) || (bill.passage_actions?.length ?? 0) > 0) && (
            <VotingRecord
              passageActions={bill.passage_actions}
              loading={voteHistoryLoading}
              votes={votes ?? []}
              selectedVote={selectedVote}
              loadingVoteId={loadingVoteId}
              error={voteError}
              onSelect={viewVotePositions}
              page={voteLoadedPage}
              hasNext={voteHasNext}
              onPrevious={() => changeVoteHistoryPage((current) => Math.max(1, current - 1))}
              onNext={() => changeVoteHistoryPage((current) => current + 1)}
            />
          )}
          {votes && votes.length === 0 && !bill.passage_actions?.length && !voteHistoryLoading && !voteHistoryError && (
            <section className="mb-6 rounded-lg border border-dashed border-slate-400 p-4 text-sm text-slate-700 dark:border-green-900/60 dark:text-green-600">
              <h2 className="mb-2 text-lg font-semibold text-slate-900 dark:text-green-400">
                Voting record
              </h2>
              <p>No roll-call votes are available.</p>
            </section>
          )}

          </ReaderTabPanel>
          <ReaderTabPanel tab="versions">
          <BillChangeExperience
            billId={bill.id}
            contracts={comparisonContracts ?? []}
            documents={bill.documents}
          />
          <BillHistory key={bill.id} billId={bill.id} />
          {bill.documents && bill.documents.length > 0 && (
            <div className="mb-6">
              <h2 className="mb-2 text-lg font-semibold text-slate-900 dark:text-green-400">Bill versions</h2>
              <ul className="divide-y divide-slate-400 rounded-lg border border-slate-400 dark:divide-green-800 dark:border-green-800">
                {bill.documents.map((doc) => (
                  <li key={doc.id} className="flex items-center justify-between gap-4 p-3">
                    <span>
                      {doc.version_label}
                      {doc.is_active_version && (
                        <span className="ml-2 text-sm text-slate-600 dark:text-green-500">(active)</span>
                      )}
                    </span>
                    <span className="flex shrink-0 flex-wrap gap-3 text-sm">
                      {doc.download_url && (
                        <a
                          href={`${getApiBase()}${doc.download_url}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="cursor-pointer text-blue-900 underline hover:text-blue-950 dark:text-green-400 dark:hover:text-green-300"
                        >
                          Download
                        </a>
                      )}
                      {doc.text_url && (
                        <Link
                          href={`/documents/${doc.id}`}
                          className="cursor-pointer text-blue-900 underline hover:text-blue-950 dark:text-green-400 dark:hover:text-green-300"
                        >
                          Read text
                        </Link>
                      )}
                      {doc.source_url && (
                        <a
                          href={doc.source_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="cursor-pointer text-blue-900 underline hover:text-blue-950 dark:text-green-400 dark:hover:text-green-300"
                        >
                          Source →
                        </a>
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          </ReaderTabPanel>
          <ReaderTabPanel tab="similar">
            <SimilarBills
              key={`similar-${bill.id}`}
              billId={bill.id}
              hasAccount={hasAccount}
              trackingReady={trackingReady}
              trackingError={trackingError}
              trackedBillIds={trackedBillIds}
              pendingBillIds={pendingSimilarBills}
              onToggleFollow={(targetBillId) => void toggleSimilarBillTracking(targetBillId)}
              onRetryTracking={() => setTrackingRetry((value) => value + 1)}
            />
          </ReaderTabPanel>
          <BillEnhancementPanel billId={bill.id} title={bill.title} jurisdiction={bill.jurisdiction} controlsTargetId="bill-ai-controls" />
        </div>
      </div>
    );
  }
  return <FollowedTopicsProvider ids={followedTopicIds}><LoadingSpinner centered active={loading} label="Loading bill…" />{renderContent()}</FollowedTopicsProvider>;

}

export default function BillDetailPage() {
  const params = useParams();
  const routeId = params?.id as string;
  return <Suspense><AiGlossaryProvider key={routeId}><ReaderTabsProvider><BillDetailInner routeId={routeId} /></ReaderTabsProvider></AiGlossaryProvider></Suspense>;
}
