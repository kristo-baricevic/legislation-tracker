import React from "react";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import BillDeckModal from "@/app/components/BillDeckModal";
import ProfileProvider from "@/app/components/ProfileProvider";

vi.mock("next/navigation", () => ({ usePathname: () => "/bills", useSearchParams: () => new URLSearchParams() }));
const bill = { id: 463, jurisdiction: "federal", session: 119, bill_number: "HR 9300", title: "Postsecondary Student Success Act of 2026", status: "introduced", sponsor_name: "", introduced_at: null, last_action_at: null, topics: [] };
const synopsis = "This bill aims to support participation, retention, and completion activities for high-need students.";
const document = { id: 511, version_label: "Introduced in House", source_order: 1, is_active_version: true, content_type: "application/xml", file_size_bytes: 22755, source_url: null, downloaded_at: "2026-09-01", download_url: "/api/documents/511/download/", text_url: "/api/documents/511/text/" };
const detail = { ...bill, summary_preview: null, summary_has_more: false, summary_action_date: null, summary_last_updated_at: null, summary_source: "", summary_version_code: "", processing_status: "complete", sponsor: null, source_api_id: "119-hr-9300", congress_gov_url: null, documents: [document], latest_contract: { id: 4729, document: 511, document_version_label: "Introduced in House", schema_version: "2.1-legal-nlp", orientation: { purpose_clause: synopsis, purpose_line_item_id: "line-purpose-108-1" }, coverage_note: "Available text", reader_stats: {line_item_count: 1, financial_item_count: 0, timeline_item_count: 0, definition_item_count: 0, section_group_count: 1}, contract_hash: "hash", computed_at: "2026-09-01" }, created_at: "2026-09-01", updated_at: "2026-09-01" };

beforeEach(() => {
  if (!HTMLDialogElement.prototype.showModal) Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() {} });
  if (!HTMLDialogElement.prototype.close) Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value() {} });
  vi.spyOn(HTMLDialogElement.prototype, "showModal").mockImplementation(function (this: HTMLDialogElement) { this.setAttribute("open", ""); });
  vi.spyOn(HTMLDialogElement.prototype, "close").mockImplementation(function (this: HTMLDialogElement) { this.removeAttribute("open"); });
});

function show(value: unknown) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.includes("/votes/") ? { count: 0, next: null, previous: null, results: [] } : url.includes("reader-items") ? { count: 0, next: null, previous: null, results: [], section_supplements: [] } : value)));
  render(<ProfileProvider><BillDeckModal bill={bill} onClose={() => {}} /></ProfileProvider>);
}

function selectedSection() {
  return within(screen.getByRole("heading", { name: "Summary" }).closest("section")!);
}

it("opens the enhancement estimate from the bill modal and returns to the bill on cancel", async () => {
  const estimate = { can_enhance: true, provider: "test", requested_model: "test-model", source_fingerprint: "source", request_fingerprint: "request", credential_revision: 1 };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.includes("estimate") ? estimate : url.includes("/votes/") || url.includes("reader-items") ? { count: 0, results: [], section_supplements: [] } : detail)));
  render(<ProfileProvider><BillDeckModal bill={bill} onClose={() => {}} /></ProfileProvider>);
  const action = await screen.findByRole("button", { name: "Enhance" });
  await userEvent.click(action);
  const confirmation = await screen.findByRole("dialog", { name: "Confirm enhancement" });
  await userEvent.click(within(confirmation).getByRole("button", { name: "Cancel" }));
  expect(action).toBeVisible();
  expect(screen.queryByRole("dialog", { name: "Confirm enhancement" })).toBeNull();
});

it("waits for saved enhanced explanations instead of first rendering original items", async () => {
  vi.stubGlobal("fetch", vi.fn((url: string) => url.endsWith("/reader/") ? new Promise(() => {}) : Promise.resolve(Response.json(url.includes("/votes/") || url.includes("reader-items") ? { count: 0, next: null, previous: null, results: [], section_supplements: [] } : detail))));
  render(<ProfileProvider><BillDeckModal bill={{ ...bill, enhancement_id: 99, enhancement_status: "succeeded", card_summary: "Enhanced summary" }} onClose={() => {}} /></ProfileProvider>);
  await screen.findByRole("heading", { name: "Summary" });
  expect(screen.queryByText("Enhanced summary")).toBeNull();
  expect(await screen.findByRole("status", { name: "Loading explanations" })).toBeVisible();
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("reader-items"))).toBe(false);
});

it("reads the repaired summary when the card still holds the malformed preview", async () => {
  const repaired = "The agency would offer voluntary security assessments.";
  const stale = "It would also establish voluntary help, information sharing, risk \u{4e7c3}";
  const reader = { status: "succeeded", result: { schema_version: "1.4",
    identity: { contract_id: 4729, contract_hash: "hash", document_id: 511 },
    summary: [{ text: repaired }], explanations: [] } };
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(
    url.endsWith("/reader/") ? reader :
    url.includes("/votes/") || url.includes("reader-items") ? { results: [] } : detail
  )));
  render(<ProfileProvider><BillDeckModal bill={{ ...bill, enhancement_id: 100, enhancement_status: "succeeded", card_summary: stale }} onClose={() => {}} /></ProfileProvider>);
  expect(await screen.findByText(repaired)).toBeVisible();
  expect(selectedSection().queryByText(stale)).toBeNull();
});

