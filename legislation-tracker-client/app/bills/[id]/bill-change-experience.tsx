"use client";
import CardTooltip from "@/app/components/CardTooltip";
import LoadingSpinner from "@/app/components/LoadingSpinner";

import { useEffect, useState } from "react";

import {
  getBillChanges,
  type BillChangesPage,
  type BillDocumentItem,
} from "@/lib/api";

import BillVersionComparison from "./bill-version-comparison";

interface ContractComparisonIdentity {
  id: number;
  computed_at: string;
}

export function sortDocumentsOldestToNewest(
  documents: BillDocumentItem[],
): BillDocumentItem[] {
  return [...documents].sort((a, b) => {
    const aIsLaw = /\bpublic law\b/i.test(a.version_label);
    const bIsLaw = /\bpublic law\b/i.test(b.version_label);
    if (aIsLaw !== bIsLaw) return aIsLaw ? 1 : -1;
    if (a.source_order !== null && b.source_order !== null && a.source_order !== b.source_order) {
      return a.source_order - b.source_order;
    }
    if (a.source_order !== null && b.source_order === null) return -1;
    if (a.source_order === null && b.source_order !== null) return 1;
    if (a.is_active_version !== b.is_active_version) return a.is_active_version ? 1 : -1;
    const aTime = a.downloaded_at ? Date.parse(a.downloaded_at) : Number.NaN;
    const bTime = b.downloaded_at ? Date.parse(b.downloaded_at) : Number.NaN;
    if (!Number.isNaN(aTime) && !Number.isNaN(bTime) && aTime !== bTime) return aTime - bTime;
    return a.id - b.id;
  });
}

export function selectDocumentComparisonPair(
  documents: BillDocumentItem[],
): [BillDocumentItem, BillDocumentItem] | null {
  const ordered = sortDocumentsOldestToNewest(documents);
  if (ordered.length < 2) return null;
  return [ordered[0], ordered[ordered.length - 1]];
}

function mergeEvents(
  existing: BillChangesPage["results"],
  incoming: BillChangesPage["results"],
) {
  const byId = new Map(
    [...existing, ...incoming].map((event) => [event.id, event]),
  );
  return [...byId.values()].sort(
    (left, right) =>
      Date.parse(right.occurred_at) - Date.parse(left.occurred_at) ||
      right.id - left.id,
  );
}

function objectValue(value: unknown, key: string): unknown {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return null;
  return (value as Record<string, unknown>)[key];
}

function readableChangeDetail(change: BillChangesPage["results"][number]): string | null {
  const beforeStatus = objectValue(change.before, "status");
  const afterStatus = objectValue(change.after, "status");
  if (typeof afterStatus === "string") {
    const previous = typeof beforeStatus === "string" ? beforeStatus.trim() : "";
    if (!previous || afterStatus.trimStart().startsWith(previous)) return `Status: ${afterStatus}`;
    return `${previous} → ${afterStatus}`;
  }
  const version = objectValue(change.after, "version_label");
  if (typeof version === "string") return `Version: ${version}`;
  const topics = objectValue(change.after, "topics");
  if (Array.isArray(topics) && topics.every((topic) => typeof topic === "string")) {
    return `Policy areas: ${topics.join(", ")}`;
  }
  return null;
}

interface HistoryEntry {
  id: number;
  summary: string;
  metadata: string;
}

interface HistoryDayGroup {
  dayKey: string;
  dateLabel: string;
  occurredAt: string;
  entries: HistoryEntry[];
}

function eventMetadataLines(change: BillChangesPage["results"][number]): string[] {
  const date = new Date(change.occurred_at);
  return [
    Number.isNaN(date.getTime()) ? change.occurred_at : date.toLocaleString(),
    change.type.replaceAll("_", " "),
    readableChangeDetail(change),
    change.document_id != null && `Document #${change.document_id}`,
    change.contract_id != null && `Contract #${change.contract_id}`,
  ].filter((line): line is string => Boolean(line));
}

function groupHistoryByDate(
  events: BillChangesPage["results"],
): HistoryDayGroup[] {
  const groups: HistoryDayGroup[] = [];
  const byDay = new Map<
    string,
    {
      group: HistoryDayGroup;
      entriesBySummary: Map<string, { entry: HistoryEntry; lines: Set<string> }>;
    }
  >();

  for (const change of events) {
    const date = new Date(change.occurred_at);
    const valid = !Number.isNaN(date.getTime());
    const dayKey = valid
      ? `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`
      : change.occurred_at;
    const dateLabel = valid
      ? date.toLocaleDateString(undefined, {
          year: "numeric",
          month: "short",
          day: "numeric",
        })
      : change.occurred_at;

    let bucket = byDay.get(dayKey);
    if (!bucket) {
      const group: HistoryDayGroup = {
        dayKey,
        dateLabel,
        occurredAt: change.occurred_at,
        entries: [],
      };
      bucket = { group, entriesBySummary: new Map() };
      byDay.set(dayKey, bucket);
      groups.push(group);
    }

    const summaryKey = change.summary.trim().toLowerCase();
    const lines = eventMetadataLines(change);
    const existing = bucket.entriesBySummary.get(summaryKey);
    if (existing) {
      for (const line of lines) existing.lines.add(line);
      existing.entry.metadata = [...existing.lines].join("\n");
    } else {
      const lineSet = new Set(lines);
      const entry: HistoryEntry = {
        id: change.id,
        summary: change.summary,
        metadata: [...lineSet].join("\n"),
      };
      bucket.entriesBySummary.set(summaryKey, { entry, lines: lineSet });
      bucket.group.entries.push(entry);
    }
  }

  return groups;
}

