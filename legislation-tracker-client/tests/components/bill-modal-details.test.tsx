import React from "react";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import BillModalDetails from "@/app/components/BillModalDetails";
import { getReaderItems, getVotes } from "@/lib/api";
import type { BillEnhancement, BillDetail } from "@/lib/api";

vi.mock("@/lib/api", async original => ({ ...await original<typeof import("@/lib/api")>(), getReaderItems: vi.fn(), getVotes: vi.fn() }));
const line = { id: "line-1", source_id: "source-1", section_id: "sec-1", section_path: [], kind: "requirement" as const, display_text: "Schools must check applications for identity fraud.", actor: null, action: null, effect: null, exact_financial_count: 0, exact_financial_preview: [], timeline_count: 0, timeline_preview: [], definition_count: 0 };

beforeEach(() => {
  vi.mocked(getReaderItems).mockReset();
  vi.mocked(getVotes).mockReset();
  vi.mocked(getVotes).mockResolvedValue({ count: 0, next: null, previous: null, results: [] });
  vi.mocked(getReaderItems).mockResolvedValue({ count: 1, next: null, previous: null, results: [line], section_supplements: [] });
});

it("uses the same 3-card breakdown layout on small enhanced bills and hides it for another document version", () => {
  const enhancement = { status: "succeeded", source_compatible: true, result: {
    schema_version: "1.4", identity: { contract_id: null, contract_hash: null, document_id: 4, document_content_hash: "text" },
    summary: [], explanations: [], source_review: { reviewed_sources: ["src_0001"], financial_items: [], additional_changes: [],
      policy_changes: [{ title: "Protect workers", text: "Employers must protect workers.", cited_sources: [] }] },
  } } as unknown as BillEnhancement;
  const view = render(<BillModalDetails billId={1876} document={{ id: 4 } as BillDetail["documents"][number]} enhancement={enhancement} />);
  expect(screen.getByRole("link", { name: /1\s+Policy changes/i })).toHaveAttribute("href", "/bills/1876?tab=changes");
  expect(screen.getByRole("link", { name: /0\s+Money & funding/i })).toHaveAttribute("href", "/bills/1876?tab=money");
  expect(screen.getByRole("link", { name: /0\s+Key terms/i })).toHaveAttribute("href", "/bills/1876?tab=terms");
  expect(screen.queryByText("Employers must protect workers.")).not.toBeInTheDocument();
  expect(getReaderItems).not.toHaveBeenCalled();

  view.rerender(<BillModalDetails billId={1876} document={{ id: 5 } as BillDetail["documents"][number]} enhancement={enhancement} />);
  expect(screen.getByText("A detailed breakdown is not available yet.")).toBeVisible();
});

it("links to full bill tabs with exact counts on enhanced bills with many changes", () => {
  const enhancement = { status: "succeeded", source_compatible: true, result: {
    schema_version: "1.4", identity: { contract_id: 7, contract_hash: "hash", document_id: 4, document_content_hash: "text" },
    summary: [], explanations: [], source_review: {
      reviewed_sources: ["src_0001"],
      additional_changes: [],
      financial_items: [{ label: "Grant", amount_display: "$5M", text: "Authorizes $5M.", fiscal_years: [2026], cited_sources: [] }],
      policy_changes: Array.from({ length: 5 }, (_, i) => ({
        title: `Change ${i + 1}`,
        text: `Explanation ${i + 1}.`,
        cited_sources: [],
      })),
    },
  } } as unknown as BillEnhancement;
  render(
    <BillModalDetails
      billId={1876}
      contractId={7}
      contractHash="hash"
      readerStats={{ line_item_count: 10, financial_item_count: 2, definition_item_count: 4 }}
      document={{ id: 4 } as BillDetail["documents"][number]}
      enhancement={enhancement}
    />,
  );
  expect(screen.getByRole("link", { name: /5\s+Policy changes/i })).toHaveAttribute("href", "/bills/1876?tab=changes");
  expect(screen.getByRole("link", { name: /1\s+Money & funding/i })).toHaveAttribute("href", "/bills/1876?tab=money");
  expect(screen.getByRole("link", { name: /4\s+Key terms/i })).toHaveAttribute("href", "/bills/1876?tab=terms");
  expect(getReaderItems).not.toHaveBeenCalled();
});

it("uses contract readerStats directly on unenhanced bills without fetching reader items", () => {
  render(
    <BillModalDetails
      billId={1876}
      contractId={7}
      readerStats={{ line_item_count: 24, financial_item_count: 3, definition_item_count: 0 }}
    />,
  );
  expect(screen.getByRole("link", { name: /24\s+Bill provisions/i })).toHaveAttribute("href", "/bills/1876?tab=changes");
  expect(screen.getByRole("link", { name: /3\s+Money & funding/i })).toHaveAttribute("href", "/bills/1876?tab=money");
  expect(screen.getByRole("link", { name: /0\s+Key terms/i })).toHaveAttribute("href", "/bills/1876?tab=terms");
  expect(getReaderItems).not.toHaveBeenCalled();
});

it("falls back to fetching count and supports retry when contract readerStats are absent", async () => {
  vi.mocked(getReaderItems).mockRejectedValueOnce(new Error("offline"));
  render(<BillModalDetails billId={1876} contractId={7} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the breakdown");
  await userEvent.click(screen.getByRole("button", { name: "Retry breakdown" }));
  expect(await screen.findByRole("link", { name: /1\s+Bill provisions/i })).toHaveAttribute("href", "/bills/1876?tab=changes");
});

it("renders compact clickable vote cards with tallies, no external links, and overflow count", async () => {
  const votes = [
    { id: 1, bill: 1876, congress: 119, chamber: "house", session_number: 2, roll_number: 314, vote_date: "2026-09-16", result: "Passed", yeas: 401, nays: 14, question: "On Motion to Suspend the Rules and Pass", source_url: "https://clerk.house.gov/Votes/2026314" },
    { id: 2, bill: 1876, congress: 119, chamber: "senate", session_number: 2, roll_number: 90, vote_date: "2026-09-10", result: "Failed", yeas: 42, nays: 55, question: "On Cloture" },
    { id: 3, bill: 1876, congress: 119, chamber: "house", session_number: 2, roll_number: 300, vote_date: "2026-09-01", result: "Passed", yeas: 220, nays: 205 },
    { id: 4, bill: 1876, congress: 119, chamber: "house", session_number: 2, roll_number: 299, vote_date: "2026-08-30", result: "Passed", yeas: 218, nays: 207 },
  ];
  vi.mocked(getVotes).mockResolvedValue({ count: 4, next: null, previous: null, results: votes });
  render(<BillModalDetails billId={1876} />);
  expect(await screen.findByRole("heading", { name: "Voting record" })).toBeVisible();
  expect(screen.getByRole("link", { name: /House.*Passed.*On Motion to Suspend/i })).toHaveAttribute("href", "/bills/1876?tab=votes");
  expect(screen.getByRole("img", { name: "401 Yea, 14 Nay" })).toBeVisible();
  expect(screen.queryByRole("link", { name: /Official source/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Full roll call/i })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Member votes/i })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "See all 4 votes" })).toHaveAttribute("href", "/bills/1876?tab=votes");
  expect(screen.queryByText(/Roll call 299/)).not.toBeInTheDocument();
});
