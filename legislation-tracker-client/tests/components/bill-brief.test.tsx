import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { BillBrief } from "@/app/bills/[id]/bill-brief";
import { getContractEvidence, getDefinitionItems, getOfficialSummary, getReaderItems, getTimelineItems } from "@/lib/api";
import type { BillDetailSummary } from "@/lib/api";
import type { BillContractSummary, LegalNlpLineItem, LegalNlpDefinitionItem } from "@/lib/contracts";
import hr7583Definitions from "../fixtures/hr7583-definitions.json";

vi.mock("@/lib/api", () => ({
  getApiBase: () => "http://localhost:8000",
  getContractEvidence: vi.fn(),
  getDefinitionItems: vi.fn(),
  getOfficialSummary: vi.fn(),
  getReaderItems: vi.fn(),
  getTimelineItems: vi.fn(),
}));

const contract: BillContractSummary = {
  id: 12,
  schema_version: "2.1-legal-nlp",
  contract_hash: "hash",
  computed_at: "2026-09-01T00:00:00Z",
  document: 4,
  document_version_label: "Introduced",
  coverage_note: "The breakdown contains every provision recognized by the supported rules.",
  orientation: { purpose_clause: "Creates a rural hospital grant program.", purpose_line_item_id: "line-1" },
  reader_stats: { line_item_count: 61, financial_item_count: 4, timeline_item_count: 2, definition_item_count: 1, section_group_count: 3 },
};

const bill: BillDetailSummary = {
  id: 7,
  jurisdiction: "federal",
  session: 119,
  bill_number: "HR 7",
  title: "Rural Health Act",
  status: "Introduced",
  sponsor_name: null,
  introduced_at: null,
  last_action_at: null,
  topics: [{ topic_id: 1, name: "Health", slug: "health", confidence_score: null }],
  summary_preview: "Rural Health Act\n\nCreates grants for rural hospitals.",
  summary_has_more: true,
  summary_source: "crs",
  summary_action_date: "2026-08-20",
  summary_version_code: "Introduced in House",
  summary_last_updated_at: "2026-08-21T00:00:00Z",
  processing_status: "complete",
  sponsor: null,
  source_api_id: null,
  documents: [{ id: 4, version_label: "Introduced", source_order: 1, is_active_version: true, content_type: "text/plain", file_size_bytes: 10, source_url: null, downloaded_at: null, download_url: "/download/", text_url: "/text/" }],
  congress_gov_url: "https://www.congress.gov/bill/119th-congress/house-bill/7",
  latest_contract: contract,
  created_at: "2026-09-01T00:00:00Z",
  updated_at: "2026-09-01T00:00:00Z",
};

function line(number: number): LegalNlpLineItem {
  const section = number <= 25 ? 1 : number <= 50 ? 2 : 3;
  return {
    id: `line-${number}`,
    source_id: `requirement-${number}`,
    section_id: `section-${section}`,
    section_path: [{ level: "section", label: `Sec. ${section}`, heading: `Part ${section}` }],
    kind: "requirement",
    display_text: `Requires action ${number}.`,
    actor: "the Secretary",
    action: `take action ${number}`,
    effect: null,
    exact_financial_count: 0,
    exact_financial_preview: [],
    timeline_count: 0,
    timeline_preview: [],
    definition_count: 0,
  };
}