export default function BillChangeExperience({
  billId,
  documents,
}: {
  billId: number;
  contracts: ContractComparisonIdentity[];
  documents: BillDocumentItem[];
}) {
  const orderedDocuments = sortDocumentsOldestToNewest(documents);
  return <BillVersionComparison key={billId} billId={billId} documents={orderedDocuments} initialPair={selectDocumentComparisonPair(orderedDocuments)} />;
}

const MAX_HISTORY_PAGES = 25;

export function BillHistory({ billId }: { billId: number }) {
  const [changes, setChanges] = useState<BillChangesPage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setChanges(null);
    setError(null);
    (async () => {
      try {
        const first = await getBillChanges(billId);
        let merged = mergeEvents([], first.results);
        if (!cancelled) {
          setChanges({
            ...first,
            results: merged,
            has_more_older: false,
            has_more_newer: false,
            initial_window_truncated: false,
          });
        }
        let olderCursor = first.has_more_older ? first.older_cursor : null;
        let pageCount = 1;
        while (!cancelled && olderCursor && pageCount < MAX_HISTORY_PAGES) {
          const next = await getBillChanges(billId, { beforeCursor: olderCursor });
          merged = mergeEvents(merged, next.results);
          olderCursor = next.has_more_older && next.older_cursor !== olderCursor ? next.older_cursor : null;
          pageCount += 1;
          if (!cancelled) {
            setChanges({
              ...first,
              results: merged,
              has_more_older: false,
              has_more_newer: false,
              initial_window_truncated: false,
            });
          }
        }
        let newerCursor = first.has_more_newer ? first.page_end_cursor : null;
        while (!cancelled && newerCursor && pageCount < MAX_HISTORY_PAGES) {
          const next = await getBillChanges(billId, { afterCursor: newerCursor });
          merged = mergeEvents(merged, next.results);
          newerCursor = next.has_more_newer && next.page_end_cursor && next.page_end_cursor !== newerCursor ? next.page_end_cursor : null;
          pageCount += 1;
          if (!cancelled) {
            setChanges({
              ...first,
              results: merged,
              has_more_older: false,
              has_more_newer: false,
              initial_window_truncated: false,
            });
          }
        }
      } catch (cause: unknown) {
        if (!cancelled) {
          setError(
            cause instanceof Error
              ? cause.message
              : "Could not load bill changes.",
          );
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [billId]);


  return (
    <section className="mb-6 space-y-4 rounded-lg border border-slate-400/80 bg-white/80 p-4 shadow-sm dark:border-green-800/80 dark:bg-green-950/20 dark:shadow-none">
      <h2 className="font-semibold">Bill history</h2>
      <div className="mt-4 space-y-4">
      {error && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          {error}
        </p>
      )}
      <LoadingSpinner active={!changes && !error} label="Loading change history…" />
      {changes &&
        (changes.results.length ? (
          <ol aria-label="Bill actions" className="ml-1">
            {groupHistoryByDate(changes.results).map((group) => (
              <li
                key={group.dayKey}
                className="relative pb-5 pl-5 last:pb-0 before:absolute before:top-2 before:-bottom-2 before:left-0 before:border-l before:border-slate-300 last:before:hidden dark:before:border-green-800"
              >
                <span
                  aria-hidden="true"
                  className="absolute top-1.5 left-0 size-2 -translate-x-[3px] rounded-full bg-slate-500 dark:bg-green-400"
                />
                <time
                  dateTime={group.occurredAt}
                  className="block whitespace-nowrap text-sm font-medium text-slate-600 dark:text-green-500"
                >
                  {group.dateLabel}
                </time>
                <div className="mt-1 space-y-1">
                  {group.entries.map((entry) => (
                    <div key={entry.id}>
                      <CardTooltip text={entry.metadata}>
                        <span
                          tabIndex={0}
                          className="inline-flex cursor-default rounded-sm font-semibold focus-visible:outline-2"
                        >
                          {entry.summary}
                        </span>
                      </CardTooltip>
                    </div>
                  ))}
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-sm text-slate-600 dark:text-green-600">
            No changes have been recorded yet.
          </p>
        ))}

      </div>
    </section>
  );
}
