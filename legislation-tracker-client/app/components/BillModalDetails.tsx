"use client";
import { ModalButton } from "./ModalControls";
import LoadingSpinner from "@/app/components/LoadingSpinner";
import React from "react";
import Link from "next/link";
import { getReaderItems, getVotes, type BillEnhancement, type BillDetail, type VoteListItem, type VotesPage } from "@/lib/api";
import { dateLabel } from "@/lib/bill-format";
import { compatibleReader } from "@/lib/reader-enhancements";
import type { LegalNlpReaderItemsPage } from "@/lib/contracts";
import styles from "./bill-deck.module.css";

const RECENT_VOTE_LIMIT = 3;
const UNVERIFIED_REFERENCE_PLACEHOLDER =
  "This rule refers to another provision. Its full meaning has not been verified yet.";

type ReaderStatsSummary = {
  line_item_count?: number;
  financial_item_count?: number;
  definition_item_count?: number;
};

function formatChamber(chamber: string): string {
  const normalized = chamber.trim().toLowerCase();
  if (normalized === "house") return "House";
  if (normalized === "senate") return "Senate";
  return normalized ? normalized[0].toUpperCase() + normalized.slice(1) : "Chamber";
}

function outcomeKind(result: string): "passed" | "failed" | undefined {
  if (/\b(pass|passed|agreed|adopted|confirmed)\b/i.test(result)) return "passed";
  if (/\b(fail|failed|rejected|defeated)\b/i.test(result)) return "failed";
  return undefined;
}

function ModalVoteRow({ billId, vote }: { billId: number; vote: VoteListItem }) {
  const total = Math.max(0, vote.yeas) + Math.max(0, vote.nays);
  const yeaPct = total > 0 ? Math.round((vote.yeas / total) * 100) : 0;
  const kind = outcomeKind(vote.result);
  return (
    <li className={styles.voteRow}>
      <div className={styles.voteTop}>
        <div className={styles.voteHeadline}>
          <span className={styles.votePill}>{formatChamber(vote.chamber)}</span>
          <span className={styles.votePill} data-outcome={kind}>{vote.result}</span>
          {vote.question && <span className={styles.voteQuestion}>{vote.question}</span>}
        </div>
        <span className={styles.voteMeta}>{dateLabel(vote.vote_date)} · Roll call {vote.roll_number}</span>
      </div>
      {total > 0 && (
        <div className={styles.voteBarRow}>
          <div className={styles.voteBarTrack} role="img" aria-label={`${vote.yeas} Yea, ${vote.nays} Nay`}>
            <span className={styles.voteBarYea} style={{ width: `${yeaPct}%` }} />
            <span className={styles.voteBarNay} style={{ width: `${100 - yeaPct}%` }} />
          </div>
          <span className={styles.voteTally}>
            <strong className={styles.voteTallyYea}>{vote.yeas} Yea</strong>
            {" · "}
            <strong className={styles.voteTallyNay}>{vote.nays} Nay</strong>
          </span>
        </div>
      )}
      <div className={styles.voteLinks}>
        {vote.source_url && (
          <a href={vote.source_url} target="_blank" rel="noopener noreferrer" className={styles.voteSourceLink}>
            Official source <span aria-hidden="true">↗</span>
          </a>
        )}
        <Link href={`/bills/${billId}?tab=votes`} className={styles.voteMemberLink}>
          See member votes <span aria-hidden="true">↗</span>
        </Link>
      </div>
    </li>
  );
}

