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

it("shows a small document-only XML review inline without an NLP contract, and hides it for another version", () => {
  const enhancement = { status: "succeeded", source_compatible: true, result: {
    schema_version: "1.4", identity: { contract_id: null, contract_hash: null, document_id: 4, document_content_hash: "text" },
    summary: [], explanations: [], source_review: { reviewed_sources: ["src_0001"], financial_items: [], additional_changes: [],
      policy_changes: [{ title: "Protect workers", text: "Employers must protect workers.", cited_sources: [] }] },
  } } as unknown as BillEnhancement;
  const view = render(<BillModalDetails billId={1876} document={{ id: 4 } as BillDetail["documents"][number]} enhancement={enhancement} />);
  expect(screen.getByText("Employers must protect workers.")).toBeVisible();
  expect(screen.queryByRole("navigation", { name: "Bill explanation pages" })).not.toBeInTheDocument();
  expect(getReaderItems).not.toHaveBeenCalled();
  view.rerender(<BillModalDetails billId={1876} document={{ id: 5 } as BillDetail["documents"][number]} enhancement={enhancement} />);
  expect(screen.queryByText("Employers must protect workers.")).not.toBeInTheDocument();
});

it("uses the saved explanation only for the exact matching contract and source wording", async () => {
  const document = { id: 4 } as BillDetail["documents"][number];
  const enhancement: BillEnhancement = { id: 9, bill_id: 1876, provider: "openai", requested_model: "test",
    reasoning_effort: "none", prompt_version: "1", output_schema_version: "1.4", source_packet_version: "1",
    source_fingerprint: "source", request_fingerprint: "request", truncated: false, coverage_notice: null,
    disclaimer: "", usage: { input_tokens: 0, output_tokens: 0, total_tokens: 0 },
    created_at: "2026-11-22T00:00:00Z", updated_at: "2026-11-22T00:00:00Z", completed_at: "2026-11-22T00:00:00Z", latest_attempt: null,
    status: "succeeded", source_compatible: true, result: {
    schema_version: "1.4", identity: { contract_id: 7, contract_hash: "hash", document_id: 4, document_content_hash: "text" },
    summary: [], explanations: [{ kind: "line_item", item_id: line.id, target_id: "line_item:line-1", unresolved_reason: null,
      source_quotes: [{ source_ref: "source-1", quote: "identity fraud" }], status: "explained", original_text: line.display_text,
      contract_id: 7, contract_hash: "hash", document_id: 4, document_content_hash: "text", text: "Schools must check for fake applications.", cited_sources: [{ source_ref: "source-1", label: "Cited source", section_label: null, quoted_text: "identity fraud", start_char: 0, end_char: 14 }] }],
  } };
  const view = render(<BillModalDetails billId={1876} contractId={7} contractHash="hash" document={document} enhancement={enhancement} />);
  expect(await screen.findByText("Schools must check for fake applications.")).toBeVisible();
  expect(screen.queryByText(line.display_text)).not.toBeInTheDocument();
  view.rerender(<BillModalDetails billId={1876} contractId={7} contractHash="new-hash" document={document} enhancement={enhancement} />);
  expect(screen.getByText(line.display_text)).toBeVisible();
  expect(screen.queryByText("Schools must check for fake applications.")).not.toBeInTheDocument();
  if (enhancement.result?.schema_version !== "1.4") throw new Error("Expected reader fixture");
  enhancement.result.source_review = { reviewed_sources: ["source-1"], financial_items: [], additional_changes: [],
    policy_changes: [{ title: "Prevent fraud", text: "Schools must check for fake applications.", cited_sources: enhancement.result.explanations[0].cited_sources }] };
  vi.mocked(getReaderItems).mockClear();
  view.rerender(<BillModalDetails billId={1876} contractId={7} contractHash="hash" document={document} enhancement={enhancement} />);
  expect(screen.getByText("Prevent fraud")).toBeVisible();
  expect(screen.queryByRole("status", { name: "Loading breakdown" })).not.toBeInTheDocument();
  expect(getReaderItems).not.toHaveBeenCalled();
});

it("links to full bill tabs instead of slicing or paginating when an enhanced bill has more than 3 changes", () => {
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
  expect(screen.queryByText("Explanation 1.")).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: /Policy changes.*5 provisions/i })).toHaveAttribute("href", "/bills/1876?tab=changes");
  expect(screen.getByRole("link", { name: /Money & funding.*1 financial provision/i })).toHaveAttribute("href", "/bills/1876?tab=money");
  expect(screen.getByRole("link", { name: /Key terms.*4 defined terms/i })).toHaveAttribute("href", "/bills/1876?tab=terms");
  expect(getReaderItems).not.toHaveBeenCalled();
});

it("uses contract readerStats directly on large unenhanced bills without fetching reader items", () => {
  render(
    <BillModalDetails
      billId={1876}
      contractId={7}
      readerStats={{ line_item_count: 24, financial_item_count: 3, definition_item_count: 0 }}
    />,
  );
  expect(screen.getByRole("link", { name: /Bill provisions.*24 provisions/i })).toHaveAttribute("href", "/bills/1876?tab=changes");
  expect(screen.getByRole("link", { name: /Money & funding.*3 financial provisions/i })).toHaveAttribute("href", "/bills/1876?tab=money");
  expect(screen.queryByText(/Key terms/i)).not.toBeInTheDocument();
  expect(getReaderItems).not.toHaveBeenCalled();
});

it("retries a failed breakdown load on small unenhanced bills", async () => {
  vi.mocked(getReaderItems).mockRejectedValueOnce(new Error("offline"));
  render(<BillModalDetails billId={1876} contractId={7} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the breakdown");
  await userEvent.click(screen.getByRole("button", { name: "Retry breakdown" }));
  expect(await screen.findByText(line.display_text)).toBeVisible();
});

it("renders compact civic vote rows with tallies, source links, and overflow count", async () => {
  const votes = [
    { id: 1, bill: 1876, congress: 119, chamber: "house", session_number: 2, roll_number: 314, vote_date: "2026-09-16", result: "Passed", yeas: 401, nays: 14, question: "On Motion to Suspend the Rules and Pass", source_url: "https://clerk.house.gov/Votes/2026314" },
    { id: 2, bill: 1876, congress: 119, chamber: "senate", session_number: 2, roll_number: 90, vote_date: "2026-09-10", result: "Failed", yeas: 42, nays: 55, question: "On Cloture" },
    { id: 3, bill: 1876, congress: 119, chamber: "house", session_number: 2, roll_number: 300, vote_date: "2026-09-01", result: "Passed", yeas: 220, nays: 205 },
    { id: 4, bill: 1876, congress: 119, chamber: "house", session_number: 2, roll_number: 299, vote_date: "2026-08-30", result: "Passed", yeas: 218, nays: 207 },
  ];
  vi.mocked(getVotes).mockResolvedValue({ count: 4, next: null, previous: null, results: votes });
  render(<BillModalDetails billId={1876} />);
  expect(await screen.findByRole("heading", { name: "Voting record" })).toBeVisible();
  expect(screen.getByText("On Motion to Suspend the Rules and Pass")).toBeVisible();
  expect(screen.getByRole("img", { name: "401 Yea, 14 Nay" })).toBeVisible();
  expect(screen.getByRole("link", { name: "Official source" })).toHaveAttribute("href", "https://clerk.house.gov/Votes/2026314");
  expect(screen.getByRole("link", { name: "See all 4 roll-call votes" })).toHaveAttribute("href", "/bills/1876?tab=votes");
  expect(screen.queryByText(/Roll call 299/)).not.toBeInTheDocument();
});
