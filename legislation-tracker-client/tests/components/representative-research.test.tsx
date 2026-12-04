import React from "react";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import RepresentativeResearch from "@/app/components/RepresentativeResearch";
import RepresentativeCardResearch from "@/app/components/RepresentativeCardResearch";

it.each(["panel", "card"])("submits research again while saved status is running: %s", async view => {
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes("csrf")) return Response.json({ csrf_token: "test" });
    if (options?.method === "POST") return Response.json({ detail: "Retry reached server" }, { status: 503 });
    return Response.json({ ...empty, status: "running" });
  }));
  if (view === "panel") render(<RepresentativeResearch representativeId={484} cardName="Example" />);
  else render(<RepresentativeCardResearch id={484} name="Example" card={{ biography: null, portrait: null, latest_bill: null, research: { period: 2026, status: "running", overview_ready: false } }} onCard={() => {}} />);
  await screen.findByText("Researching…");
  await userEvent.click(screen.getByRole("button", { name: "Researching Example" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Research Example" })).toHaveTextContent("Retry research"));
  expect(screen.getByRole("button", { name: "Research Example" })).toBeEnabled();
});

const empty = { status: "not_started", period: 2026, run: null, biography: null, portrait: null, snapshot: null };

it("preserves outside-spending years when switching funding tabs", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => Response.json(url.includes("outside-spending") ? {
    status: "available", scope: url.includes("last_ten_years") ? "last_ten_years" : "all_years", support: "20", oppose: "0", count: 0, next_cursor: null, results: [],
  } : empty)));
  render(<RepresentativeResearch representativeId={1} financeView />);
  await userEvent.click(screen.getByRole("button", { name: "Outside spending" }));
  await userEvent.selectOptions(screen.getByLabelText("Outside spending years"), "last_ten_years");
  await screen.findByText("$20.00");
  await userEvent.click(screen.getByRole("button", { name: "Donations" }));
  await userEvent.click(screen.getByRole("button", { name: "Outside spending" }));
  expect(screen.getByLabelText("Outside spending years")).toHaveValue("last_ten_years");
});

it("does not label all-years totals as last-ten-years results after a failed range change", async () => {
  let fail = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (!url.includes("outside-spending")) return Response.json(empty);
    const recent = url.includes("scope=last_ten_years");
    if (recent && fail) return Response.json({ detail: "Offline" }, { status: 503 });
    return Response.json({ status: "available", scope: recent ? "last_ten_years" : "all_years",
      support: recent ? "20" : "500", oppose: "0", count: 1, next_cursor: null,
      results: [{ id: 1, name: recent ? "Recent donor" : "Historical donor", amount: recent ? "20" : "500",
        position: "S", period: recent ? 2024 : 2014, source_url: "https://www.fec.gov/" }] });
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  await userEvent.click(screen.getByRole("button", { name: "Outside spending" }));
  await screen.findByRole("link", { name: "Historical donor" });
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Outside spending years" }), "last_ten_years");
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load spending");
  expect(screen.queryByRole("link", { name: "Historical donor" })).not.toBeInTheDocument();
  expect(screen.queryByText("$500.00")).not.toBeInTheDocument();
  fail = false;
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("link", { name: "Recent donor" })).toBeVisible();
});

it("retains the correct range's saved records when loading another page fails", async () => {
  let intersect: IntersectionObserverCallback = () => {};
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: IntersectionObserverCallback) { intersect = callback; }
    observe() {} disconnect() {}
  });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (!url.includes("outside-spending")) return Response.json(empty);
    if (url.includes("cursor=20")) return Response.json({ detail: "Offline" }, { status: 503 });
    return Response.json({ status: "available", scope: "all_years", support: "500", oppose: "0",
      count: 21, next_cursor: 20, results: [{ id: 1, name: "Saved donor", amount: "500",
        position: "S", period: 2014, source_url: "https://www.fec.gov/" }] });
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  await userEvent.click(screen.getByRole("button", { name: "Outside spending" }));
  const saved = await screen.findByRole("link", { name: "Saved donor" });
  act(() => intersect([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver));
  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load spending");
  expect(saved).toBeVisible();
  expect(screen.getByRole("combobox", { name: "Outside spending years" })).toHaveValue("all_years");
});

