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

export function selectDocumentComparisonPair(
  documents: BillDocumentItem[],
): [BillDocumentItem, BillDocumentItem] | null {
  const after = documents.find((document) => document.is_active_version);
  if (!after || after.source_order === null) return null;
  let before: BillDocumentItem | null = null;
  for (const document of documents) {
    if (
      document.source_order !== null &&
      document.source_order < after.source_order &&
      document.source_order > (before?.source_order ?? 0)
    ) {
      before = document;
    }
  }
  return before ? [before, after] : null;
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
  return <BillVersionComparison key={billId} billId={billId} documents={documents} initialPair={selectDocumentComparisonPair(documents)} />;
}

export function BillHistory({ billId }: { billId: number }) {
  const [changes, setChanges] = useState<BillChangesPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadingTimeline, setLoadingTimeline] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setChanges(null);
    setError(null);
    getBillChanges(billId)
      .then((page) => {
        if (!cancelled) setChanges({ ...page, results: mergeEvents([], page.results) });
      })
      .catch((cause: unknown) => {
        if (!cancelled) {
          setError(
            cause instanceof Error
              ? cause.message
              : "Could not load bill changes.",
          );
        }
      });
    return () => {
      cancelled = true;
    };
  }, [billId]);

  async function loadTimeline(direction: "older" | "newer") {
    if (!changes) return;
    const cursor =
      direction === "older" ? changes.older_cursor : changes.page_end_cursor;
    if (!cursor) return;
    setLoadingTimeline(true);
    setError(null);
    try {
      const page = await getBillChanges(
        billId,
        direction === "older"
          ? { beforeCursor: cursor }
          : { afterCursor: cursor },
      );
      setChanges((current) => {
        if (!current) return { ...page, results: mergeEvents([], page.results) };
        const completedInitialHistory =
          direction === "older" &&
          current.initial_window_truncated &&
          !page.has_more_older;
        return {
          ...current,
          results: mergeEvents(current.results, page.results),
          older_cursor:
            direction === "older" ? page.older_cursor : current.older_cursor,
          page_end_cursor:
            direction === "newer"
              ? page.page_end_cursor ?? current.page_end_cursor
              : completedInitialHistory
                ? current.stream_head_cursor
                : current.page_end_cursor,
          has_more_older:
            direction === "older" ? page.has_more_older : current.has_more_older,
          has_more_newer:
            direction === "newer" ? page.has_more_newer : current.has_more_newer,
          unread_count: page.unread_count,
          initial_window_truncated: completedInitialHistory
            ? false
            : current.initial_window_truncated,
        };
      });
    } catch (cause) {
      setError(
        cause instanceof Error ? cause.message : "Could not load more changes.",
      );
    } finally {
      setLoadingTimeline(false);
    }
  }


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
      {changes?.initial_window_truncated && (
        <p className="text-sm text-slate-600 dark:text-green-600">
          Showing the newest changes first; older history is available.
        </p>
      )}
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
      {changes && (changes.has_more_older || changes.has_more_newer) && (
        <div className="flex flex-wrap gap-3">
          {changes.has_more_older && (
            <button
              type="button"
              disabled={loadingTimeline}
              onClick={() => void loadTimeline("older")}
              className="border border-slate-700 px-3 py-1.5 text-sm disabled:opacity-50 dark:border-green-700"
            >
              Load older changes
            </button>
          )}
          {changes.has_more_newer && (
            <button
              type="button"
              disabled={loadingTimeline}
              onClick={() => void loadTimeline("newer")}
              className="border border-slate-700 px-3 py-1.5 text-sm disabled:opacity-50 dark:border-green-700"
            >
              Load newer changes
            </button>
          )}
        </div>
      )}

      </div>
    </section>
  );
}
