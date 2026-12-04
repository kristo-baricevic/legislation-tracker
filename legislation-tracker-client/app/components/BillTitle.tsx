"use client";

import Link from "next/link";
import styles from "./bill-title.module.css";

type Props = { title: string; clamp?: boolean } & (
  | { billId: number; onOpen?: () => boolean | void; listQuery?: string }
  | { billId?: undefined; onOpen: () => void; listQuery?: never }
);

export default function BillTitle({ title, clamp, billId, onOpen, listQuery }: Props) {
  const label = title || "Untitled bill";
  const className = clamp ? `${styles.control} ${styles.clamped}` : styles.control;
  if (billId === undefined) {
    return <h3><button data-bill-title className={className} type="button" onClick={onOpen}>{label}</button></h3>;
  }
  const href = `/bills/${billId}${listQuery ? "?" + new URLSearchParams({ list: listQuery }) : ""}`;
  return <h3>{onOpen ? <a className={className} href={href} onClick={event => {
    if (event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey && onOpen() !== false) event.preventDefault();
  }}>{label}</a> : <Link className={className} href={href}>{label}</Link>}</h3>;
}