it("switches outside-spending years without blanking saved rows and labels mentions separately", async () => {
  let resolveRecent: ((response: Response) => void) | undefined;
  const result = (recent: boolean) => ({ status: "available", scope: recent ? "last_ten_years" : "all_years",
    start_year: recent ? 2017 : 1995, end_year: 2026, support: "0", oppose: "0", mentions: "250",
    count: 1, next_cursor: null, results: [{ id: recent ? 2 : 1, name: recent ? "Recent group" : "Saved group",
      amount: "250", position: "M", category: "electioneering", period: recent ? 2020 : 2014,
      source_url: "https://www.fec.gov/" }] });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (!url.includes("outside-spending")) return Response.json(empty);
    if (url.includes("scope=last_ten_years")) return new Promise<Response>(resolve => { resolveRecent = resolve; });
    return Response.json(result(false));
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  await userEvent.click(screen.getByRole("button", { name: "Outside spending" }));
  const saved = await screen.findByRole("link", { name: "Saved group" });
  expect(screen.getByText("Electioneering")).toBeVisible();
  expect(screen.queryByText("Opposes")).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Outside spending years" }), "last_ten_years");
  await waitFor(() => expect(resolveRecent).toBeDefined());
  expect(saved).toBeInTheDocument();
  expect(screen.queryByText(/^1995–2026$/)).not.toBeInTheDocument();
  await act(async () => resolveRecent!(Response.json(result(true))));
  expect(await screen.findByRole("link", { name: "Recent group" })).toBeVisible();
  expect(screen.queryByRole("link", { name: "Saved group" })).not.toBeInTheDocument();
  expect(screen.queryByText(/^2017–2026$/)).not.toBeInTheDocument();
});

it.each([false, true])("keeps saved spending visible while retrying gaps (permission denied: %s)", async denied => {
  let retried = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes("csrf")) return Response.json({ csrf_token: "test" });
    if (options?.method === "POST") {
      if (denied) return Response.json({ detail: "Permission denied" }, { status: 403 });
      retried = JSON.parse(String(options.body)).refresh === false;
      return Response.json({ id: "retry", status: "queued", sections: {} });
    }
    if (url.includes("outside-spending")) return Response.json({ status: retried ? "collecting" : "partial",
      failed_periods: retried ? [] : [2020], history_failed: false, support: "100", oppose: "0", count: 1,
      next_cursor: null, results: [{ id: 1, name: "Saved group", amount: "100", position: "S", period: 2026, source_url: "https://www.fec.gov/" }] });
    return Response.json(empty);
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  await userEvent.click(screen.getByRole("button", { name: "Outside spending" }));
  const saved = await screen.findByRole("link", { name: "Saved group" });
  expect(screen.queryByText(/2019–2020.*could not be collected/)).not.toBeInTheDocument();
  expect(screen.getByRole("toolbar", { name: "Outside spending controls" })).toContainElement(screen.getByRole("button", { name: "Retry missing records" }));
  await userEvent.hover(screen.getByRole("button", { name: "Retry missing records" }));
  expect(await screen.findByRole("tooltip")).toHaveTextContent("2019–2020");
  await userEvent.unhover(screen.getByRole("button", { name: "Retry missing records" }));
  await userEvent.click(screen.getByRole("button", { name: "Retry missing records" }));
  if (denied) {
    expect(await screen.findByRole("alert")).toHaveTextContent("Sign in to retry research.");
    expect(screen.getByRole("button", { name: "Retry missing records" })).toBeEnabled();
  } else {
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retry missing records" })).not.toBeInTheDocument());
  }
  expect(saved).toBeInTheDocument();
});

it.each([true, false])("shares all-years donation sizes between totals and chart (modal: %s)", async modalView => {
  const sizes = vi.fn(() => Response.json({ status: "available", total: "100", refunds: "0", results: [] }));
  vi.stubGlobal("fetch", vi.fn(async (url: string) => url.includes("by_size") ? sizes() : url.includes("contributors") ? Response.json({count: 0, results: []}) : Response.json({
    ...empty, status: "succeeded", snapshot: "published", available_periods: [2026],
  })));
  render(<RepresentativeResearch representativeId={1} initialPeriod="all" financeView modalView={modalView} />);
  expect(await screen.findByText("$100.00")).toBeVisible();
  expect(screen.getByRole("region", { name: "Donations by size" })).toBeVisible();
  expect(sizes).toHaveBeenCalledTimes(1);
});

