"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { getRepresentativeCommittees, type CommitteeMembershipItem } from "@/lib/api";
import LoadingSpinner from "./LoadingSpinner";
import styles from "../representatives/[id]/representative-page.module.css";

export default function RepresentativeCommittees({ representativeId, congress }: { representativeId: number; congress: number }) {
  const [memberships, setMemberships] = useState<CommitteeMembershipItem[]>([]);
  const [request, setRequest] = useState({ page: 1 });
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [hasMore, setHasMore] = useState(false);

  useEffect(() => {
    let active = true;
    getRepresentativeCommittees(representativeId, congress, request.page).then(response => {
      if (!active) return;
      setMemberships(previous => request.page === 1 ? response.results : [...previous, ...response.results]);
      setHasMore(Boolean(response.next));
      setStatus("ready");
    }).catch(() => { if (active) setStatus("error"); });
    return () => { active = false; };
  }, [representativeId, congress, request]);

  function load(page: number) {
    setStatus("loading");
    setRequest({ page });
  }

  return <section>
    <h2>Committees</h2>
    {memberships.length > 0 && <ul className={styles.committees}>{memberships.map(({ committee, congress, role, is_current }) => {
      const params = new URLSearchParams({ congress: String(congress), committee: String(committee.id), search: committee.name });
      return <li key={committee.id}>
        <strong><Link href={`/committees?${params}#committee-${committee.id}`}>{committee.name}</Link></strong>
        <span>{role.replaceAll("_", " ")}{!is_current && " · Former"}</span>
      </li>;
    })}</ul>}
    {status === "loading" && <LoadingSpinner label="Loading committees…" />}
    {status === "error" && <p role="alert">Could not load committee assignments. <button onClick={() => load(request.page)}>Retry</button></p>}
    {status === "ready" && !memberships.length && <p className={styles.note}>No committee assignments available.</p>}
    {status === "ready" && hasMore && <div className={styles.pagination}><button onClick={() => load(request.page + 1)}>Load more committees</button></div>}
  </section>;
}
