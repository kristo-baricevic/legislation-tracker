"use client";

import Link from "next/link";
import { useFollowedTopics } from "./FollowedTopics";
import styles from "./topic-pill.module.css";

export default function TopicPill({ id, name }: { id: number; name: string }) {
  const followed = useFollowedTopics().has(id);
  return <Link className={styles.pill} href={`/bills?topic_id=${id}`}
    data-followed-topic={followed || undefined} aria-description={followed ? "Followed topic" : undefined}>{name}</Link>;
}