it.each([false, true])("refreshes all-year totals after a published campaign is replaced (modal: %s)", async (modalView) => {
  let refreshed = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("by_size")) return Response.json({ status: "partial", total: refreshed ? "250" : "100", refunds: "0", results: [] });
    if (url.includes("contributors")) return Response.json({ status: "partial", count: 0, next_cursor: null, results: [] });
    return Response.json({ ...empty, status: "succeeded", snapshot: refreshed ? "new" : "old", available_periods: [2026], finance_progress: { pages_loaded: 7, official_totals: [] } });
  }));
  render(<RepresentativeResearch representativeId={1} financeView modalView={modalView} />);
  const dropdown = screen.getByRole("combobox", { name: "Reporting period" });
  await waitFor(() => expect(dropdown).toBeEnabled());
  await userEvent.selectOptions(dropdown, "all");
  expect(await screen.findByText("$100.00")).toBeVisible();
  refreshed = true;
  act(() => window.dispatchEvent(new CustomEvent("representative-research-updated", { detail: 1 })));
  expect(await screen.findByText("$250.00")).toBeVisible();
});

it("appends outside spending on scroll without removing existing rows or showing pagination", async () => {
  let intersect: IntersectionObserverCallback = () => {};
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: IntersectionObserverCallback) { intersect = callback; }
    observe() {} disconnect() {}
  });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (!url.includes("outside-spending")) return Response.json(empty);
    const next = url.includes("cursor=20");
    return Response.json({ status: "available", support: "100", oppose: "0", count: 21, next_cursor: next ? null : 20, results: [{ id: next ? 2 : 1, name: next ? "Second group" : "First group", amount: "50", position: "S", period: 2024, source_url: "https://www.fec.gov/" }] });
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  await userEvent.click(screen.getByRole("button", { name: "Outside spending" }));
  await screen.findByRole("link", { name: "First group" });
  expect(screen.queryByRole("navigation", { name: "Outside spending pages" })).not.toBeInTheDocument();
  intersect([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver);
  expect(await screen.findByRole("link", { name: "Second group" })).toBeVisible();
  expect(screen.getByRole("link", { name: "First group" })).toBeVisible();
});

it("keeps showing research in progress when the overview is ready and prevents duplicate requests during collection", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...empty, status: "running", run: { id: "run", status: "running", sections: {} }, finance_progress: { overview_ready: true, collecting: true, pages_loaded: 3, streams_completed: 1, streams_total: 7, official_totals: [] } })));
  render(<RepresentativeResearch representativeId={1} cardName="Bruce Westerman" />);
  const button = await screen.findByRole("button", { name: "Researching Bruce Westerman" });
  expect(button).toHaveTextContent("Researching…");
  expect(button).toBeDisabled();
  await userEvent.click(button);
  expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
});

it("keeps the funding layout mounted while changing reporting periods", async () => {
  let finish: (response: Response) => void = () => {};
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("contributors")) return Response.json({ status: "partial", count: 1, next_cursor: null, results: [{ id: 1, name: "Saved donor", amount: "250", source_url: "https://www.fec.gov/" }] });
    if (url.includes("period=2024")) return new Promise<Response>(resolve => { finish = resolve; });
    return Response.json({ ...empty, status: "partial", snapshot: "saved", available_periods: [2026, 2024] });
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  const donor = await screen.findByRole("link", { name: "Saved donor" });
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Reporting period" }), "2024");
  expect(donor).toBeInTheDocument();
  expect(screen.queryByRole("status", { name: "Loading funding" })).not.toBeInTheDocument();
  expect(screen.getByLabelText("Funding results")).toHaveAttribute("aria-busy", "true");
  finish(Response.json({ ...empty, period: 2024, status: "partial", snapshot: "historic", available_periods: [2026, 2024] }));
  await waitFor(() => expect(screen.getByLabelText("Funding results")).toHaveAttribute("aria-busy", "false"));
});

