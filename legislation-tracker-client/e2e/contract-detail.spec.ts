import {
  expect,
  type APIRequestContext,
  type Locator,
  type Page,
  test,
} from "@playwright/test";

const API_BASE = process.env.E2E_API_URL ?? "http://127.0.0.1:18000";

async function billId(request: APIRequestContext, billNumber: string) {
  const response = await request.get(
    `${API_BASE}/api/bills/?bill_number=${encodeURIComponent(billNumber)}`,
  );
  expect(response.status()).toBe(200);
  const body = (await response.json()) as {
    results: Array<{ id: number; bill_number: string }>;
  };
  const exact = body.results.find((bill) => bill.bill_number === billNumber);
  expect(exact).toBeDefined();
  return exact!.id;
}

async function clickForResponse(page: Page, control: Locator, path: string) {
  const responsePromise = page.waitForResponse((response) =>
    response.request().method() === "GET" && response.url().includes(path),
  );
  await control.click();
  expect((await responsePromise).status()).toBe(200);
}

test("a visitor can read the complete bounded bill brief and official summary", async ({
  page,
  request,
}) => {
  const id = await billId(request, "HR E2E");
  const compact = await request.get(`${API_BASE}/api/bills/${id}/?contract_view=summary`);
  const compactBody = await compact.text();
  expect(compactBody).not.toContain("preserves the official roll-call record");
  expect(compactBody).not.toContain("line_items");

  await page.goto(`/bills/${id}`);
  await expect(page.getByRole("heading", { name: "What this bill does" })).toBeVisible();
  await expect(page.getByText("Official CRS summary · 2026-01-02")).toBeVisible();
  await expect(page.getByText(/publish a rural-health implementation plan/)).toBeVisible();
  await expect(page.getByText(/preserves the official roll-call record/)).toHaveCount(0);

  await clickForResponse(
    page,
    page.getByRole("button", { name: "Read full official summary" }),
    `/api/bills/${id}/official-summary/`,
  );
  await expect(page.getByText(/preserves the official roll-call record/)).toBeVisible();

  await expect(page.getByText("The Secretary must complete reader provision 26.")).toHaveCount(0);
  const next = page.getByRole("button", { name: "Next", exact: true });
  const prev = page.getByRole("button", { name: "Prev", exact: true });
  for (const control of [prev, next]) {
    await control.scrollIntoViewIfNeeded();
    await page.mouse.move(0, 0);
    const fill = await control.evaluate(el => getComputedStyle(el).backgroundColor);
    const bounds = await control.boundingBox();
    await control.hover({ force: true });
    if (await control.isDisabled()) await expect(control).toHaveCSS("background-color", fill);
    else await expect(control).not.toHaveCSS("background-color", fill);
    expect(await control.boundingBox()).toEqual(bounds);
  }
  for (let targetPage = 2; targetPage <= 11; targetPage++) {
    await clickForResponse(page, next, `reader-items/?page=${targetPage}&`);
    if (targetPage === 2) {
      await expect(prev).toBeEnabled();
      const fill = await prev.evaluate(el => getComputedStyle(el).backgroundColor);
      await prev.hover();
      await expect(prev).not.toHaveCSS("background-color", fill);
    }
  }
  await expect(page.getByText("The Secretary must complete reader provision 61.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Next", exact: true })).toBeDisabled();
});

test("a visitor sees a clear fallback when CRS has not published a summary", async ({
  page,
  request,
}) => {
  const id = await billId(request, "HR E2E NO CRS");
  await page.goto(`/bills/${id}`);
  await expect(page.getByText("This bill requires the Secretary to publish a report.")).toBeVisible();
  await expect(page.getByText("No official CRS summary is available yet.")).toHaveCount(0);
});

