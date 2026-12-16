"use client";

import type { CSSProperties, ReactNode } from "react";
import BillTitle from "./BillTitle";
import type { BillListItem } from "@/lib/api";
import RepresentativeAvatarBadge from "./RepresentativeAvatarBadge";
import StageTrack from "./StageTrack";
import { dateLabel, ordinal, readable, topicColor } from "@/lib/bill-format";
import { stageFor } from "@/lib/bill-stage";
import styles from "./bill-deck.module.css";

export { dateLabel, readable, topicColor };

export default function BillCard({ bill, onOpen, onOpenLink, titleAction, context, footer, accentTopicId, sponsorState, summary, feedback, listQuery }: {
  listQuery?: string;
  summary?: ReactNode;
  feedback?: ReactNode;
  bill: BillListItem;
  onOpen?: () => void;
  onOpenLink?: () => boolean | void;
  titleAction?: ReactNode;
  context?: ReactNode;
  footer: ReactNode;
  accentTopicId?: number;
  sponsorState?: string;
}) {
  const primary = bill.topics.find(topic => topic.topic_id === accentTopicId) ?? bill.topics[0];
  const color = topicColor(primary?.topic_id ?? 0);
  const stage = stageFor(bill.status);
  const title = <BillTitle title={bill.title} clamp {...(onOpen ? { onOpen } : { billId: bill.id, onOpen: onOpenLink, listQuery })} />;
  return <article className={styles.card} data-enhanced={bill.enhancement_status === "succeeded"} style={{ "--topic": color } as CSSProperties}>
    <div className={styles.bar} aria-hidden="true" />
    <div className={styles.cardBody}>
      <div className={styles.cardMeta}>
        <span className={styles.topicName} title={bill.topics.map(topic => topic.name).join(", ") || undefined}>{primary?.name ?? "Topic not recorded"}{bill.topics.length > 1 && <span className={styles.moreTopics}> +{bill.topics.length - 1}</span>}</span>
        <span className={styles.number}>{bill.bill_number}<small>{bill.jurisdiction === "federal" ? `${ordinal(bill.session)} Congress` : `Session ${bill.session}`}</small></span>
      </div>
      {titleAction ? <div className={styles.titleRow}>{title}{titleAction}</div> : title}
      {summary}
      {bill.highlights?.[0] && <p className={styles.cardTopics}>{bill.highlights[0].segments.map((segment, index) => segment.matched ? <mark key={index}>{segment.text}</mark> : <span key={index}>{segment.text}</span>)}</p>}
      {context ?? <div className={styles.sponsor}>{bill.sponsor_id ? <RepresentativeAvatarBadge id={bill.sponsor_id} name={bill.sponsor_name || "Sponsor"} congress={bill.session} party={bill.sponsor_party} representative={bill.sponsor_bioguide_id || bill.sponsor_image_url ? { bioguide_id: bill.sponsor_bioguide_id ?? "", image_url: bill.sponsor_image_url } : undefined} notes={["Introduced this bill", ...(sponsorState ? [`State: ${sponsorState}`] : [])]} /> : <span>Sponsor not recorded</span>}</div>}
      {stage ? <StageTrack stage={stage} color={color} /> : <p className={styles.actionText}>{readable(bill.status || "Status unavailable")}</p>}
      <div className={styles.cardFooter}><span>Last action<br /><time>{dateLabel(bill.last_action_at)}</time></span>{footer}</div>
      {feedback}
    </div>
  </article>;
}