it("starts collection for an unsaved selected period and groups funding controls", async () => {
  let started = false;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, options?: RequestInit) => {
    if (_url.includes("csrf")) return Response.json({ csrf_token: "test" });
    if (options?.method === "POST") {
      started = JSON.parse(String(options.body)).period === 2024;
      return Response.json({ id: "historical", status: "queued", sections: {} });
    }
    return Response.json({ ...empty, status: started ? "queued" : "not_started", available_periods: [2026, 2024] });
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  const dropdown = await screen.findByRole("combobox", { name: "Reporting period" });
  await waitFor(() => expect(dropdown).not.toBeDisabled());
  expect(dropdown.closest('[aria-label="Funding controls"]')).toContainElement(screen.getByRole("button", { name: "Outside spending" }));
  await userEvent.selectOptions(dropdown, "2024");
  expect(await screen.findByText("Campaign research queued.")).toBeVisible();
  expect(dropdown).toHaveValue("2024");
});

it("keeps donations and outside spending separate on the full page", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("outside-spending")) return Response.json({ status: "available", support: "1250000", oppose: "50", count: 1, next_cursor: null, results: [{ id: 1, name: "Example Super PAC", amount: "1250000", position: "S", source_url: "https://www.fec.gov/" }] });
    if (url.includes("contributors")) return Response.json({ status: "partial", count: 1, next_cursor: null, results: [{ id: 1, name: "Donor", amount: "250", source_url: "https://www.fec.gov/" }] });
    return Response.json({ ...empty, snapshot: "saved", available_periods: [2026] });
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  expect(await screen.findByRole("link", { name: "Donor" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Refunds" })).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Outside spending" }));
  expect(await screen.findByRole("link", { name: "Example Super PAC" })).toBeVisible();
  expect(screen.getByText("Supporting")).toBeVisible();
  expect(screen.queryByRole("link", { name: "Donor" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Donations" }));
  expect(await screen.findByRole("link", { name: "Donor" })).toBeVisible();
});

it("shows donation dollars by size as a pie in the modal", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("by_size=true")) return Response.json({ status: "partial", total: "1000", results: [{ label: "Under $200", amount: "250" }, { label: "$200–$999", amount: "750" }] });
    return Response.json({ ...empty, snapshot: "saved", available_periods: [2026] });
  }));
  render(<RepresentativeResearch representativeId={1} financeView modalView />);
  expect(await screen.findByRole("img", { name: "Donation dollars by donation size" })).toBeVisible();
  expect(screen.getByText("25%")).toBeVisible();
  expect(screen.getByText("75%")).toBeVisible();
  expect(screen.queryByRole("list", { name: "Contribution records" })).not.toBeInTheDocument();
});

it("offers only saved funding periods and selects the latest available period", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json({ ...empty, available_periods: [2024, 2020] })));
  render(<RepresentativeResearch representativeId={1} financeView />);
  await waitFor(() => expect(screen.getByRole("combobox", { name: "Reporting period" })).toHaveValue("2024"));
  expect(screen.getAllByRole("option").map(option => option.textContent)).toEqual(["All years", "2023–2024", "2019–2020"]);
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Reporting period" }), "2020");
  expect(screen.getByRole("combobox", { name: "Reporting period" })).toHaveValue("2020");
});

it("disables the period selector when no funding data exists", async () => {
  render(<RepresentativeResearch representativeId={1} financeView />);
  await screen.findByText("No campaign records available for this period.");
  expect(screen.getByRole("combobox", { name: "Reporting period" })).toBeDisabled();
  expect(screen.queryByRole("option", { name: "2025–2026" })).not.toBeInTheDocument();
});

