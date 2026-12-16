import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SimilarBills from "@/app/bills/[id]/similar-bills";
import { getRelatedBills, type BillListItem } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  getRelatedBills: vi.fn(),
}));

vi.mock("@/app/components/DashboardBillReader", () => ({
  default: ({
    bill,
    children,
  }: {
    bill: BillListItem;
    children: (
      summary: string | null,
      enhance: null,
      feedback: null,
      currentBill: BillListItem,
    ) => React.ReactNode;
  }) => <>{children(bill.card_summary ?? null, null, null, bill)}</>,
}));

function makeBill(id: number): BillListItem {
  return {
    id,
    jurisdiction: "federal",
    session: 119,
    bill_number: `HR ${id}`,
    title: `Related Bill ${id}`,
    status: "Introduced",
    introduced_at: "2026-01-10T00:00:00Z",
    last_action_at: "2026-02-10T00:00:00Z",
    sponsor_name: null,
    sponsor_bioguide_id: null,
    sponsor_party: null,
    topics: [],
    card_summary: `Summary for bill ${id}.`,
  };
}

describe("SimilarBills", () => {
  let observerCallback: IntersectionObserverCallback | null = null;
  const originalIntersectionObserver = globalThis.IntersectionObserver;

  beforeEach(() => {
    vi.clearAllMocks();
    observerCallback = null;
    class MockIntersectionObserver implements IntersectionObserver {
      readonly root = null;
      readonly rootMargin = "";
      readonly thresholds: readonly number[] = [];
      constructor(cb: IntersectionObserverCallback) {
        observerCallback = cb;
      }
      observe = vi.fn();
      unobserve = vi.fn();
      disconnect = vi.fn();
      takeRecords = () => [];
    }
    globalThis.IntersectionObserver = MockIntersectionObserver;
  });

  afterEach(() => {
    globalThis.IntersectionObserver = originalIntersectionObserver;
  });

  it("renders the first page of similar bills and reveals more on scroll", async () => {
    vi.mocked(getRelatedBills).mockResolvedValue({
      results: Array.from({ length: 8 }, (_, idx) => ({
        bill: makeBill(100 + idx),
        similarity_score: 0.9 - idx * 0.05,
        method: "crs",
      })),
    });

    render(<SimilarBills billId={42} />);
    expect(await screen.findByText("Related Bill 100")).toBeVisible();
    expect(getRelatedBills).toHaveBeenCalledWith(42, { limit: 50 });
    expect(screen.getByText("8 bills")).toBeVisible();
    expect(screen.getByText("Related Bill 105")).toBeVisible();
    expect(screen.queryByText("Related Bill 106")).not.toBeInTheDocument();

    act(() => {
      observerCallback?.(
        [{ isIntersecting: true } as IntersectionObserverEntry],
        {} as IntersectionObserver,
      );
    });

    expect(await screen.findByText("Related Bill 106")).toBeVisible();
    expect(screen.getByText("Related Bill 107")).toBeVisible();
  });

  it("shows empty state when no similar bills exist", async () => {
    vi.mocked(getRelatedBills).mockResolvedValue({ results: [] });

    render(<SimilarBills billId={42} />);
    expect(await screen.findByText("No similar bills have been matched yet.")).toBeVisible();
  });

  it("shows error state and retries on click", async () => {
    vi.mocked(getRelatedBills)
      .mockRejectedValueOnce(new Error("Network error"))
      .mockResolvedValueOnce({
        results: [{ bill: makeBill(201), similarity_score: 0.85, method: "text" }],
      });

    render(<SimilarBills billId={42} />);
    expect(await screen.findByText("Network error")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Related Bill 201")).toBeVisible();
  });

  it("renders Follow/Unfollow buttons for signed-in users", async () => {
    const onToggleFollow = vi.fn();
    vi.mocked(getRelatedBills).mockResolvedValue({
      results: [
        { bill: makeBill(301), similarity_score: 0.9, method: "crs" },
        { bill: makeBill(302), similarity_score: 0.8, method: "crs" },
      ],
    });

    render(
      <SimilarBills
        billId={42}
        hasAccount
        trackingReady
        trackedBillIds={[302]}
        onToggleFollow={onToggleFollow}
      />,
    );
    expect(await screen.findByText("Related Bill 301")).toBeVisible();
    await userEvent.click(screen.getByRole("button", { name: "Follow" }));
    expect(onToggleFollow).toHaveBeenCalledWith(301);
    expect(screen.getByRole("button", { name: "Unfollow" })).toBeVisible();
  });
});