test("a visitor can audit every financial item without a computed total", async ({
  page,
  request,
}) => {
  const id = await billId(request, "HR E2E");
  await page.goto(`/bills/${id}`);
  await page.getByRole("tab", { name: "Money", exact: true }).click();
  const money = page.getByRole("region", { name: "Money in this bill" });
  await expect(money.getByText("25 of 101 provisions shown")).toBeVisible();
  const table = money.getByRole("table", { name: "Money provisions" });
  const rows = table.locator("tbody").getByRole("row");
  for (const action of ["Appropriation", "Authorization", "Transfer", "Rescission"]) {
    await expect(table.getByText(action, { exact: true }).first()).toBeVisible();
  }
  await expect(money.getByText(/combined total/i)).toHaveCount(0);

  for (let targetPage = 2; targetPage <= 5; targetPage += 1) {
    await clickForResponse(
      page,
      money.getByRole("button", { name: "Next", exact: true }),
      `financial-items/?page=${targetPage}`,
    );
  }
  await expect(rows).toHaveCount(1);
  await expect(money.getByText("1 of 101 provisions shown")).toBeVisible();
  const finalItem = rows.last();
  await expect(finalItem.getByText("$101,000", { exact: true })).toBeVisible();
  await expect(finalItem.getByText("Rural health program 101", { exact: true })).toBeVisible();

  await money.getByLabel("Financial action").selectOption("transfer");
  await clickForResponse(
    page,
    money.getByRole("button", { name: "Apply money filters" }),
    "financial_action=transfer",
  );
  await expect(money.getByText("25 of 25 matching provisions shown")).toBeVisible();
  await expect(rows).toHaveCount(25);
  await expect(table.getByText("Appropriation", { exact: true })).toHaveCount(0);
});

test("a visitor can reconstruct and paginate exact evidence and open document links", async ({
  page,
  request,
}) => {
  const id = await billId(request, "HR E2E");
  await page.goto(`/bills/${id}`);

  const firstLine = page
    .getByText("Requires the Secretary to publish a complete rural health implementation plan.")
    .locator("xpath=ancestor::li[1]");
  await clickForResponse(
    page,
    firstLine.getByRole("button", { name: "Read bill text" }),
    "evidence/?page=1&page_size=25&line_item_id=brief-",
  );
  await expect(page.getByRole("dialog").getByTestId("source-evidence-text")).toContainText("LONG EVIDENCE START|");
  await expect(page.getByRole("dialog").getByTestId("source-evidence-text")).toContainText("|LONG EVIDENCE END");

  await page.keyboard.press("Escape");
  const secondLine = page
    .getByText("The Secretary must complete reader provision 2.")
    .locator("xpath=ancestor::li[1]");
  await clickForResponse(
    page,
    secondLine.getByRole("button", { name: "Read bill text" }),
    "evidence/?page=1&page_size=25&line_item_id=brief-",
  );
  await expect(page.getByRole("dialog").getByTestId("source-evidence-text")).toContainText("Evidence page chunk 25.");
  await clickForResponse(
    page,
    page.getByRole("dialog").getByRole("button", { name: "Load more source text" }),
    "evidence/?page=2&page_size=25&line_item_id=brief-",
  );
  await expect(page.getByRole("dialog").getByTestId("source-evidence-text")).toContainText("Evidence page chunk 26.");

  const textLink = page.getByRole("dialog").getByRole("link", { name: "Read full text" });
  const downloadLink = page.getByRole("dialog").getByRole("link", { name: "Download document" });
  await expect(textLink).toHaveAttribute("href", /^\/documents\/\d+$/);
  await expect(downloadLink).toHaveAttribute("href", /\/api\/documents\/\d+\/download\/$/);
  expect((await request.get(await downloadLink.getAttribute("href") as string)).status()).toBe(200);
  const reader = (await textLink.getAttribute("target")) === "_blank" ? page.waitForEvent("popup") : Promise.resolve(page);
  const readerResponse = page.context().waitForEvent("response",response => response.url().includes("/text/") && response.request().method() === "GET");
  await textLink.click();
  expect((await readerResponse).status()).toBe(200);
  await expect((await reader).getByRole("heading", { name: "Rural Hospital Grants Act", exact: true })).toBeVisible();
  await expect((await reader).getByLabel("Find in bill text")).toBeVisible();
});