it("preserves the list, pagination, and focus while switching funding records", async () => {
  let finish: (value: Response) => void = () => {};
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("contributors")) {
      if (url.includes("kind=refund")) return new Promise<Response>(resolve => { finish = resolve; });
      return Response.json({ status: "partial", results: [{ id: 1, name: "Saved donor", amount: "50", type: "individual", committee: "Campaign", date: "2026-01-01", source_url: "https://www.fec.gov/" }], count: 1, next_cursor: null });
    }
    return Response.json({ ...empty, status: "partial", snapshot: "saved" });
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  await screen.findByRole("link", { name: "Saved donor" });
  const list = screen.getByRole("list", { name: "Contribution records" });
  const pages = screen.getByRole("navigation", { name: "Contributor pages" });
  const refunds = screen.getByRole("button", { name: "Refunds" });
  await userEvent.click(refunds);
  expect(refunds).toHaveFocus();
  expect(screen.getByRole("list")).toBe(list);
  expect(list).toHaveAttribute("aria-busy", "true");
  expect(screen.getByRole("link", { name: "Saved donor" })).toBeVisible();
  expect(screen.getByRole("navigation", { name: "Contributor pages" })).toBe(pages);
  finish(Response.json({ status: "partial", results: [], count: 0, next_cursor: null }));
  await waitFor(() => expect(list).toHaveAttribute("aria-busy", "false"));
  expect(screen.getByRole("list", { name: "Refund records" })).toBe(list);
  expect(screen.getByRole("navigation", { name: "Contributor pages" })).toBe(pages);
  expect(refunds).toHaveFocus();
  const calls = vi.mocked(fetch).mock.calls.length;
  await userEvent.click(refunds);
  expect(vi.mocked(fetch).mock.calls).toHaveLength(calls);
});

it.each([undefined, "Bruce Westerman"])("submits queued research to the idempotent server endpoint (card: %s)", async (cardName) => {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("csrf")) return Response.json({ csrf_token: "test" });
    const run = { id: "run", status: "queued", sections: {} };
    return Response.json(init?.method === "POST" ? run : { ...empty, status: "queued", run });
  }));
  render(<RepresentativeResearch representativeId={12} cardName={cardName} />);
  const label = await screen.findByText("Researching…");
  expect(label).toBeEnabled();
  await userEvent.click(label);
  expect(vi.mocked(fetch).mock.calls.some(([, init]) => init?.method === "POST")).toBe(true);
  expect(screen.queryByText("Finding campaign records…")).not.toBeInTheDocument();
});

it("lets general research recover from a failed status check during collection", async () => {
  let checks = 0;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("csrf")) return Response.json({ csrf_token: "test" });
    checks++;
    if (checks === 2) throw new Error("Network interrupted");
    const run = { id: "run", status: checks < 3 ? "running" : "partial", sections: {} };
    return Response.json(init?.method === "POST" ? run : { ...empty, status: run.status, run });
  }));
  render(<RepresentativeResearch representativeId={1} />);
  await userEvent.click(await screen.findByRole("button", { name: "Researching…" }));
  await screen.findByRole("alert");
  expect(screen.getByRole("button", { name: "Research" })).toBeEnabled();
  await userEvent.click(screen.getByRole("button", { name: "Research" }));
  expect(await screen.findByRole("button", { name: "Research" })).toBeEnabled();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("uses the general research button to refresh an already-open funding panel", async () => {
  let started = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("csrf")) return Response.json({ csrf_token: "test" });
    if (init?.method === "POST") { started = true; return Response.json({ id: "run", status: "partial", sections: {} }); }
    return Response.json({ ...empty, status: "partial", finance_progress: started ? { official_totals: [{ committee: "Campaign", source_url: "https://www.fec.gov/", records: [{ receipts: "1234", disbursements: "10" }] }] } : null });
  }));
  render(<><RepresentativeResearch representativeId={1} cardName="Example" /><RepresentativeResearch representativeId={1} financeView /></>);
  await screen.findByText("No campaign records available for this period.");
  expect(screen.queryByRole("button", { name: "Refresh funding" })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Research Example" }));
  expect(await screen.findByText("$1,234.00")).toBeVisible();
});

