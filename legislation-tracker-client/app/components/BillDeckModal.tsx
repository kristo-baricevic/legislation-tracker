"use client";
import LoadingSpinner from "@/app/components/LoadingSpinner";
import Link from "next/link";
import React from "react";
import { getBill, getPublicBillReader, type BillEnhancement, type BillListItem, type BillDetailSummary } from "@/lib/api";
import { isLegalNlpV21ContractSummary } from "@/lib/contracts";
import { dateLabel, ordinal, readable, topicColor } from "@/lib/bill-format";
import { enhancementSummary } from "@/lib/reader-enhancements";
import { stageFor } from "@/lib/bill-stage";
import styles from "./bill-deck.module.css";
import { ModalHeader, ModalTitle, ModalCloseButton } from "./ModalControls";
import StackDialog from "./ModalStack";
import CardTooltip from "./CardTooltip";
import RepresentativeAvatarBadge from "./RepresentativeAvatarBadge";
import StageTrack from "./StageTrack";
import DashboardBillReader from "./DashboardBillReader";
import BillModalDetails from "./BillModalDetails";

type BillModalProps = { bill: BillListItem; onClose: () => void; fallbackFocus?: () => void };

function formatSponsorLabel(name: string | null | undefined): string {
  if (!name) return "";
  const cleaned = name
    .replace(/^(Rep\.|Sen\.)\s*/i, "")
    .replace(/\s*(?:\[[^\]]*\]|\([^)]*\))\s*$/, "")
    .trim();
  const suffixMatch = cleaned.match(/,\s*(Jr\.?|Sr\.?|II|III|IV|V)$/i);
  const suffix = suffixMatch ? `, ${suffixMatch[1]}` : "";
  const withoutSuffix = suffixMatch ? cleaned.slice(0, suffixMatch.index).trim() : cleaned;
  const formatted = withoutSuffix.replace(/^([^,]+),\s*(.+)$/, "$2 $1").trim();
  return `${formatted}${suffix}`;
}