for (const width of [1280, 390]) {
  test(`opening Key terms keeps the tab in place at ${width}px`, async ({page, request}) => {
    await page.setViewportSize({width, height: 800});
    const id = await billId(request, "HR E2E");
    let release!: () => void;
    const gate = new Promise<void>(resolve => { release = resolve; });
    await page.route("**/definition-items/**", async route => { await gate; await route.continue(); });
    await page.goto(`/bills/${id}`);
    await expect(page.getByText(/publish a rural-health implementation plan/)).toBeVisible();
    const tabs = page.getByRole("tablist", {name: "Bill details"});
    const terms = tabs.getByRole("tab", {name: "Key terms"});
    await terms.evaluate(el => el.scrollIntoView({block: "start", inline: "nearest"}));
    const top = () => tabs.evaluate(el => el.getBoundingClientRect().top);
    const initial = await top();
    expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
    try {
      await terms.click();
      await expect(page.getByRole("status", { name: "Loading key terms" })).toBeVisible();
      expect(Math.abs(await top() - initial)).toBeLessThanOrEqual(1);
    } finally { release(); }
    await expect(page.getByText("reader term 27", {exact:true})).toBeVisible();
    expect(Math.abs(await top() - initial)).toBeLessThanOrEqual(1);
    await expect(page.getByRole("status", {name: "Loading key terms"})).toHaveCount(0);
  });
}

test("a visitor can inspect linked and paginated key terms", async ({ page, request }) => {
  const id = await billId(request, "HR E2E");
  await page.goto(`/bills/${id}`);
  await page.getByRole("button", { name: "Read bill text", exact: true }).first().click();
  await expect(page.getByRole("button", { name: "View 1 linked term" })).toBeVisible();

  const contractId = ((await (await request.get(
    `${API_BASE}/api/bills/${id}/?contract_view=summary`,
  )).json()) as { latest_contract: { id: number } }).latest_contract.id;
  const linked = await request.get(
    `${API_BASE}/api/contracts/${contractId}/definition-items/?line_item_id=line-0`,
  );
  expect(linked.status()).toBe(200);
  expect(((await linked.json()) as { results: Array<{ term: string }> }).results[0].term)
    .toBe("covered hospital");

  await clickForResponse(
    page,
    page.getByRole("tab", { name: "Key terms", exact: true }),
    "definition-items/?page=1&page_size=100",
  );
  await expect(page.getByText("reader term 2", { exact: true })).toBeVisible();
  await expect(page.getByText("reader term 27", { exact: true })).toBeVisible();
});

test("a visitor can select, search, and filter the complete voting record", async ({
  page,
  request,
}) => {
  const id = await billId(request, "HR E2E");
  await page.goto(`/bills/${id}`);
  await page.getByRole("tab", { name: "Votes & sponsor" }).click();
  const voting = page.getByRole("region", { name: "Voting record" });
  await expect(voting.getByRole("button", { name: "View voting record" })).toHaveCount(2);
  const rollOne = voting.locator("li", { hasText: "roll call 1" });
  await clickForResponse(
    page,
    rollOne.getByRole("button", { name: "View voting record" }),
    "/api/votes/",
  );
  await expect(voting.getByRole("heading", { name: "Yes — 2" })).toBeVisible();
  await expect(voting.getByRole("heading", { name: "Present — 1" })).toBeVisible();
  await expect(voting.getByRole("heading", { name: "Not voting — 1" })).toBeVisible();

  await voting.getByLabel("Search members").fill("Casey");
  await expect(voting.getByRole("link", {name:"Casey Chen",exact:true})).toBeVisible();
  await expect(voting.getByRole("link", {name:"Alex Avery",exact:true})).toHaveCount(0);
  await voting.getByLabel("Search members").fill("");
  await voting.getByLabel("Party").selectOption("Republican");
  await expect(voting.getByRole("link", {name:"Drew Diaz",exact:true})).toBeVisible();
  await expect(voting.getByRole("link", {name:"Casey Chen",exact:true})).toHaveCount(0);
});
