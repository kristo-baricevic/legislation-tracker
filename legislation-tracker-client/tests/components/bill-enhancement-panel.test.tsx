import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { announceTrackingChange, beginSessionTransition, endSessionTransition } from "@/lib/personalized-scope";
import { beforeEach, describe, expect, it, vi } from "vitest";

import BillEnhancementPanel from "@/app/bills/[id]/bill-enhancement-panel";
import DashboardBillReader from "@/app/components/DashboardBillReader";
import { AiGlossaryProvider, BillAnalysisBoundary, useAiGlossary } from "@/app/bills/[id]/ai-glossary-context";

function ActiveReader() {
  const { enhancement } = useAiGlossary();
  return <p>Active reader: {enhancement?.id ?? "none"}</p>;
}
function ReaderReadiness() {
  const { analysisPending, enhancement } = useAiGlossary();
  return <p>{analysisPending ? "Analysis pending" : enhancement ? "Enhanced analysis ready" : "Original analysis ready"}</p>;
}
import {
  ApiError,
  createBillEnhancement,
  retryBillEnhancement,
  getBillEnhancement,
  getBillEnhancements,
  getBillEnhancementEstimate,
  getLatestBillEnhancement,
  getPublicBillReader,
  getPublicCapabilities,
  getSession,
  type BillEnhancement,
} from "@/lib/api";

vi.mock("next/link", () => ({
  default: ({ children, href, ...props }: React.AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href} {...props}>{children}</a>
  ),
}));

vi.mock("@/lib/api", () => {
  class MockApiError extends Error {
    readonly status: number;

    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  }

  return {
    ApiError: MockApiError,
    createBillEnhancement: vi.fn(),
    getBillEnhancement: vi.fn(),
    getBillEnhancements: vi.fn(),
    getBillEnhancementEstimate: vi.fn(),
    getLatestBillEnhancement: vi.fn(),
    getPublicBillReader: vi.fn().mockResolvedValue(null),
    getPublicCapabilities: vi.fn(),
    getSession: vi.fn(),
    retryBillEnhancement: vi.fn(),
  };
});

const estimate = {
  feature_available: true,
  can_enhance: true,
  unavailable_reason: null,
  credential_revision: 2,
  provider: "openai",
  requested_model: "gpt-5.6-luna",
  reasoning_effort: "none",
  prompt_version: "1.0",
  output_schema_version: "1.1",
  source_packet_version: "1.0",
  source_fingerprint: "a".repeat(64),
  request_fingerprint: "b".repeat(64),
  serialized_request_bytes: 1200,
  estimated_input_tokens: 600,
  max_output_tokens: 4000,
  max_output_includes_reasoning: true,
  truncated: false,
  coverage_notice: null,
  source_description: "document_chunk",
  matching_enhancement: null,
};

function enhancementPayload(
  overrides: Partial<BillEnhancement> = {},
): BillEnhancement {
  return {
    id: 9,
    bill_id: 10,
    status: "succeeded" as const,
    provider: "openai",
    requested_model: "gpt-5.6-luna",
    reasoning_effort: "none",
    prompt_version: "1.0",
    output_schema_version: "1.1",
    source_packet_version: "1.0",
    source_fingerprint: estimate.source_fingerprint,
    request_fingerprint: estimate.request_fingerprint,
    truncated: false,
    coverage_notice: null,
    disclaimer: "AI-generated legal information for review, not legal advice.",
    usage: { input_tokens: 100, output_tokens: 20, total_tokens: 120 },
    created_at: "2026-08-21T00:00:00Z",
    updated_at: "2026-08-21T00:01:00Z",
    completed_at: "2026-08-21T00:01:00Z",
    latest_attempt: null,
    result: {
      schema_version: "1.1",
      overview: [],
      key_impacts: [],
      obligations: [],
      funding_and_timing: [],
      uncertain_language: [],
    },
    attempts: [],
    poll_after_seconds: null,
    stale: false,
    ...overrides,
  };
}

function unresolvedReader() {
  return enhancementPayload({status: "outcome_unknown", output_schema_version: "1.4", result: null,
  latest_attempt: {id: 12, sequence: 1, status: "outcome_unknown", retry_allowed: false,
    failure_category: "outcome_unknown", credential_revision: 2, estimated_input_tokens: 600,
    usage: {input_tokens: null, output_tokens: null, total_tokens: null}, resolved_model: null,
    started_at: null, completed_at: null, created_at: "2026-11-24T12:00:00Z"}});
}