export default function BillDeckModal(props: BillModalProps) {
  return <DashboardBillReader key={props.bill.id} bill={props.bill} inModal>
    {(_, enhance, feedback, bill) => <BillModal {...props} bill={bill} enhance={enhance} feedback={feedback} />}
  </DashboardBillReader>;
}
function BillModal({ bill, onClose, fallbackFocus, enhance, feedback }: BillModalProps & { enhance: React.ReactNode; feedback: React.ReactNode }) {
  const titleId = React.useId();
  const [detail, setDetail] = React.useState<BillDetailSummary | null>(null);
  const [enhancement, setEnhancement] = React.useState<BillEnhancement | null>(null);
  const expectsEnhancement = Boolean(bill.enhancement_id && bill.enhancement_status === "succeeded");
  const [enhancementLoading, setEnhancementLoading] = React.useState(expectsEnhancement);
  const [enhancementError, setEnhancementError] = React.useState(false);
  const [enhancementRetry, setEnhancementRetry] = React.useState(0);
  const [error, setError] = React.useState("");
  const [attempt, setAttempt] = React.useState(0);
  React.useEffect(() => {
    const controller = new AbortController();
    void getBill(bill.id, { contractView: "summary", signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) { setDetail(value); setError(""); }
    }).catch(() => { if (!controller.signal.aborted) setError("Bill details could not be loaded. Please retry."); });
    return () => controller.abort();
  }, [bill.id, attempt]);
  React.useEffect(() => {
    if (!bill.enhancement_id || bill.enhancement_status !== "succeeded") return;
    let live = true;
    setEnhancementLoading(true); setEnhancementError(false);
    void getPublicBillReader(bill.id).then(value => {
      if (live) setEnhancement(value);
    }).catch(() => { if (live) setEnhancementError(true); }).finally(() => { if (live) setEnhancementLoading(false); });
    return () => { live = false; };
  }, [bill.id, bill.enhancement_id, bill.enhancement_status, enhancementRetry]);
  const contract = detail?.latest_contract;
  const contractDocument = detail?.documents.find(document => document.id === contract?.document);
  const source = detail?.documents.find(document => document.is_active_version) ?? contractDocument;
  const sameDocument = contractDocument?.id === source?.id;
  const isV21Contract = Boolean(contract && isLegalNlpV21ContractSummary(contract));
  const synopsis = (sameDocument ? contract?.orientation?.purpose_clause?.trim() : "") || source?.reader_summary || (sameDocument ? contract?.plain_summary?.trim() : "") || "";
  const summary = detail?.summary_preview?.replace(/<[^>]*>/g, " ").trim() ?? "";
  const readerSummary = expectsEnhancement ? enhancementSummary(enhancement) : bill.card_summary;
  const waitingForSummary = expectsEnhancement && enhancementLoading;
  const status = detail?.status ?? bill.status;
  const stage = stageFor(status);
  return <StackDialog identity={`bill:${bill.id}`} titleId={titleId} className={`${styles.deck} ${styles.dialog}`} onClose={onClose} fallbackFocus={fallbackFocus}>
    <ModalHeader actions={<>{enhance}<ModalCloseButton label="Close bill details" onClose={onClose} /></>}><p>{bill.bill_number}, {ordinal(bill.session)} Congress</p></ModalHeader>
    <div className={styles.modalBody}>
    {feedback}
    <ModalTitle id={titleId}><CardTooltip text="Click the title to open the full bill page."><Link href={`/bills/${bill.id}`}>{bill.title || "Untitled bill"} <span aria-hidden="true">↗</span></Link></CardTooltip></ModalTitle>
    {stage && <StageTrack stage={stage} color={topicColor(bill.topics[0]?.topic_id ?? 0)} />}
    <LoadingSpinner active={!error && !detail} label="Loading bill details…" />
    {error ? <p role="alert">{error} <button onClick={() => setAttempt(value => value + 1)}>Retry</button></p> : !detail ? null : <>
      <dl className={styles.metadata}>
        <div><dt>Sponsor</dt><dd>{detail.sponsor ? <span className={styles.sponsorMeta}><RepresentativeAvatarBadge id={detail.sponsor} name={detail.sponsor_name || "Sponsor"} congress={detail.session} representative={detail.sponsor_bioguide_id ? { bioguide_id: detail.sponsor_bioguide_id } : undefined} notes={["Introduced this bill"]} />{detail.sponsor_name && <span>{formatSponsorLabel(detail.sponsor_name)}</span>}</span> : "Not recorded"}</dd></div>
        <div><dt>Introduced</dt><dd>{dateLabel(detail.introduced_at)}</dd></div>
        <div className={styles.modalAction}><dt>Latest action</dt><dd><CardTooltip text={readable(status) || "Not recorded"}><button type="button" className={styles.actionInfo} aria-label="Latest action details">{dateLabel(detail.last_action_at)} <span aria-hidden="true">ⓘ</span></button></CardTooltip></dd></div>
      </dl>
      <section className={styles.summary}><h3>Summary</h3>{!waitingForSummary && <p>{readerSummary || summary || synopsis || "No bill summary is available yet."}</p>}
        {!waitingForSummary && !readerSummary && (summary ? <p className={styles.note}>Source: {detail.summary_source || "Stored bill summary"}.{detail.summary_version_code ? ` Summary version: ${detail.summary_version_code}.` : ""}</p> : synopsis && source && <p className={styles.note}>Source: <Link href={`/documents/${source.id}`}>{source.version_label || "Bill text"}</Link>.</p>)}
      </section>
      <LoadingSpinner active={enhancementLoading} label="Loading explanations…" />
      {enhancementLoading ? null : enhancementError ? <p role="alert" className="text-sm text-red-700">Couldn’t load explanations. <button onClick={() => setEnhancementRetry(value => value + 1)}>Retry explanations</button></p> : <BillModalDetails key={`${bill.id}:${contract?.id}`} billId={bill.id} contractId={sameDocument && isV21Contract ? contract?.id : undefined} contractHash={contract?.contract_hash} readerStats={sameDocument && isV21Contract ? contract?.reader_stats : null} enhancement={enhancement} document={source} />}
    </>}
    </div>
    <footer className={styles.modalFooter}>
      <Link href={`/bills/${bill.id}`} className={styles.modalFooterPrimary}>Open full bill page <span aria-hidden="true">↗</span></Link>
    </footer>
  </StackDialog>;
}