it("shows the generated synopsis and source document when the official summary is absent", async () => {
  show(detail);
  await screen.findByRole("heading", { name: "Summary" });
  expect(selectedSection().getByText(synopsis)).toBeInTheDocument();
  expect(selectedSection().getByRole("link", { name: "Introduced in House" })).toHaveAttribute("href", "/documents/511");
  expect(screen.queryByText(/specifically linked.*unavailable/)).not.toBeInTheDocument();
  expect(screen.queryByText("No bill summary is available yet.")).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: bill.title })).toHaveAttribute("href", "/bills/463");
  expect(screen.getByRole("img", { name: /Step 1 of/ })).toBeVisible();
  expect(screen.getByRole("heading", { name: "What this bill does" })).toBeVisible();
  expect(screen.queryByRole("navigation", { name: "Bill version history" })).not.toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Open full bill page" })).toHaveAttribute("href", "/bills/463");
});

it("uses the same saved reader summary as the dashboard card", async () => {
  const card_summary = "Colleges could compete for grants to help students stay in college and graduate.";
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.includes("/votes/") || url.includes("reader-items") ? { count: 0, next: null, previous: null, results: [], section_supplements: [] } : detail)));
  render(<ProfileProvider><BillDeckModal bill={{ ...bill, card_summary }} onClose={() => {}} /></ProfileProvider>);
  await screen.findByRole("heading", { name: "Summary" });
  expect(selectedSection().getByText(card_summary)).toBeVisible();
  expect(selectedSection().queryByText(synopsis)).not.toBeInTheDocument();
});

it("does not assign the current document synopsis to a different selected version", async () => {
  show({ ...detail, documents: [document, { ...document, id: 512, version_label: "Reported in House", is_active_version: false, source_order: null }] });
  await screen.findByRole("heading", { name: "Summary" });
  expect(screen.queryByRole("button", { name: "Reported in House" })).not.toBeInTheDocument();
  expect(selectedSection().getByText(synopsis)).toBeVisible();
});

it("does not refer to a summary above when neither summary source exists", async () => {
  show({ ...detail, latest_contract: null });
  await screen.findByRole("heading", { name: "Summary" });
  expect(selectedSection().getByText("No bill summary is available yet.")).toBeInTheDocument();
  expect(screen.queryByText(/bill summary above/)).not.toBeInTheDocument();
});

it("keeps the official bill summary while using the matching document synopsis", async () => {
  show({ ...detail, summary_preview: "Official overview from an earlier version.", summary_source: "crs", summary_version_code: "00" });
  await screen.findByRole("heading", { name: "Summary" });
  expect(screen.getByText("Official overview from an earlier version.")).toBeInTheDocument();
  expect(selectedSection().queryByText(synopsis)).not.toBeInTheDocument();
  expect(screen.queryByText(/Summary version/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/Source:\s*crs/i)).not.toBeInTheDocument();
});

it("uses a source-based document summary when no extracted purpose exists", async () => {
  show({ ...detail, latest_contract: null, documents: [{ ...document, reader_summary: "This bill would provide funding for Department of Homeland Security for fiscal year 2026." }] });
  await screen.findByRole("heading", { name: "Summary" });
  expect(selectedSection().getByText(/would provide funding for Department/)).toBeVisible();
  expect(screen.queryByText("No bill summary is available yet.")).not.toBeInTheDocument();
});

it("prefers the document synopsis over a fragmentary legacy extraction", async () => {
  show({ ...detail, latest_contract: { ...detail.latest_contract, schema_version: "1.0", orientation: null, reader_stats: null, coverage_note: null, plain_summary: "SEC." }, documents: [{ ...document, reader_summary: "This bill would fund homeland security programs in fiscal year 2026." }] });
  await screen.findByRole("heading", { name: "Summary" });
  expect(selectedSection().getByText(/would fund homeland security/)).toBeVisible();
  expect(screen.queryByText("SEC.")).not.toBeInTheDocument();
});

it("keeps a supported synopsis ahead of an extractive fallback", async () => {
  show({ ...detail, documents: [{ ...document, reader_summary: "Bill text: The Secretary shall establish a program." }] });
  await screen.findByRole("heading", { name: "Summary" });
  expect(selectedSection().getByText(synopsis)).toBeVisible();
});

it("shows a source-linked fallback even before analysis is generated", async () => {
  const fallback = "Bill text: The Secretary shall publish annual reports.";
  show({ ...detail, latest_contract: null, documents: [{ ...document, reader_summary: fallback }] });
  await screen.findByRole("heading", { name: "Summary" });
  expect(selectedSection().getByText(fallback)).toBeVisible();
  expect(selectedSection().getByRole("link", { name: "Introduced in House" })).toHaveAttribute("href", "/documents/511");
  expect(screen.queryByText("No bill summary is available yet.")).not.toBeInTheDocument();
});

it("formats sponsor names with generational suffixes cleanly beside the avatar", async () => {
  show({ ...detail, sponsor: 42, sponsor_name: "Casey, Robert P., Jr. (PA-senate)", sponsor_bioguide_id: "C001070" });
  expect(await screen.findByText("Robert P. Casey, Jr.")).toBeVisible();
});

it("does not request v2.1 reader-items for legacy 2.0-legal-nlp contracts", async () => {
  show({
    ...detail,
    latest_contract: {
      ...detail.latest_contract,
      schema_version: "2.0-legal-nlp",
      orientation: null,
      reader_stats: null,
      coverage_note: null,
      plain_summary: "Legacy summary.",
    },
  });
  await screen.findByRole("heading", { name: "Summary" });
  expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("reader-items"))).toBe(false);
});