describe("BillEnhancementPanel", () => {
  it("does not show the current attempt's checkpoint when arriving mid-run", async () => {
    const checkpoint = enhancementPayload({published_attempt_id: 12, result_completeness: "partial"});
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({
      status: "running", latest_attempt: {...unresolvedReader().latest_attempt!, status: "running"},
      active_reader: checkpoint, result: null,
    }));
    vi.mocked(getSession).mockResolvedValue({authenticated: true, user: {email: "reader@example.com"}});
    render(<AiGlossaryProvider><ActiveReader/><BillEnhancementPanel billId={10} jurisdiction="federal"/></AiGlossaryProvider>);
    expect(await screen.findByRole("button", {name: "Enhancing…"})).toBeDisabled();
    expect(screen.getByText("Active reader: none")).toBeVisible();
    expect(screen.getByRole("button", {name: "Enhanced"})).toBeDisabled();
  });
  it.each([false, true])("keeps the initial reading version until the final poll (previous publication: %s)", async (hasPublication) => {
    vi.useFakeTimers();
    try {
      const reader = (id: number, text: string) => enhancementPayload({
        id, result: {schema_version: "1.1", overview: [{text, source_refs: [], cited_sources: []}],
          key_impacts: [], obligations: [], funding_and_timing: [], uncertain_language: []},
      });
      function ReadingText() {
        const { enhancement } = useAiGlossary();
        const result = enhancement?.result;
        return <p>{result?.schema_version === "1.1" ? result.overview[0]?.text : "Original bill text"}</p>;
      }
      const prior = hasPublication ? reader(8, "Previous publication") : null;
      const baseline = hasPublication ? "Previous publication" : "Original bill text";
      const running = enhancementPayload({status: "running", result: null, poll_after_seconds: 1});
      vi.mocked(getSession).mockResolvedValue({authenticated: true, user: {email: "reader@example.com"}});
      vi.mocked(getLatestBillEnhancement).mockResolvedValue({...running, active_reader: prior});
      vi.mocked(getBillEnhancement)
        .mockResolvedValueOnce({...running, active_reader: reader(9, "Work in progress")})
        .mockResolvedValueOnce({...running, active_reader: null})
        .mockResolvedValueOnce(reader(9, "Finished publication"));
      render(<AiGlossaryProvider><ReadingText/><BillEnhancementPanel billId={10} jurisdiction="federal"/></AiGlossaryProvider>);
      await act(async () => {});
      expect(screen.getByText(baseline)).toBeVisible();
      for (let i = 0; i < 2; i++) {
        await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
        expect(screen.queryByText("Work in progress")).toBeNull();
        expect(screen.getByText(baseline)).toBeVisible();
        expect(screen.getByRole("button", {name: "Enhancing…"})).toBeDisabled();
      }
      await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
      expect(screen.getByText("Finished publication")).toBeVisible();
    } finally { vi.useRealTimers(); }
  });
  it("keeps the mounted reader and selected mode when following interests change", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload());
    render(<AiGlossaryProvider><BillAnalysisBoundary><ActiveReader /></BillAnalysisBoundary><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    const reader = await screen.findByText("Active reader: 9");
    const requests = vi.mocked(getLatestBillEnhancement).mock.calls.length;
    for (const mode of ["Enhanced", "Original"]) {
      await userEvent.click(screen.getByRole("button", { name: mode }));
      // Pause any accidental account reload to expose even a transient placeholder.
      vi.mocked(getSession).mockReturnValue(new Promise(() => {}));
      await act(async () => announceTrackingChange());
      expect(reader.isConnected).toBe(true);
      await waitFor(() => expect(screen.queryByRole("status", { name: "Loading bill analysis" })).not.toBeInTheDocument());
      expect(screen.getByRole("button", { name: mode })).toHaveAttribute("aria-pressed", "true");
      expect(getLatestBillEnhancement).toHaveBeenCalledTimes(requests);
    }
    act(() => { beginSessionTransition(); });
    expect(reader.isConnected).toBe(false);
    expect(await screen.findByRole("status", { name: "Loading bill analysis" })).toBeVisible();
    act(() => { endSessionTransition(null); });
  });
  it("does not expose original analysis while the initial saved-reader lookup is unresolved", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    let resolve!: (value: BillEnhancement | null) => void;
    vi.mocked(getLatestBillEnhancement).mockReturnValue(new Promise(done => { resolve = done; }));
    render(<AiGlossaryProvider><ReaderReadiness /><BillAnalysisBoundary><ActiveReader /></BillAnalysisBoundary><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    expect(screen.getByText("Analysis pending")).toBeVisible();
    expect(await screen.findByRole("status", { name: "Loading bill analysis" })).toBeVisible();
    expect(screen.queryByText("Active reader: none")).not.toBeInTheDocument();
    await screen.findByRole("button", { name: "Loading AI status…" });
    expect(screen.queryByText("Original analysis ready")).not.toBeInTheDocument();
    await act(async () => resolve(enhancementPayload()));
    expect(await screen.findByText("Enhanced analysis ready")).toBeVisible();
    expect(screen.getByText("Active reader: 9")).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("status", { name: "Loading bill analysis" })).not.toBeInTheDocument());
    expect(screen.queryByText("Original analysis ready")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Original" }));
    expect(screen.getByText("Active reader: none")).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("status", { name: "Loading bill analysis" })).not.toBeInTheDocument());
  });

  it.each(["empty", "failure", "anonymous", "disabled"])("reveals the original after %s instead of leaving a loading placeholder", async reason => {
    vi.mocked(getSession).mockResolvedValue(reason === "anonymous" ? null : { authenticated: true, user: { email: "reader@example.com" } });
    if (reason === "disabled") vi.mocked(getPublicCapabilities).mockResolvedValue({ llm_enhancements: false });
    if (reason === "failure") vi.mocked(getLatestBillEnhancement).mockRejectedValue(new Error("Network failed"));
    render(<AiGlossaryProvider><ReaderReadiness /><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    expect(screen.getByText("Analysis pending")).toBeVisible();
    expect(await screen.findByText("Original analysis ready")).toBeVisible();
  });
  it("opens a shared result found during preparation without paid confirmation", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    const shared = enhancementPayload({ shared: true });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({ ...estimate, can_enhance: false, unavailable_reason: "shared_enhancement_available", matching_enhancement: shared });
    vi.mocked(getBillEnhancement).mockResolvedValue(shared);
    render(<AiGlossaryProvider><BillEnhancementPanel billId={10} jurisdiction="federal" /><ActiveReader /></AiGlossaryProvider>);
    await userEvent.click(await screen.findByRole("button", { name: "Enhance" }));
    expect(await screen.findByText("Active reader: 9")).toBeVisible();
    expect(screen.queryByRole("dialog", { name: /Confirm AI/ })).not.toBeInTheDocument();
    expect(createBillEnhancement).not.toHaveBeenCalled();
  });
  it("offers a scoped retry alongside a full rerun for a partial publication", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    const base = enhancementPayload();
    const partial = enhancementPayload({ result_completeness: "partial", has_unfinished_parts: true, unfinished_part_count: 3, latest_attempt: { ...base.latest_attempt!, retry_allowed: true } });
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(partial);
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({ ...estimate, unfinished_part_count: 1, matching_enhancement: { ...partial, unfinished_part_count: 1 } });
    render(<AiGlossaryProvider><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    const retry = await screen.findByRole("button", { name: "Retry unfinished parts" });
    await userEvent.hover(retry);
    expect(screen.getByRole("tooltip")).toHaveTextContent("3 unfinished parts");
    await userEvent.click(retry);
    expect(getBillEnhancementEstimate).toHaveBeenCalledWith(10);
    expect(screen.getByRole("button", { name: "Re-run enhancement" })).toBeInTheDocument();
    expect(retryBillEnhancement).not.toHaveBeenCalled();
    expect(await screen.findByRole("dialog", {name: "Retry unfinished parts?"})).toBeVisible();
    expect(within(screen.getByRole("dialog")).getByText("1 unfinished part")).toBeVisible();
    vi.mocked(retryBillEnhancement).mockResolvedValue(enhancementPayload({status:"pending", active_reader:partial}));
    await userEvent.click(screen.getByRole("button", {name:"Confirm retry"}));
    expect(retryBillEnhancement).toHaveBeenCalledWith(10, 9, expect.objectContaining({request_fingerprint:estimate.request_fingerprint}));
    expect(createBillEnhancement).not.toHaveBeenCalled();
  });
  it.each([0, undefined])("does not offer unfinished retry without confirmed work (%s)", async (unfinished_part_count) => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    const base = enhancementPayload();
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({
      result_completeness: "partial", has_unfinished_parts: true, unfinished_part_count, latest_attempt: { ...base.latest_attempt!, retry_allowed: true },
    }));
    render(<AiGlossaryProvider><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    await screen.findByRole("button", { name: "Enhanced" });
    expect(screen.queryByRole("button", { name: "Retry unfinished parts" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Re-run enhancement" }));
    expect(getBillEnhancementEstimate).toHaveBeenCalledWith(10, true);
    expect(retryBillEnhancement).not.toHaveBeenCalled();
  });
  it("does not offer an older job’s unfinished retry when the displayed reader is complete", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({
      result_completeness: "partial", unfinished_part_count: 2, has_unfinished_parts: true,
      latest_attempt: { ...unresolvedReader().latest_attempt!, status: "succeeded", retry_allowed: true },
      active_reader: enhancementPayload({ id: 12, result_completeness: "complete", unfinished_part_count: 0 }),
    }));
    render(<AiGlossaryProvider><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    expect(await screen.findByRole("button", { name: "Re-run enhancement" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Retry unfinished parts" })).not.toBeInTheDocument();
  });
  it("withdraws a scoped retry if the fresh estimate has no outstanding work", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    const base = enhancementPayload();
    const partial = enhancementPayload({ result_completeness: "partial", has_unfinished_parts: true, unfinished_part_count: 3, latest_attempt: { ...base.latest_attempt!, retry_allowed: true } });
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(partial);
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({ ...estimate, unfinished_part_count: 0, matching_enhancement: { ...partial, unfinished_part_count: 0 } });
    render(<AiGlossaryProvider><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    await userEvent.click(await screen.findByRole("button", { name: "Retry unfinished parts" }));
    expect(screen.queryByRole("button", { name: "Retry unfinished parts" })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(createBillEnhancement).not.toHaveBeenCalled();
    expect(retryBillEnhancement).not.toHaveBeenCalled();
  });
  it("requires a fresh estimate and confirmation to re-run a published enhancement", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload());
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({ ...estimate, rerun_after: 9 });
    const active_reader = enhancementPayload();
    vi.mocked(createBillEnhancement).mockResolvedValue(enhancementPayload({ status: "pending", active_reader, poll_after_seconds: 1 }));
    vi.mocked(getBillEnhancement).mockResolvedValue(enhancementPayload({ status: "running", active_reader }));
    render(<AiGlossaryProvider><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    const rerun = await screen.findByRole("button", { name: "Re-run enhancement" });
    await userEvent.click(screen.getByRole("button", { name: "Original" }));
    expect(screen.getByRole("button", { name: "Original" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: "Enhanced" }));
    expect(screen.getByRole("button", { name: "Enhanced" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(rerun);
    expect(getBillEnhancementEstimate).toHaveBeenCalledWith(10, true);
    expect(createBillEnhancement).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole("button", { name: "Confirm and enhance" }));
    expect(createBillEnhancement).toHaveBeenCalledWith(10, expect.objectContaining({ rerun_after: 9 }));
    expect(await screen.findByRole("button", { name: "Queued…" })).toBeDisabled();
    expect(await screen.findByRole("button", { name: "Enhancing…" }, { timeout: 3000 })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Enhanced" })).toBeVisible();
  });
  it.each([false, true])("shows metadata only for superusers: %s", async (is_superuser) => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com", is_superuser } });
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload());
    render(<AiGlossaryProvider><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    expect(await screen.findByRole("button", { name: "Enhanced" })).toBeVisible();
    if (is_superuser) expect(screen.getByText("Enhancement history")).toBeVisible();
    else expect(screen.queryByText("Enhancement history")).not.toBeInTheDocument();
  });
  it("loads saved status without waiting for or building a paid-request estimate", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockReturnValue(new Promise(() => {}));
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload());
    render(<AiGlossaryProvider><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    expect(await screen.findByRole("button", { name: "Enhanced" })).toBeVisible();
    expect(getBillEnhancementEstimate).not.toHaveBeenCalled();
  });
  it("keeps only the primary control at the top and metadata below the bill", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: true, email: "reader@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({ stale: true, source_compatible: true }));
    render(<AiGlossaryProvider><div id="reading-controls" data-testid="top-controls" /><p>Bill content</p><BillEnhancementPanel billId={10} jurisdiction="federal" controlsTargetId="reading-controls" /></AiGlossaryProvider>);
    const top = screen.getByTestId("top-controls");
    expect(await within(top).findByRole("button", { name: "Enhanced" })).toBeVisible();
    expect(within(top).queryByText(/older bill source/)).not.toBeInTheDocument();
    expect(within(top).getByRole("button", { name: "Enhance current version" })).toBeVisible();
    const summary = screen.getByText("Enhancement history");
    const metadata = summary.closest("details")!;
    expect(metadata.open).toBe(false);
    await userEvent.click(summary);
    expect(within(metadata).getByText(/older bill source/)).toBeVisible();
    expect(within(metadata).queryByRole("button", { name: "Enhance current version" })).not.toBeInTheDocument();
  });

  it("keeps the reading switch beside Enhance before the first success", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    render(<AiGlossaryProvider><div id="reading-controls" data-testid="top-controls" /><BillEnhancementPanel billId={10} jurisdiction="federal" controlsTargetId="reading-controls" /></AiGlossaryProvider>);
    const top = screen.getByTestId("top-controls");
    await userEvent.click(await within(top).findByRole("button", { name: "Enhance" }));
    expect(within(top).getByRole("button", { name: "Original" })).toHaveAttribute("aria-pressed", "true");
    expect(within(top).getByRole("button", { name: "Enhanced" })).toBeDisabled();
    const dialog = await screen.findByRole("dialog", { name: "Confirm enhancement" });
    expect(dialog.tagName).toBe("DIALOG");
    expect(top).not.toContainElement(dialog);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(dialog).not.toBeInTheDocument();
    expect(createBillEnhancement).not.toHaveBeenCalled();
  });
  it("dashboard preview and cancel are read-only; only confirmation starts a request", async () => {
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(createBillEnhancement).mockResolvedValue(enhancementPayload({status: "pending"}));
    const bill = { id: 10, bill_number: "HR 1", title: "Example bill", jurisdiction: "federal", session: 119,
      status: "introduced", sponsor_name: null, last_action_at: null, introduced_at: null, topics: [], card_summary: "Original brief." };
    render(<DashboardBillReader bill={bill}>{(summary, action) => <article>{summary}{action}</article>}</DashboardBillReader>);
    expect(screen.getByText("Original brief.")).toBeVisible();
    expect(getBillEnhancementEstimate).not.toHaveBeenCalled();
    const open = () => userEvent.click(screen.getByRole("button", {name: "Enhance"}));
    await open();
    expect(await screen.findByRole("dialog")).toHaveTextContent("Example bill");
    await userEvent.click(screen.getByRole("button", {name: "Cancel"}));
    expect(createBillEnhancement).not.toHaveBeenCalled();
    await open();
    await userEvent.click(await screen.findByRole("button", {name: "Confirm and enhance"}));
    expect(await screen.findByRole("button", {name: "Queued"})).toBeDisabled();
    expect(createBillEnhancement).toHaveBeenCalledTimes(1);
  });
  it("keeps card and modal data on the original publication while the status is running", async () => {
    vi.useFakeTimers();
    try {
      const bill = { id: 10, bill_number: "HR 1", title: "Example", jurisdiction: "federal", session: 119,
        status: "introduced", sponsor_name: null, last_action_at: null, introduced_at: null, topics: [],
        card_summary: "Original summary", enhancement_id: 9, enhancement_status: "running" as const };
      const published = enhancementPayload({result: {schema_version: "1.1",
        overview: [{text: "New summary", source_refs: [], cited_sources: []}], key_impacts: [],
        obligations: [], funding_and_timing: [], uncertain_language: []}});
      vi.mocked(getBillEnhancement)
        .mockResolvedValueOnce(enhancementPayload({status: "running", result: null, active_reader: published, poll_after_seconds: 2}))
        .mockResolvedValueOnce(published);
      render(<DashboardBillReader bill={bill}>{(summary, button, _, modalBill) =>
        <article>{summary}{button}<output>{modalBill.enhancement_status}</output></article>}</DashboardBillReader>);
      await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
      expect(screen.getByText("Original summary")).toBeVisible();
      expect(screen.getByText("running")).toBeVisible();
      expect(screen.getByRole("button", {name: "Enhancing"})).toBeDisabled();
      await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
      expect(screen.getByText("New summary")).toBeVisible();
      expect(screen.getByText("succeeded")).toBeVisible();
    } finally { vi.useRealTimers(); }
  });
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getPublicCapabilities).mockResolvedValue({ llm_enhancements: true });
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(null);
    vi.mocked(getBillEnhancements).mockResolvedValue({
      count: 0,
      next: null,
      previous: null,
      results: [],
    });
  });

  it("shows the shared enhanced reader to visitors without loading private attempts", async () => {
    vi.mocked(getSession).mockResolvedValue(null);
    vi.mocked(getPublicBillReader).mockResolvedValueOnce(enhancementPayload({shared: true}));
    render(<AiGlossaryProvider><ReaderReadiness /><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    expect(await screen.findByText("Enhanced analysis ready")).toBeVisible();
    expect(getPublicBillReader).toHaveBeenCalledWith(10);
    expect(getLatestBillEnhancement).not.toHaveBeenCalled();
    expect(getBillEnhancementEstimate).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", {name: "Re-run enhancement"})).toBeNull();
  });

  it("offers login without calling private endpoints for an anonymous reader", async () => {
    vi.mocked(getSession).mockResolvedValue(null);
    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);

    expect(await screen.findByRole("link", { name: "Enhance" })).toHaveAttribute(
      "href",
      "/login",
    );
    expect(getBillEnhancementEstimate).not.toHaveBeenCalled();
  });

  it("does not advertise authentication or key setup for an anonymous state bill", async () => {
    vi.mocked(getSession).mockResolvedValue(null);

    render(<BillEnhancementPanel billId={10} jurisdiction="california" />);

    expect(await screen.findByText(/available only for federal bills/i)).toBeVisible();
    expect(screen.queryByRole("link", { name: /log in/i })).not.toBeInTheDocument();
    expect(getBillEnhancementEstimate).not.toHaveBeenCalled();
    expect(getLatestBillEnhancement).not.toHaveBeenCalled();
    expect(getBillEnhancements).not.toHaveBeenCalled();
  });

  it("omits the panel for an anonymous reader when the deployment disables it", async () => {
    vi.mocked(getSession).mockResolvedValue(null);
    vi.mocked(getPublicCapabilities).mockResolvedValue({ llm_enhancements: false });

    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);

    await waitFor(() => expect(getPublicCapabilities).toHaveBeenCalledTimes(1));
    expect(screen.queryByText("AI enhancement")).not.toBeInTheDocument();
    expect(getBillEnhancementEstimate).not.toHaveBeenCalled();
    expect(getLatestBillEnhancement).not.toHaveBeenCalled();
  });

  it("requires a cost confirmation containing the complete request estimate", async () => {
    const user = userEvent.setup();
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(createBillEnhancement).mockResolvedValue({
      id: 9,
      bill_id: 10,
      status: "pending",
      provider: "openai",
      requested_model: "gpt-5.6-luna",
      reasoning_effort: "none",
      prompt_version: "1.0",
      output_schema_version: "1.1",
      source_packet_version: "1.0",
      source_fingerprint: estimate.source_fingerprint,
      request_fingerprint: estimate.request_fingerprint,
      truncated: false,
      coverage_notice: null,
      disclaimer: "AI-generated legal information for review, not legal advice.",
      usage: { input_tokens: null, output_tokens: null, total_tokens: null },
      created_at: "2026-08-21T00:00:00Z",
      updated_at: "2026-08-21T00:00:00Z",
      completed_at: null,
      latest_attempt: null,
      result: null,
      attempts: [],
      poll_after_seconds: 2,
      stale: false,
    });

    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
    await user.click(await screen.findByRole("button", { name: "Enhance" }));

    const dialog = await screen.findByRole("dialog", { name: "Confirm enhancement" });
    expect(within(dialog).getByText("4,000 maximum output tokens")).toBeVisible();
    expect(within(dialog).getByText("600 estimated input tokens")).toBeVisible();
    expect(dialog).toHaveTextContent("4,000 maximum output tokens");
    expect(dialog).toHaveTextContent(/provider may charge your account/i);
    expect(dialog).toHaveTextContent(/one additional citation-repair request/i);
    await user.click(await screen.findByRole("button", { name: "Confirm and enhance" }));

    await waitFor(() =>
      expect(createBillEnhancement).toHaveBeenCalledWith(10, {
        source_fingerprint: estimate.source_fingerprint,
        request_fingerprint: estimate.request_fingerprint,
        credential_revision: 2,
      }),
    );
  });

  it("describes full-text analysis when there are no pre-indexed items", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({
      ...estimate, claim_review_batches: 2, reader_coverage: null,
    });
    render(<BillEnhancementPanel billId={460} jurisdiction="federal" />);
    await userEvent.click(await screen.findByRole("button", { name: "Enhance" }));
    const dialog = await screen.findByRole("dialog", { name: "Confirm enhancement" });
    expect(dialog).toHaveTextContent("Review the bill text in 2 batches.");
    expect(dialog).not.toHaveTextContent("0 of 0");
  });

  it("shows token limits and the external-definition exception alongside the model", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({
      ...estimate, estimated_input_tokens: 3082962,
      aggregate_budget: { maximum_calls: 41, maximum_input: 3082962, maximum_output: 869000 },
      reader_coverage: { total_count: 135, selected_count: 129, unavailable_count: 6, batch_count: 24,
        unavailable: Array.from({ length: 6 }, (_, i) => ({target_id: String(i), reason: "external_definition"})) },
    });
    render(<BillEnhancementPanel billId={460} jurisdiction="federal" />);
    await userEvent.click(await screen.findByRole("button", { name: "Enhance" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Confirm enhancement" }));
    expect(dialog.getByText(/The bill refers to other laws for 6 definitions/)).toBeVisible();
    expect(dialog.getByText("3,082,962 estimated input tokens")).toBeVisible();
    expect(dialog.getByText("869,000 maximum output tokens")).toBeVisible();
    expect(dialog.getByText(/openai · gpt-5.6-luna/)).toBeVisible();
  });

  it("shows the full glossary coverage and aggregate budget before any paid request", async () => {
    const user = userEvent.setup();
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({
      ...estimate,
      estimated_input_tokens: 123000,
      aggregate_budget: { maximum_calls: 8, maximum_input: 123000, maximum_output: 32000 },
      glossary_coverage: { eligible_definitions: 24, batch_count: 6 },
    });
    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
    await user.click(await screen.findByRole("button", { name: "Enhance" }));
    const dialog = await screen.findByRole("dialog", { name: "Confirm enhancement" });
    expect(dialog).toHaveTextContent("All 24 eligible definitions in 6 glossary batches");
    expect(dialog).toHaveTextContent("123,000 estimated input tokens");
    expect(dialog).toHaveTextContent("32,000 maximum output tokens");
    expect(dialog).toHaveTextContent("Up to 8 calls");
    expect(createBillEnhancement).not.toHaveBeenCalled();
  });

  it("refreshes a stale confirmation before allowing another paid request", async () => {
    const user = userEvent.setup();
    const refreshedEstimate = {
      ...estimate,
      credential_revision: 3,
      source_fingerprint: "c".repeat(64),
      request_fingerprint: "d".repeat(64),
      estimated_input_tokens: 700,
    };
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate)
      .mockResolvedValueOnce(estimate)
      .mockResolvedValue(refreshedEstimate);
    vi.mocked(createBillEnhancement).mockRejectedValueOnce(
      new ApiError("preflight_changed", 409),
    );

    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
    await user.click(await screen.findByRole("button", { name: "Enhance" }));
    await user.click(await screen.findByRole("button", { name: "Confirm and enhance" }));

    await waitFor(() => expect(getBillEnhancementEstimate).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("dialog", { name: "Confirm enhancement" })).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(/review the refreshed estimate/i);

    await user.click(screen.getByRole("button", { name: "Enhance" }));
    const refreshedDialog = await screen.findByRole("dialog", { name: "Confirm enhancement" });
    expect(refreshedDialog).toHaveTextContent("700 estimated input tokens");
    expect(refreshedDialog).not.toHaveTextContent("Credential revision");
  });

  it("renders server-owned citations as cited sources, never verified evidence", async () => {
    const consoleError = vi.spyOn(console, "error");
    const user = userEvent.setup();
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: true, email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(getLatestBillEnhancement).mockResolvedValue({
      id: 9,
      bill_id: 10,
      status: "succeeded",
      provider: "openai",
      requested_model: "gpt-5.6-luna",
      reasoning_effort: "none",
      prompt_version: "1.0",
      output_schema_version: "1.1",
      source_packet_version: "1.0",
      source_fingerprint: estimate.source_fingerprint,
      request_fingerprint: estimate.request_fingerprint,
      truncated: false,
      coverage_notice: null,
      disclaimer: "AI-generated legal information for review, not legal advice.",
      usage: { input_tokens: 100, output_tokens: 20, total_tokens: 120 },
      created_at: "2026-08-21T00:00:00Z",
      updated_at: "2026-08-21T00:00:00Z",
      completed_at: "2026-08-21T00:01:00Z",
      latest_attempt: null,
      result: {
        schema_version: "1.1",
        overview: [{
          text: "The bill requires a report.",
          source_refs: ["src_0001"],
          cited_sources: [{
            source_ref: "src_0001",
            label: "Cited source",
            quoted_text: "The Secretary shall publish a report.",
            section_label: "Introduced",
            start_char: 7,
            end_char: 44,
          }, {
            source_ref: "src_0001",
            label: "Cited source",
            quoted_text: "The report is due within 90 days.",
            section_label: "Introduced",
            start_char: 45,
            end_char: 78,
          }],
        }],
        key_impacts: [],
        obligations: [],
        funding_and_timing: [],
        uncertain_language: [],
      },
      attempts: [],
      poll_after_seconds: null,
      stale: false,
    });

    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);

    expect(await screen.findByText("The bill requires a report.")).not.toBeVisible();
    await user.click(screen.getByText("Enhancement history"));
    await user.click(screen.getByText("View saved analysis"));
    expect(screen.getByText("The bill requires a report.")).toBeVisible();
    expect(screen.getByText("The Secretary shall publish a report.")).not.toBeVisible();
    await user.click(screen.getByText("Read bill text"));
    expect(screen.getAllByText("Cited source")).toHaveLength(2);
    expect(screen.getByText("The report is due within 90 days.")).toBeVisible();
    expect(screen.getByText("The Secretary shall publish a report.")).toBeVisible();
    expect(screen.queryByText(/verified evidence/i)).not.toBeInTheDocument();
    expect(consoleError).not.toHaveBeenCalled();
    consoleError.mockRestore();
  });

  it("does not carry a failed bill's retry action onto a bill with no attempts", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
    const failed = unresolvedReader();
    failed.status = "failed";
    failed.latest_attempt = { ...failed.latest_attempt!, status: "failed", failure_category: "invalid_output", retry_allowed: true };
    let resolveLookup!: (value: null) => void;
    const pendingLookup = new Promise<null>(resolve => { resolveLookup = resolve; });
    vi.mocked(getLatestBillEnhancement).mockImplementation(id => id === 10 ? Promise.resolve(failed) : pendingLookup);
    const { rerender } = render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
    expect(await screen.findByRole("button", { name: "Retry AI enhancement" })).toBeEnabled();
    rerender(<BillEnhancementPanel billId={11} jurisdiction="federal" />);
    await waitFor(() => expect(getLatestBillEnhancement).toHaveBeenCalledWith(11));
    expect(screen.queryByRole("button", { name: /retry/i })).not.toBeInTheDocument();
    await act(async () => resolveLookup(null));
    expect(await screen.findByRole("button", { name: "Enhance" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /retry/i })).not.toBeInTheDocument();
  });

  it("requires confirmation to continue paused work without showing a failure", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: false, email: "person@example.com" } });
    const paused = enhancementPayload({ status: "paused", result: null });
    paused.latest_attempt = { ...paused.latest_attempt!, status: "paused", retry_allowed: true };
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({...estimate, request_fingerprint: "c".repeat(64), matching_enhancement: paused});
    vi.mocked(retryBillEnhancement).mockResolvedValue(paused);
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(paused);
    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
    await userEvent.click(await screen.findByRole("button", { name: "Continue" }));
    expect(await screen.findByRole("dialog", { name: "Confirm enhancement" })).toBeVisible();
    expect(retryBillEnhancement).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", {name: "Confirm and enhance"}));
    expect(retryBillEnhancement).toHaveBeenCalledWith(10, paused.id, expect.objectContaining({request_fingerprint: "c".repeat(64)}));
    expect(createBillEnhancement).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps saved failures out of the page and available only in attempt history", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: true, email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    const attempt = {
      id: 12, sequence: 1, status: "failed" as const, credential_revision: 2,
      estimated_input_tokens: 600, usage: { input_tokens: 100, output_tokens: 20, total_tokens: 120 },
      resolved_model: "gpt-5.6-luna", failure_category: "invalid_output", retry_allowed: true,
      failure_detail: { code: "citation_quote_not_found", message: "A cited quote does not exactly match its source text.", path: "/glossary/0/source_quotes/0/quote", stage: "glossary_batch" as const, batch_index: 2 },
      started_at: null, completed_at: null, created_at: "2026-08-21T00:00:00Z",
    };
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({ status: "failed", result: null, latest_attempt: attempt, attempts: [attempt] }));
    render(<><div id="failure-controls" data-testid="failure-controls" /><BillEnhancementPanel billId={10} jurisdiction="federal" controlsTargetId="failure-controls" /></>);
    const controls = screen.getByTestId("failure-controls");
    await within(controls).findByRole("button", { name: "Retry AI enhancement" });
    expect(within(controls).queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText("The request ended as failed.")).not.toBeInTheDocument();
    expect(screen.queryByText(attempt.failure_detail.message)).not.toBeInTheDocument();
    await userEvent.click(within(controls).getByRole("button", { name: "Retry AI enhancement" }));
    const dialog = await screen.findByRole("dialog", { name: "Confirm enhancement" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(createBillEnhancement).not.toHaveBeenCalled();
    await userEvent.click(screen.getByText("Enhancement history"));
    await userEvent.click(screen.getByText("Attempt history"));
    expect(screen.getByText(`${attempt.failure_detail.code} · ${attempt.failure_detail.path}`)).toBeVisible();
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(null);
    vi.mocked(createBillEnhancement).mockResolvedValue(enhancementPayload({status: "failed", result: null, latest_attempt: attempt}));
    render(<><div id="live-controls" data-testid="live-controls" /><BillEnhancementPanel billId={11} jurisdiction="federal" controlsTargetId="live-controls" /></>);
    const live = within(screen.getByTestId("live-controls"));
    await userEvent.click(await live.findByRole("button", { name: "Enhance" }));
    await userEvent.click(await screen.findByRole("button", { name: "Confirm and enhance" }));
    expect(await live.findByRole("alert")).toHaveTextContent(/^Enhancement failed\.$/);
    expect(live.getByRole("alert")).not.toHaveTextContent(attempt.failure_detail.message);
  });

  it("keeps every funding item visible while requirements and technical details expand on demand", async () => {
    const user = userEvent.setup();
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: true, email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({
      coverage_notice: "Only selected provisions were analyzed.",
      result: {
        schema_version: "1.1",
        overview: [{ text: "Helps students finish college.", source_refs: ["src_0001"], cited_sources: [] }],
        key_impacts: [],
        funding_and_timing: Array.from({ length: 16 }, (_, index) => ({
          kind: "funding" as const,
          text: `$${index + 1} million for student program ${index + 1}.`,
          source_refs: ["src_0001"], cited_sources: [],
        })),
        obligations: [{ actor: "Grant recipients", modality: "prohibited", action: "charge application fees.", conditions: null, source_refs: ["src_0001"], cited_sources: [] }],
        uncertain_language: [],
      },
    }));
    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
    expect(await screen.findByText("Helps students finish college.")).not.toBeVisible();
    await user.click(screen.getByText("Enhancement history"));
    await user.click(screen.getByText("View saved analysis"));
    expect(screen.getByText("Helps students finish college.")).toBeVisible();
    expect(screen.getByText("Only selected provisions were analyzed.")).toBeVisible();
    for (let index = 1; index <= 16; index++) {
      expect(screen.getByText(`$${index} million for student program ${index}.`)).toBeVisible();
    }
    expect(screen.getByText(/must not charge application fees/)).not.toBeVisible();
    await user.click(screen.getByText("Requirements and conditions (1)"));
    expect(screen.getByText(/must not charge application fees/)).toBeVisible();
    expect(screen.getByText(/provider-reported usage/)).not.toBeVisible();
    await user.click(screen.getByText("Generation details"));
    expect(screen.getByText(/provider-reported usage/)).toBeVisible();
    expect(createBillEnhancement).not.toHaveBeenCalled();
  });

  it("keeps a stale success readable and offers the current request identity", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: true, email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(getLatestBillEnhancement).mockResolvedValue({
      id: 12,
      bill_id: 10,
      status: "succeeded",
      provider: "openai",
      requested_model: "old-model",
      reasoning_effort: "none",
      prompt_version: "1.0",
      output_schema_version: "1.1",
      source_packet_version: "1.0",
      source_fingerprint: "c".repeat(64),
      request_fingerprint: "d".repeat(64),
      truncated: false,
      coverage_notice: null,
      disclaimer: "AI-generated legal information.",
      usage: { input_tokens: 100, output_tokens: 10, total_tokens: 110 },
      created_at: "2026-08-20T00:00:00Z",
      updated_at: "2026-08-20T00:01:00Z",
      completed_at: "2026-08-20T00:01:00Z",
      latest_attempt: null,
      result: {
        schema_version: "1.1",
        overview: [],
        key_impacts: [],
        obligations: [],
        funding_and_timing: [],
        uncertain_language: [],
      },
      attempts: [],
      poll_after_seconds: null,
      stale: true,
    });

    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);

    await userEvent.click(await screen.findByText("Enhancement history"));
    expect(await screen.findByText(/older bill source or execution version/i)).toBeVisible();
    expect(screen.getByRole("button", { name: "Enhance" })).toBeVisible();
  });

  it("retries polling after a transient detail failure and then renders success", async () => {
    vi.useFakeTimers();
    try {
      vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: true, email: "person@example.com" } });
      vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
      vi.mocked(getLatestBillEnhancement).mockResolvedValue(
        enhancementPayload({
          status: "pending",
          completed_at: null,
          result: null,
          usage: { input_tokens: null, output_tokens: null, total_tokens: null },
          poll_after_seconds: 1,
        }),
      );
      vi.mocked(getBillEnhancement)
        .mockRejectedValueOnce(new ApiError("temporary failure", 503))
        .mockResolvedValueOnce(
          enhancementPayload({
            result: {
              schema_version: "1.1",
              overview: [{
                text: "Recovered after a transient polling failure.",
                source_refs: ["src_0001"],
                cited_sources: [],
              }],
              key_impacts: [],
              obligations: [],
              funding_and_timing: [],
              uncertain_language: [],
            },
          }),
        );

      render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });
      expect(getBillEnhancement).toHaveBeenCalledTimes(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });

      expect(getBillEnhancement).toHaveBeenCalledTimes(2);
      expect(screen.getByText("Recovered after a transient polling failure.")).not.toBeVisible();
      act(() => screen.getByText("Enhancement history").click());
      act(() => screen.getByText("View saved analysis").click());
      expect(screen.getByText("Recovered after a transient polling failure.")).toBeVisible();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows queued until the worker actually starts the enhancement", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({ status: "pending", result: null, poll_after_seconds: 30 }));
    render(<><div id="queue-controls" /><BillEnhancementPanel billId={10} jurisdiction="federal" controlsTargetId="queue-controls" /></>);
    expect(await screen.findByRole("button", { name: "Queued…" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Enhancing…" })).not.toBeInTheDocument();
  });

  it.each(["reload", "poll"])("explains a blocked reader retry on %s", async path => {
    vi.useFakeTimers();
    try {
      vi.mocked(getSession).mockResolvedValue({authenticated: true, user: {email: "reader@example.com"}});
      const blocked = unresolvedReader();
      vi.mocked(getLatestBillEnhancement).mockResolvedValue(path === "reload" ? blocked :
        enhancementPayload({status: "running", result: null, poll_after_seconds: 1}));
      vi.mocked(getBillEnhancement).mockResolvedValue(blocked);
      render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
      await act(async () => {});
      if (path === "poll") {
        expect(screen.getByRole("button", {name: "Enhancing…"})).toBeDisabled();
        await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
      }
      expect(screen.getByRole("status")).toHaveTextContent(/may have been charged.*reconciled before retrying/i);
      expect(screen.getByRole("button", {name: "Check current model estimate"})).toBeEnabled();
      expect(getBillEnhancementEstimate).not.toHaveBeenCalled();
      expect(retryBillEnhancement).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

  it.each([["anthropic", "claude-haiku-5-5"], ["openai", "another-model"]])(
    "prepares a separately confirmed request after switching to %s/%s", async (provider, model) => {
      const user = userEvent.setup();
      const blocked = unresolvedReader();
      const readerEstimate = {...estimate, output_schema_version: blocked.output_schema_version};
      vi.mocked(getSession).mockResolvedValue({authenticated: true, user: {email: "reader@example.com"}});
      vi.mocked(getLatestBillEnhancement).mockResolvedValue(blocked);
      vi.mocked(getBillEnhancementEstimate)
        .mockResolvedValueOnce({...readerEstimate, can_enhance: false, credential_revision: 3,
          unavailable_reason: "reconciliation_required", matching_enhancement: blocked})
        .mockResolvedValueOnce({...readerEstimate, provider, requested_model: model, request_fingerprint: "c".repeat(64)});
      vi.mocked(createBillEnhancement).mockResolvedValue(enhancementPayload({id: 20, provider,
        requested_model: model, status: "pending", result: null}));
      render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
      const check = await screen.findByRole("button", {name: "Check current model estimate"});
      await user.click(check);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
      expect(screen.getByRole("status")).toHaveTextContent("may have been charged");
      await user.click(check);
      const dialog = await screen.findByRole("dialog", {name: "Confirm enhancement"});
      expect(dialog).toHaveTextContent(model);
      expect(createBillEnhancement).not.toHaveBeenCalled();
      await user.click(within(dialog).getByRole("button", {name: "Confirm and enhance"}));
      expect(createBillEnhancement).toHaveBeenCalledWith(10, expect.objectContaining({request_fingerprint: "c".repeat(64)}));
      expect(retryBillEnhancement).not.toHaveBeenCalled();
    }
  );

  it("leaves Enhancing state when polling returns a failed validation and offers an explicit retry", async () => {
    vi.useFakeTimers();
    try {
      vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "person@example.com" } });
      vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
      vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({ status: "running", result: null, poll_after_seconds: 1 }));
      vi.mocked(getBillEnhancement).mockResolvedValue(enhancementPayload({ status: "failed", result: null,
        latest_attempt: {
          id: 12, sequence: 1, status: "failed", credential_revision: 2,
          estimated_input_tokens: 600, usage: { input_tokens: 100, output_tokens: 20, total_tokens: 120 },
          resolved_model: "gpt-6-luna", failure_category: "invalid_output", retry_allowed: true,
          failure_detail: { code: "citation_quote_not_found", message: "The cited quote does not match.", path: "/explanations/0" },
          started_at: null, completed_at: null, created_at: "2026-10-20T00:00:00Z",
        },
      }));
      render(<><div id="poll-controls" data-testid="poll-controls" /><BillEnhancementPanel billId={10} jurisdiction="federal" controlsTargetId="poll-controls" /></>);
      await act(async () => { await Promise.resolve(); await Promise.resolve(); });
      expect(screen.getByRole("button", { name: "Enhancing…" })).toBeDisabled();
      await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
      expect(screen.queryByRole("button", { name: "Enhancing…" })).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Retry AI enhancement" })).toBeEnabled();
      expect(within(screen.getByTestId("poll-controls")).getByRole("alert")).toHaveTextContent("Enhancement failed");
      expect(screen.queryByText("The cited quote does not match.")).not.toBeInTheDocument();
      expect(createBillEnhancement).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

  it("loads logical enhancement history and opens an older result", async () => {
    const user = userEvent.setup();
    const olderSummary = enhancementPayload({
      id: 4,
      requested_model: "older-model",
      created_at: "2026-08-19T00:00:00Z",
      result: undefined,
    });
    const olderDetail = enhancementPayload({
      id: 4,
      requested_model: "older-model",
      created_at: "2026-08-19T00:00:00Z",
      result: {
        schema_version: "1.1",
        overview: [{
          text: "An older source-specific result remains readable.",
          source_refs: ["src_0001"],
          cited_sources: [],
        }],
        key_impacts: [],
        obligations: [],
        funding_and_timing: [],
        uncertain_language: [],
      },
    });
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: true, email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload());
    vi.mocked(getBillEnhancements).mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [enhancementPayload(), olderSummary],
    });
    vi.mocked(getBillEnhancement).mockResolvedValue(olderDetail);

    render(<AiGlossaryProvider><ActiveReader /><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);

    expect(await screen.findByText("Enhancement history")).toBeVisible();
    expect(await screen.findByText("Active reader: 9")).toBeVisible();
    await user.click(screen.getByText("Enhancement history"));
    await user.click(screen.getByRole("button", { name: /view enhancement from Aug 19, 2026/i }));
    expect(await screen.findByText("Active reader: 4")).toBeVisible();
    expect(getBillEnhancement).toHaveBeenCalledWith(10, 4);
    expect(screen.getByText(/Viewing #4/i)).toBeVisible();

    await user.click(screen.getAllByRole("button", { name: /return to latest/i })[0]);
    expect(await screen.findByText("Active reader: 9")).toBeVisible();
  });

  it("switches active enhancement to a claims-1 history item and shows a compact notice for invalid rows", async () => {
    const user = userEvent.setup();
    const latestRow = enhancementPayload({
      id: 22,
      created_at: "2026-12-07T12:00:00Z",
      output_schema_version: "1.4",
      result_completeness: "complete",
    });
    const claimRow = enhancementPayload({
      id: 21,
      created_at: "2026-12-06T12:00:00Z",
      output_schema_version: "1.4",
      result_completeness: "partial",
      result: undefined,
    });
    const invalidRow = enhancementPayload({
      id: 20,
      created_at: "2026-11-10T12:00:00Z",
      output_schema_version: "1.4",
      result_completeness: "none",
      result: undefined,
    });
    const claimDetail = enhancementPayload({
      ...claimRow,
      source_compatible: true,
      result: {
        schema_version: "1.4",
        claim_contract: "claims-1",
        identity: { document_id: 1, document_content_hash: "d", contract_id: 2, contract_hash: "c" },
        summary: [{ text: "Expands timber credits.", cited_sources: [] }],
        explanations: [],
        coverage_gaps: [{ cited_sources: [] }],
        source_review: {
          reviewed_sources: ["src_0001"],
          policy_changes: [{ title: "Timber tax credit", text: "Builders can claim $85 per metric ton.", cited_sources: [] }],
          financial_items: [{ label: "Tax credit", amount_display: "$85", text: "$85 per metric ton stored.", fiscal_years: [], cited_sources: [] }],
          additional_changes: [],
        },
      },
    });
    const invalidDetail = enhancementPayload({ ...invalidRow, result: null });
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { is_superuser: true, email: "person@example.com" } });
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(latestRow);
    vi.mocked(getBillEnhancements).mockResolvedValue({
      count: 3,
      next: null,
      previous: null,
      results: [latestRow, claimRow, invalidRow],
    });
    vi.mocked(getBillEnhancement)
      .mockResolvedValueOnce(claimDetail)
      .mockResolvedValueOnce(invalidDetail);

    render(<AiGlossaryProvider><ActiveReader /><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    expect(await screen.findByText("Active reader: 22")).toBeVisible();
    await user.click(await screen.findByText("Enhancement history"));

    await user.click(screen.getByRole("button", { name: /view enhancement from Dec 6, 2026/i }));
    expect(await screen.findByText("Active reader: 21")).toBeVisible();
    expect(screen.queryByRole("region", { name: /selected historical analysis/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /view enhancement from Nov 10, 2026/i }));
    expect(await screen.findByText(/did not pass current validation checks/i)).toBeVisible();
    expect(screen.getByText("Active reader: 21")).toBeVisible();
  });

  it("uses the compatible successful reader even when the latest generation failed", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue(estimate);
    vi.mocked(getLatestBillEnhancement).mockResolvedValue(enhancementPayload({
      id: 12, status: "failed", result: null, active_reader: enhancementPayload({ id: 9, source_compatible: true }),
    }));
    render(<AiGlossaryProvider><ActiveReader /><BillEnhancementPanel billId={10} jurisdiction="federal" /></AiGlossaryProvider>);
    expect(await screen.findByText("Active reader: 9")).toBeVisible();
  });

  it("explains missing bill text without incorrectly sending the user to key settings", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({
      feature_available: true,
      can_enhance: false,
      unavailable_reason: "source_unavailable",
      credential_revision: 2,
      requested_model: "gpt-5.6-luna",
    });

    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
    await userEvent.click(await screen.findByRole("button", { name: "Enhance" }));
    expect(await screen.findByText(/no stored bill text/i)).toBeVisible();
    expect(screen.queryByRole("link", { name: "Settings" })).not.toBeInTheDocument();
  });

  it("explains that state bills are outside the federal-first scope", async () => {
    vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "person@example.com" } });
    vi.mocked(getBillEnhancementEstimate).mockResolvedValue({
      feature_available: true,
      can_enhance: false,
      unavailable_reason: "unsupported_jurisdiction",
      credential_revision: 2,
      requested_model: "gpt-5.6-luna",
    });

    render(<BillEnhancementPanel billId={10} jurisdiction="federal" />);
    await userEvent.click(await screen.findByRole("button", { name: "Enhance" }));
    expect(await screen.findByText(/available only for federal bills/i)).toBeVisible();
    expect(screen.queryByRole("link", { name: "Settings" })).not.toBeInTheDocument();
  });
});