it("shows official totals and partial contributors while the scan continues", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("contributors")) return Response.json({ status: "collecting", results: [{ id: 1, name: "Example PAC", amount: "125.25", type: "committee", committee: "Campaign", source_url: "https://www.fec.gov/" }], count: 1, next_cursor: null });
    return Response.json({ ...empty, status: "running", snapshot: "draft", run: { id: "run", status: "running", sections: {} }, finance_progress: { collecting: true, pages_loaded: 4, streams_completed: 2, streams_total: 7, totals_loaded: 1, official_totals: [{ committee: "Campaign", source_url: "https://www.fec.gov/", records: [{ receipts: "1200.25", disbursements: "300.50", coverage_start_date: "2025-01-01", coverage_end_date: "2026-06-30" }] }] } });
  }));
  render(<RepresentativeResearch representativeId={1} />);
  expect(await screen.findByText("$1,200.25")).toBeVisible();
  expect(screen.getByText("$300.50")).toBeVisible();
  expect(await screen.findByText("Example PAC")).toBeVisible();
  expect(screen.getByText("Collecting campaign overview…")).toBeVisible();
  expect(screen.getByText(/Partial results.*still being collected/)).toBeVisible();
});
beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("csrf")) return new Response(JSON.stringify({ csrf_token: "test" }), { status: 200 });
    if (init?.method === "POST") return new Response(JSON.stringify({ detail: "Research is unavailable. Try again." }), { status: 503 });
    return new Response(JSON.stringify(empty), { status: 200 });
  }));
});

it("shows one background update notice while funding charts and donor records are visible", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("contributors")) {
      const second = new URL(url, "http://localhost").searchParams.get("cursor") === "20";
      return Response.json({ status: "collecting", results: [{ id: second ? 21 : 1, name: second ? "Next donor" : "Example PAC", amount: "125.25", type: "committee", committee: "Campaign", date: "2026-06-01", source_url: "https://www.fec.gov/" }], count: 21, next_cursor: second ? null : 20 });
    }
    return Response.json({ ...empty, status: "running", snapshot: "draft", biography: { text: "Duplicate biography" }, finance_progress: { overview_ready: true, official_totals: [{ committee: "Campaign", source_url: "https://www.fec.gov/", records: [{ receipts: "1200.25", disbursements: "300.50" }] }] } });
  }));
  render(<RepresentativeResearch representativeId={1} financeView />);
  expect(await screen.findByText("$1,200.25")).toBeVisible();
  expect(await screen.findByRole("link", { name: "Example PAC" })).toHaveAttribute("href", "https://www.fec.gov/");
  expect(screen.queryByText("Duplicate biography")).not.toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: "Campaign committee" })).not.toBeInTheDocument();
  expect(screen.queryByText("Contribution categories ▾")).not.toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Donations by size" })).toBeVisible();
  expect(screen.getAllByText(/updating/i)).toHaveLength(1);
  expect(screen.getByText("Donations updating in background")).toBeVisible();
  expect(screen.getByRole("list", { name: "Contribution records" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Contributions" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(await screen.findByRole("link", { name: "Next donor" })).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Prev" }));
  expect(await screen.findByRole("link", { name: "Example PAC" })).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Refunds" }));
  expect(await screen.findByRole("list", { name: "Refund records" })).toBeVisible();
  expect(screen.getByRole("button", { name: "Refunds" })).toHaveAttribute("aria-pressed", "true");
});

it("recovers the Research button after a failed request", async () => {
  render(<RepresentativeResearch representativeId={1} />);
  const button = await screen.findByRole("button", { name: "Research" });
  await userEvent.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent("Research is unavailable");
  await waitFor(() => expect(screen.getByRole("button", { name: "Research" })).toBeEnabled());
});

it("shows stored biography when refresh has failed", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ ...empty, status: "failed", biography: { text: "A saved biography.", source: { url: "https://www.congress.gov/", attribution: "Congress.gov", license: "", fetched_at: "2026-10-01" } }, run: { id: "x", status: "failed", sections: {}, error: "Research failed. You can retry." } }))));
  render(<RepresentativeResearch representativeId={1} />);
  expect(await screen.findByText("A saved biography.")).toBeVisible();
  expect(screen.getByRole("button", { name: "Refresh research" })).toBeEnabled();
});