export default function BillModalDetails({
  billId,
  contractId,
  contractHash,
  readerStats = null,
  enhancement = null,
  document,
}: {
  billId: number;
  contractId?: number;
  contractHash?: string;
  readerStats?: ReaderStatsSummary | null;
  enhancement?: BillEnhancement | null;
  document?: BillDetail["documents"][number];
}) {
  const [readerLoading, setReaderLoading] = React.useState(false);
  const [reader, setReader] = React.useState<LegalNlpReaderItemsPage | null>(null);
  const [readerError, setReaderError] = React.useState(false);
  const [readerRetry, setReaderRetry] = React.useState(0);
  const [votes, setVotes] = React.useState<VotesPage | null>(null);
  const [voteError, setVoteError] = React.useState("");
  const [voteRetry, setVoteRetry] = React.useState(0);

  const identity = document ? { contractId: contractId ?? null, contractHash: contractHash ?? null, documentId: document.id } : null;
  const enhanced = compatibleReader(enhancement, identity);
  const verifiedPolicy = (enhanced?.source_review?.policy_changes ?? []).filter(
    item => item.text !== UNVERIFIED_REFERENCE_PLACEHOLDER,
  );
  const hasPolicy = verifiedPolicy.length > 0;
  const knownLineCount = readerStats?.line_item_count ?? null;
  const needsCountFetch = Boolean(contractId) && !hasPolicy && knownLineCount === null;

  React.useEffect(() => {
    if (!needsCountFetch || !contractId) {
      setReaderLoading(false);
      return;
    }
    const controller = new AbortController();
    setReaderLoading(true);
    setReaderError(false);
    void getReaderItems(contractId, {
      page: 1,
      pageSize: 1,
      grouped: true,
      signal: controller.signal,
    })
      .then(value => { if (!controller.signal.aborted) setReader(value); })
      .catch(() => { if (!controller.signal.aborted) setReaderError(true); })
      .finally(() => { if (!controller.signal.aborted) setReaderLoading(false); });
    return () => controller.abort();
  }, [contractId, needsCountFetch, readerRetry]);

  React.useEffect(() => {
    let live = true;
    setVoteError("");
    void getVotes(billId, { page: 1 })
      .then(value => { if (live) setVotes(value); })
      .catch(() => { if (live) setVoteError("Voting history could not be loaded."); });
    return () => { live = false; };
  }, [billId, voteRetry]);

  const totalChanges = hasPolicy
    ? verifiedPolicy.length
    : (knownLineCount ?? reader?.count ?? reader?.results.length ?? 0);
  const financialCount = enhanced?.source_review
    ? enhanced.source_review.financial_items.length
    : (readerStats?.financial_item_count ?? 0);
  const definitionCount = readerStats?.definition_item_count ?? 0;

  const hasBreakdown = hasPolicy || (Boolean(contractId) && (knownLineCount !== null || Boolean(reader)));
  const contentCards = hasBreakdown
    ? [
        {
          count: totalChanges,
          label: hasPolicy ? "Policy changes" : "Bill provisions",
          subtitle: hasPolicy ? "Cited section breakdown" : "Extracted bill provisions",
          href: `/bills/${billId}?tab=changes`,
        },
        {
          count: financialCount,
          label: "Money & funding",
          subtitle: financialCount > 0 ? "Credits, grants & spending" : "No funding items listed",
          href: `/bills/${billId}?tab=money`,
        },
        {
          count: definitionCount,
          label: "Key terms",
          subtitle: definitionCount > 0 ? "Statutory definitions" : "No defined terms listed",
          href: `/bills/${billId}?tab=terms`,
        },
      ]
    : [];

  const recentVotes = votes?.results?.slice(0, RECENT_VOTE_LIMIT) ?? [];
  const totalVotes = votes?.count ?? recentVotes.length;
  const hasMoreVotes = totalVotes > RECENT_VOTE_LIMIT || Boolean(votes?.next);

  return <>
    <section className={styles.modalChanges}>
      <div className={styles.modalSectionHead}>
        <h3><Link href={`/bills/${billId}?tab=changes`}>What this bill does <span aria-hidden="true">↗</span></Link></h3>
        {hasBreakdown && <span className={styles.modalSectionNote}>Full breakdown on bill page</span>}
      </div>

      {!contractId && !hasPolicy ? (
        <p>A detailed breakdown is not available yet.</p>
      ) : readerError && !hasBreakdown ? (
        <p role="alert">
          Could not load the breakdown.{" "}
          <ModalButton disabled={readerLoading} onClick={() => setReaderRetry(n => n + 1)}>
            Retry breakdown
          </ModalButton>
        </p>
      ) : needsCountFetch && readerLoading && !hasBreakdown ? (
        <LoadingSpinner active label="Loading breakdown…" />
      ) : (
        <ul className={styles.modalContents}>
          {contentCards.map(card => (
            <li key={card.href}>
              <Link href={card.href} className={styles.modalContentsRow}>
                <span className={styles.modalContentsTop}>
                  <span className={styles.modalContentsCount}>{card.count}</span>
                  <span className={styles.modalContentsArrow} aria-hidden="true">↗</span>
                </span>
                <span className={styles.modalContentsLabel}>
                  <strong>{card.label}</strong>
                  <span>{card.subtitle}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>

    {recentVotes.length > 0 ? (
      <section className={styles.modalVotes}>
        <div className={styles.modalSectionHead}>
          <h3><Link href={`/bills/${billId}?tab=votes`}>Voting record <span aria-hidden="true">↗</span></Link></h3>
          <Link href={`/bills/${billId}?tab=votes`} className={styles.modalSectionNote}>
            Full roll call <span aria-hidden="true">↗</span>
          </Link>
        </div>
        <ul className={styles.voteList}>
          {recentVotes.map(vote => <ModalVoteRow key={vote.id} billId={billId} vote={vote} />)}
        </ul>
        {hasMoreVotes && (
          <p className={styles.voteMore}>
            <Link href={`/bills/${billId}?tab=votes`}>
              See all {totalVotes} roll-call votes <span aria-hidden="true">↗</span>
            </Link>
          </p>
        )}
      </section>
    ) : voteError ? (
      <p role="alert">{voteError} <ModalButton onClick={() => setVoteRetry(n => n + 1)}>Retry votes</ModalButton></p>
    ) : null}
  </>;
}
