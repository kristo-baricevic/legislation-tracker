"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import BillCard from "@/app/components/BillCard";
import DashboardBillReader from "@/app/components/DashboardBillReader";
import LoadingSpinner from "@/app/components/LoadingSpinner";
import styles from "@/app/components/bill-deck.module.css";
import { getRelatedBills, type RelatedBillItem } from "@/lib/api";
import { useReaderPanelVisible } from "./reader-tabs";

const PAGE_SIZE = 6;
const MAX_RELATED_LIMIT = 50;

export default function SimilarBills({
  billId,
  hasAccount = false,
  trackingReady = false,
  trackingError = null,
  trackedBillIds = [],
  pendingBillIds,
  onToggleFollow,
  onRetryTracking,
}: {
  billId: number;
  hasAccount?: boolean;
  trackingReady?: boolean;
  trackingError?: string | null;
  trackedBillIds?: number[];
  pendingBillIds?: ReadonlySet<number>;
  onToggleFollow?: (targetBillId: number) => void;
  onRetryTracking?: () => void;
}) {
  const panelVisible = useReaderPanelVisible();
  const [items, setItems] = useState<RelatedBillItem[] | null>(null);
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const hasLoaded = useRef(false);
  const endOfResults = useRef<HTMLDivElement>(null);

  const load = useCallback(async (signal?: { cancelled: boolean }) => {
    setLoading(true);
    setError(null);
    try {
      const response = await getRelatedBills(billId, { limit: MAX_RELATED_LIMIT });
      if (signal?.cancelled) return;
      setItems(response.results ?? []);
      setVisibleCount(PAGE_SIZE);
    } catch (cause: unknown) {
      if (signal?.cancelled) return;
      setError(
        cause instanceof Error ? cause.message : "Could not load similar bills.",
      );
    } finally {
      if (!signal?.cancelled) setLoading(false);
    }
  }, [billId]);

  useEffect(() => {
    if (!panelVisible || hasLoaded.current) return;
    hasLoaded.current = true;
    const signal = { cancelled: false };
    void load(signal);
    return () => {
      signal.cancelled = true;
      if (items === null) hasLoaded.current = false;
    };
  }, [load, panelVisible, items]);

  const hasMore = items !== null && visibleCount < items.length;

  useEffect(() => {
    if (
      !panelVisible ||
      !endOfResults.current ||
      !hasMore ||
      loading ||
      error ||
      typeof IntersectionObserver === "undefined"
    ) {
      return;
    }
    let active = true;
    const observer = new IntersectionObserver(
      (entries) => {
        if (active && entries.some((entry) => entry.isIntersecting)) {
          active = false;
          setVisibleCount((count) => count + PAGE_SIZE);
        }
      },
      { rootMargin: "240px 0px" },
    );
    observer.observe(endOfResults.current);
    return () => {
      active = false;
      observer.disconnect();
    };
  }, [panelVisible, hasMore, loading, error, visibleCount]);

  const visibleItems = items ? items.slice(0, visibleCount) : [];

  return (
    <div className="mb-6">
      <div className="mb-4 flex items-baseline justify-between gap-3">
        <h2 className="text-lg font-semibold text-slate-900 dark:text-green-400">
          Similar bills
        </h2>
        {items !== null && items.length > 0 && (
          <span className="text-sm text-slate-600 dark:text-green-500">
            {items.length} bill{items.length !== 1 ? "s" : ""}
          </span>
        )}
      </div>

      <LoadingSpinner active={loading && items === null} label="Loading similar bills…" />

      {trackingError && (
        <p role="alert" className="mb-3 text-sm text-red-700 dark:text-red-300">
          {trackingError}
        </p>
      )}

      {!loading && error && (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm text-red-700 dark:text-red-300">
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void load()}
            className="cursor-pointer rounded border border-current px-2.5 py-1 font-semibold"
          >
            Retry
          </button>
        </div>
      )}

      {!loading && !error && items && items.length === 0 && (
        <p className="text-sm text-slate-600 dark:text-green-500">
          No similar bills have been matched yet.
        </p>
      )}

      {visibleItems.length > 0 && (
        <div className={styles.deck}>
          <div
            className={styles.grid}
            role="region"
            aria-label="Similar bills grid"
          >
            {visibleItems.map(({ bill }) => (
              <DashboardBillReader key={bill.id} bill={bill}>
                {(summary, enhance, feedback, currentBill) => (
                  <BillCard
                    bill={currentBill}
                    summary={summary}
                    feedback={feedback}
                    footer={
                      <div className="bill-card-actions">
                        {hasAccount ? (
                          trackingReady ? (
                            <button
                              type="button"
                              aria-disabled={pendingBillIds?.has(currentBill.id) ?? false}
                              aria-pressed={trackedBillIds.includes(currentBill.id)}
                              onClick={() => onToggleFollow?.(currentBill.id)}
                            >
                              {trackedBillIds.includes(currentBill.id) ? "Unfollow" : "Follow"}
                            </button>
                          ) : (
                            <button
                              type="button"
                              disabled={!trackingError}
                              aria-busy={!trackingError}
                              aria-label={trackingError ? "Retry follow status" : "Loading follow status"}
                              onClick={() => onRetryTracking?.()}
                            >
                              {trackingError ? "Retry" : "Follow"}
                            </button>
                          )
                        ) : (
                          <Link href="/login">Log in to follow</Link>
                        )}
                        {enhance}
                      </div>
                    }
                  />
                )}
              </DashboardBillReader>
            ))}
          </div>
          {hasMore && (
            <div
              ref={endOfResults}
              className="mt-4 flex min-h-10 items-center justify-center"
              aria-label="More similar bills"
            >
              <LoadingSpinner active label="Loading more similar bills…" />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