it("reloads open connections when refreshed research publishes a new snapshot", async () => {
  let snapshot = "old";
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url.includes("csrf")) return Response.json({ csrf_token: "test" });
    if (init?.method === "POST") { snapshot = "new"; return Response.json({ id: "run", status: "partial", sections: {} }); }
    if (url.includes("research-snapshots")) return Response.json({ results: [], count: 0, next_cursor: null });
    if (url.includes("contributors")) return Response.json({ results: [], count: 0, next_cursor: null, status: "partial" });
    if (url.includes("connections")) return Response.json({ notice: snapshot === "old" ? "Older connections" : "Updated connections", finance_status: "partial", donors: [{ id: 1, name: snapshot === "old" ? "Older connections" : "Updated connections", amount: "100", source_url: "https://www.fec.gov/" }], related_representatives: [], bills: [], next_cursor: null, next_donor_cursor: null, next_related_cursor: null });
    return Response.json({ ...empty, status: "partial", snapshot });
  }));
  render(<RepresentativeResearch representativeId={1} />);
  await userEvent.click(await screen.findByRole("button", { name: "Explore connections ▾" }));
  expect(await screen.findByText("Older connections")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Refresh research" }));
  expect(await screen.findByText("Updated connections")).toBeVisible();
  expect(screen.queryByText("Older connections")).not.toBeInTheDocument();
});


it("leaves a fuzzy FEC match pending until the reader selects and confirms a record", async () => {
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { this.setAttribute("open", ""); } });
  Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value() { this.removeAttribute("open"); } });
  const pending = { id: "review", status: "needs_review", sections: { finance: {
    status: "needs_review", representative_name: "Jesús García",
    candidates: [{ name: "GARCIA, JESUS", candidate_id: "H8IL04134", office: "H", state: "IL", district: "04" }],
  } } };
  const posts: string[] = [];
  let finishRead!: (value: Response) => void;
  const delayedRead = new Promise<Response>(resolve => { finishRead = resolve; });
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes("csrf")) return Response.json({ csrf_token: "test" });
    if (options?.method === "POST") {
      expect(url).toContain("/research-runs/review/confirm-candidate/");
      posts.push(String(options.body));
      return Response.json({ id: "next", status: "queued", sections: {} });
    }
    if (posts.length) return delayedRead;
    return Response.json({ ...empty, run: pending, status: pending.status });
  }));
  function Profile() {
    const [header, setHeader] = React.useState<import("@/lib/representative-research").Research | null>(null);
    return <>
      <RepresentativeResearch representativeId={347} cardName="Jesús García" onResearch={setHeader} />
      <RepresentativeResearch representativeId={347} financeView headerReviewRunId={header?.status === "needs_review" ? header.run?.id : undefined} />
    </>;
  }
  render(<Profile />);
  const review = await screen.findByRole("button", { name: "Review FEC match" });
  await userEvent.click(review);
  expect(await screen.findByRole("button", { name: "Confirm and collect records" })).toBeDisabled();
  await userEvent.click(screen.getByRole("radio", { name: "GARCIA, JESUS" }));
  await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(posts).toEqual([]);
  await userEvent.click(review);
  await userEvent.click(await screen.findByRole("radio", { name: "GARCIA, JESUS" }));
  await userEvent.click(screen.getByRole("button", { name: "Confirm and collect records" }));
  expect(await screen.findByText("Campaign research queued.")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Review FEC match" })).toBeNull();
  await act(async () => finishRead(Response.json({ ...empty, status: "running", run: { id: "next", status: "running", sections: {} } })));
  expect(await screen.findByText("Collecting campaign records…")).toBeVisible();
  expect(posts.map(body => JSON.parse(body))).toEqual([{ candidate_id: "H8IL04134" }]);
});

it("shares one poll across panels and stops when the last panel is hidden", async () => {
  vi.useFakeTimers();
  const fetch = vi.fn(async () => Response.json({ ...empty, status: "running" }));
  vi.stubGlobal("fetch", fetch);
  const panels = (first: boolean, second: boolean) => <>
    <RepresentativeResearch representativeId={121} cardName="Header" visible={first} />
    <RepresentativeResearch representativeId={121} cardName="Funding" visible={second} />
  </>;
  const view = render(panels(true, true));
  try {
    await act(() => vi.advanceTimersByTimeAsync(2500));
    expect(fetch).toHaveBeenCalledTimes(2);
    view.rerender(panels(false, true));
    await act(() => vi.advanceTimersByTimeAsync(2500));
    expect(fetch).toHaveBeenCalledTimes(3);
    view.rerender(panels(false, false));
    await act(() => vi.advanceTimersByTimeAsync(10000));
    expect(fetch).toHaveBeenCalledTimes(3);
    view.rerender(panels(true, true));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(fetch).toHaveBeenCalledTimes(4);
  } finally {
    view.unmount();
    vi.useRealTimers();
  }
});