describe("BillBrief", () => {
  it("groups consecutive provisions under one heading without orphan annotations after pagination", async () => {
    vi.mocked(getReaderItems).mockResolvedValue({ count: 3, next: null, previous: null, results: [line(1), line(2), line(3)], section_supplements: [] });
    const { container } = render(<BillBrief bill={bill} contractSummary={contract} onShowAllFinancial={() => undefined} />);
    await screen.findByText("Requires action 3.");
    expect(screen.getAllByRole("heading", { name: "Part 1" })).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Analysis coverage" }).closest("h3")).toHaveTextContent("What this bill does");
    expect(screen.getByRole("navigation", { name: "Bill provision pages" }).querySelectorAll("button")).toHaveLength(2);
    for (const citation of screen.getAllByRole("button", { name: "Read bill text" })) {
      expect(citation.closest("p")).toHaveTextContent(/Requires action/);
    }
    expect(container.querySelector("ol")).toBeNull();
    expect(screen.queryByText("Details")).not.toBeInTheDocument();
  });
  it("does not publish a partial glossary count when a later page fails", async () => {
    const user = userEvent.setup();
    const terms = hr7583Definitions as LegalNlpDefinitionItem[];
    let fail = true;
    vi.mocked(getDefinitionItems).mockImplementation(async (_id, params) => {
      if (params?.page === 2 && fail) throw new Error("offline");
      return {count: 33, next: params?.page === 1 ? "?page=2" : null, previous: null,
        results: params?.page === 1 ? terms.slice(0, 25) : terms.slice(25)};
    });
    render(<BillBrief bill={bill} contractSummary={{...contract, reader_stats: {...contract.reader_stats!, definition_item_count: 33}}} onShowAllFinancial={() => undefined}/>);
    await user.click(screen.getByRole("button", {name: "Key terms"}));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load key terms");
    expect(screen.queryAllByRole("term")).toHaveLength(0);
    fail = false;
    await user.click(screen.getByRole("button", {name: "Retry key terms"}));
    expect(await screen.findByRole("button", {name: "Key terms (21)"})).toBeVisible();
    expect(screen.getAllByRole("term")).toHaveLength(21);
  });
  it("loads all H.R. 7583 glossary pages before counting distinct meanings", async () => {
    const user = userEvent.setup();
    const terms = hr7583Definitions as LegalNlpDefinitionItem[];
    vi.mocked(getDefinitionItems).mockImplementation(async (_id, params) => ({
      count: 33, next: params?.page === 1 ? "?page=2" : null, previous: null,
      results: params?.page === 1 ? terms.slice(0, 25) : terms.slice(25),
    }));
    render(<BillBrief bill={bill} contractSummary={{...contract, reader_stats: {...contract.reader_stats!, definition_item_count: 33}}} onShowAllFinancial={() => undefined}/>);
    await user.click(screen.getByRole("button", {name: "Key terms"}));
    expect(await screen.findByRole("button", {name: "Key terms (21)"})).toBeVisible();
    expect(screen.getAllByRole("term")).toHaveLength(21);
    expect(screen.getAllByText("Commission", {exact: true})).toHaveLength(1);
    expect(screen.getAllByText("worker", {exact: true})).toHaveLength(2);
    expect(screen.getByText("A federal contract worth more than $500,000 to buy property or services, including construction.")).toBeVisible();
  });
  it("omits reference-only terms and counts only useful explanations", async () => {
    const records = [
      { id: "defined", source_id: "defined", section_id: "sec-3", section_label: "Sec. 3", section_path: [{ level: "section" as const, label: "Sec. 3", heading: "Definitions" }],
        term: "Secretary", definition: "the Secretary of Education", definition_type: "means" as const, display_text: "Secretary means the Secretary of Education." },
      { id: "external", source_id: "external", section_id: "sec-3", section_label: "Sec. 3", section_path: [{ level: "section" as const, label: "Sec. 3", heading: "Definitions" }],
        term: "Tribal College or University", definition: "the meaning given the term in section 316(b)(3) of the Higher Education Act of 1965", definition_type: "means" as const, display_text: "Tribal College or University has the meaning given in another law." },
    ];
    vi.mocked(getDefinitionItems).mockResolvedValue({ count: 2, next: null, previous: null, results: records });
    render(<BillBrief bill={bill} contractSummary={contract} onShowAllFinancial={() => undefined} />);
    await userEvent.click(screen.getByRole("button", { name: "Key terms" }));
    expect(await screen.findByRole("button", { name: "Key terms (1)" })).toBeVisible();
    expect(screen.getByText("Secretary", { exact: true })).toBeVisible();
    expect(screen.queryByText("Tribal College or University")).not.toBeInTheDocument();
    expect(screen.queryByText(/Defined in another law/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Used in:/)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "View legal definition" }));
    expect(screen.getByText(/Used in: Sec. 3: Definitions/)).toBeVisible();
  });

  it("shows linked and unlinked definitions in the complete key terms list", async () => {
    const user = userEvent.setup();
    const terms = Array.from({ length: 12 }, (_, index) => ({
      id: `definition-${index + 1}`, source_id: `definition-${index + 1}`,
      section_id: "section-1", section_label: "Sec. 1", section_path: [],
      display_text: `Term ${index + 1} means its stated definition.`,
      term: `Term ${index + 1}`, definition: "Its stated definition.", definition_type: "means" as const,
    }));
    vi.mocked(getDefinitionItems).mockImplementation(async (_id, params) => {
      const results = params?.unlinked ? terms.slice(0, 2) : terms;
      return { count: results.length, next: null, previous: null, results };
    });
    render(<BillBrief bill={bill} contractSummary={{ ...contract, reader_stats: { ...contract.reader_stats!, definition_item_count: 12 } }} onShowAllFinancial={() => undefined} />);
    await user.click(screen.getByRole("button", { name: "Key terms" }));
    expect(await screen.findAllByRole("term")).toHaveLength(12);
    expect(screen.getByText("Term 12", { exact: true })).toBeVisible();
    expect(screen.getByRole("button", {name: "Key terms (12)"})).toBeVisible();
    expect(screen.getAllByText("Its stated definition.")[0]).toBeVisible();
    expect(screen.queryByText("Its stated definition", { exact: true })).not.toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "View legal definition" })[0]);
    expect(screen.getAllByText("Its stated definition")[0]).toBeVisible();
  });

  it("keeps saved Original reader briefs free of endnotes even when a source ID is present", () => {
    const brief = { summary: "Rural hospitals could apply for grants.", money: "The bill sets aside grant funding.", source_id: "line-1" };
    render(<BillBrief bill={bill} contractSummary={{ ...contract, reader_brief: brief }} onShowAllFinancial={() => undefined} />);
    expect(screen.getByText(brief.summary).textContent).toBe(brief.summary);
    expect(screen.getByText(brief.money).textContent).toBe(brief.money);
  });
  it("shows a plain non-AI synopsis when there is no official summary", () => {
    render(<BillBrief bill={{...bill, summary_preview: null, summary_source: "", summary_has_more: false}} contractSummary={contract} onShowAllFinancial={() => undefined} />);
    expect(screen.getByText("Creates a rural hospital grant program.")).toBeVisible();
    expect(screen.queryByText(/Rule-based synopsis/)).not.toBeInTheDocument();
    expect(screen.getByRole("heading", {name:"Summary"}).closest("section")!.querySelector("sup, button")).toBeNull();
  });
  it("keeps omitted-definition coverage available even when no key terms remain", async () => {
    const notice = "Some definitions are too long to display; read their full wording in the bill text.";
    render(<BillBrief bill={bill} contractSummary={{ ...contract, coverage_note: notice, reader_stats: { ...contract.reader_stats!, definition_item_count: 0 } }} onShowAllFinancial={() => undefined} />);
    expect(screen.queryByText(notice)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Analysis coverage" })).not.toHaveTextContent(/\[\d+\]/);
    await userEvent.click(screen.getByRole("button", { name: "Analysis coverage" }));
    expect(screen.getByText(notice)).toBeVisible();
    expect(screen.queryByRole("link", { name: "Read full bill text" })).not.toBeInTheDocument();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getContractEvidence).mockResolvedValue({ count: 0, next: null, previous: null, results: [] });
    vi.mocked(getReaderItems).mockResolvedValue({ count: 0, next: null, previous: null, results: [], section_supplements: [] });
    vi.mocked(getDefinitionItems).mockResolvedValue({ count: 0, next: null, previous: null, results: [] });
    vi.mocked(getTimelineItems).mockResolvedValue({ count: 0, next: null, previous: null, results: [] });
  });

  it("orients with attributed preview and fetches the complete CRS summary only on request", async () => {
    const user = userEvent.setup();
    vi.mocked(getOfficialSummary).mockResolvedValue({ summary: "Rural Health Act\n\nCreates grants for rural hospitals.\n\nRequires annual reports.", summary_source: "crs", summary_action_date: "2026-08-20", summary_version_code: "Introduced in House", summary_last_updated_at: "2026-08-21T00:00:00Z" });
    render(<BillBrief bill={bill} contractSummary={contract} onShowAllFinancial={() => undefined} />);

    expect(screen.getByRole("heading", { name: "Summary" })).toBeVisible();
    expect(screen.getByText(/Official CRS summary/)).toBeVisible();
    expect(screen.getByText("Creates grants for rural hospitals.")).toBeVisible();
    expect(screen.queryByText("Requires annual reports.")).not.toBeInTheDocument();
    expect(getOfficialSummary).not.toHaveBeenCalled();
    expect(screen.queryByRole("link", { name: "View on Congress.gov" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Read full official summary" }));
    expect(await screen.findByText("Requires annual reports.", { exact: false })).toBeVisible();
    expect(getOfficialSummary).toHaveBeenCalledWith(7);
    expect(screen.queryByText(/recognized line items/i)).not.toBeInTheDocument();
  });

  it("provides a useful reader overview and links each topic to all matching bills", () => {
    const noSummary = { ...bill, summary_preview: null, summary_has_more: false, summary_source: null };
    const { rerender } = render(<BillBrief bill={noSummary} contractSummary={contract} onShowAllFinancial={() => undefined} />);
    expect(screen.getByText("Creates a rural hospital grant program.")).toBeVisible();
    expect(screen.getByLabelText("Topics")).toBeVisible();
    expect(screen.getByRole("link", { name: "Health" })).toHaveAttribute("href", "/bills?topic_id=1");
    expect(screen.queryByText(/health-care programs, coverage, funding, or administration/i)).not.toBeInTheDocument();
    expect(screen.queryByText("No official CRS summary is available yet.")).not.toBeInTheDocument();
    expect(screen.queryByText(/recognized line items/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Extraction coverage/i)).not.toBeInTheDocument();

    rerender(<BillBrief bill={{ ...noSummary, summary_preview: "Source description", summary_source: "source_metadata" }} contractSummary={contract} onShowAllFinancial={() => undefined} />);
    expect(screen.getByText(/Congress\.gov source description/)).toBeVisible();
    expect(screen.queryByText(/Official CRS summary/)).not.toBeInTheDocument();

    rerender(<BillBrief bill={{ ...noSummary, summary_preview: "Previously stored summary" }} contractSummary={contract} onShowAllFinancial={() => undefined} />);
    expect(screen.getByText(/Previously stored bill summary/)).toBeVisible();
    expect(screen.getByText("Previously stored summary")).toBeVisible();
  });

  it("shows readable provisions immediately without duplicate actor and action fields", async () => {
    const malformed = {
      ...line(1),
      display_text: "Requires Allowable cost adjustments.--The Secretary to -(A) <<NOTE: Hawaii.",
      actor: "Allowable cost adjustments.--The Secretary",
      action: "-(A) <<NOTE: Hawaii",
    };
    vi.mocked(getReaderItems).mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [malformed, { ...line(2), effect: "Only rural hospitals qualify." }],
      section_supplements: [],
    });

    render(<BillBrief bill={bill} contractSummary={contract} onShowAllFinancial={() => undefined} />);

    expect(await screen.findByText("Requires action 2.")).toBeVisible();
    expect(screen.queryByText("Who")).not.toBeInTheDocument();
    expect(screen.queryByText("Action")).not.toBeInTheDocument();
    expect(screen.getByText("Only rural hospitals qualify.")).toBeVisible();
    expect(screen.queryByText(/Hawaii/)).not.toBeInTheDocument();
  });

  it("paginates source-ordered reader items and keeps earlier pages when a later page fails", async () => {
    const user = userEvent.setup();
    vi.mocked(getReaderItems)
      .mockResolvedValueOnce({ count: 13, next: "page-2", previous: null, results: Array.from({ length: 6 }, (_, index) => line(index + 1)), section_supplements: [] })
      .mockRejectedValueOnce(new Error("page unavailable"))
      .mockResolvedValueOnce({ count: 13, next: "page-3", previous: "page-1", results: Array.from({ length: 6 }, (_, index) => line(index + 7)), section_supplements: [] })
      .mockResolvedValueOnce({ count: 13, next: null, previous: "page-2", results: [line(13)], section_supplements: [] });

    render(<BillBrief bill={bill} contractSummary={contract} onShowAllFinancial={() => undefined} />);
    expect(await screen.findByText("Requires action 6.")).toBeVisible();
    expect(screen.queryByText("Requires action 7.")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the bill breakdown");
    expect(screen.getByText("Requires action 1.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Retry bill provisions" }));
    expect(await screen.findByText("Requires action 12.")).toBeVisible();
    expect(screen.queryByText("Requires action 1.")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Requires action 13.")).toBeVisible();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    await waitFor(() => expect(getReaderItems).toHaveBeenLastCalledWith(12, { page: 3, pageSize: 6, grouped: true }));
  });

  it("opens scoped money, timeline, and definition details for one provision", async () => {
    const user = userEvent.setup();
    const onShowAllFinancial = vi.fn();
    const financialPreview = Array.from({ length: 3 }, (_, index) => ({
      id: `financial-${index + 1}`,
      display_text: `Appropriates $${index + 1},000.`,
      financial_action: "appropriation" as const,
      direction: "increase" as const,
      amount: `${index + 1}000.00`,
      amount_type: "specified" as const,
      currency: "USD" as const,
      fiscal_years: [2027],
    }));
    const timelinePreview = Array.from({ length: 3 }, (_, index) => ({
      id: `timeline-${index + 1}`,
      display_text: `Deadline ${index + 1}.`,
      timeline_type: "relative" as const,
      date: null,
      relative_value: index + 1,
      relative_unit: "days" as const,
      trigger: "enactment",
    }));
    vi.mocked(getReaderItems).mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [{
        ...line(1),
        exact_financial_count: 4,
        exact_financial_preview: financialPreview,
        timeline_count: 4,
        timeline_preview: timelinePreview,
        definition_count: 1,
      }],
      section_supplements: [],
    });
    vi.mocked(getTimelineItems).mockResolvedValue({
      count: 4,
      next: null,
      previous: null,
      results: Array.from({ length: 4 }, (_, index) => ({
        ...timelinePreview[Math.min(index, 2)],
        id: `timeline-${index + 1}`,
        display_text: `Deadline ${index + 1}.`,
        source_id: `timeline-${index + 1}`,
        section_id: "section-1",
        section_label: "Sec. 1",
        section_path: line(1).section_path,
      })),
    });
    vi.mocked(getDefinitionItems).mockResolvedValue({
      count: 1,
      next: null,
      previous: null,
      results: [{
        id: "definition-1",
        source_id: "definition-1",
        section_id: "section-1",
        section_label: "Sec. 1",
        section_path: line(1).section_path,
        display_text: "Defines rural hospital.",
        term: "rural hospital",
        definition: "a hospital in a rural area",
        definition_type: "means",
      }],
    });

    render(
      <BillBrief
        bill={bill}
        contractSummary={contract}
        onShowAllFinancial={onShowAllFinancial}
      />,
    );
    await screen.findByText("Requires action 1.");

    expect(screen.queryByText("Money in this exact provision · 4")).not.toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Read bill text" })[0]);

    await user.click(screen.getByRole("button", { name: "Show all 4 money items" }));
    expect(onShowAllFinancial).toHaveBeenCalledWith("line-1");

    await user.click(screen.getByRole("button", { name: "Show all 4 deadlines" }));
    expect(await screen.findByText("Deadline 4.")).toBeVisible();
    expect(getTimelineItems).toHaveBeenCalledWith(12, {
      page: 1,
      pageSize: 25,
      lineItemId: "line-1",
    });

    await user.click(screen.getByRole("button", { name: "View 1 linked term" }));
    expect(await screen.findByText("A hospital in a rural area.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "View legal definition" }));
    expect(screen.getByText("a hospital in a rural area")).toBeVisible();
    expect(getDefinitionItems).toHaveBeenCalledWith(12, {
      page: 1,
      pageSize: 25,
      lineItemId: "line-1",
    });
  });
});
