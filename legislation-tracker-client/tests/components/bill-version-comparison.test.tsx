import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import BillVersionComparison from "@/app/bills/[id]/bill-version-comparison";
import { compareBillDocuments, compareBillDocumentPassages, type BillDocumentItem, type DocumentComparison } from "@/lib/api";

vi.mock("@/lib/api", () => ({ compareBillDocuments: vi.fn(), compareBillDocumentPassages: vi.fn() }));
const documents: BillDocumentItem[] = [1, 2, 3].map(id => ({
  id, version_label: `Version ${id}`, is_active_version: id === 3, source_order: id,
  content_type: null, file_size_bytes: null, source_url: null, downloaded_at: null, download_url: null, text_url: null,
}));
const result = (count = 1, operation: "added" | "removed" | "modified" = "added"): DocumentComparison => ({
  before: 1, after: 3, sections: Array.from({ length: count }, (_, index) => ({
    section_key: `SEC. ${index + 1}#1`, operation, before_hash: operation === "added" ? null : "a", after_hash: operation === "removed" ? null : "b",
  })),
  total_change_count: count, returned_change_count: count, truncated: false, fallback: false, truncation_reasons: [],
});

beforeEach(() => {
  vi.mocked(compareBillDocuments).mockReset();
  vi.mocked(compareBillDocumentPassages).mockReset();
  vi.mocked(compareBillDocuments).mockResolvedValue(result());
  vi.mocked(compareBillDocumentPassages).mockImplementation(async (_bill, _before, _after, keys) => keys.map(key => ({
    section_key: key, operations: [{ operation: "insert", before: [], after: [`New passage ${key}`] }],
    truncated: false, truncation_reasons: [],
  })));
});

function show() {
  render(<BillVersionComparison billId={10} documents={documents} initialPair={[documents[0], documents[2]]} />);
  return userEvent.setup();
}

it("paginates sections and renders pure additions full-width without empty placeholder boxes", async () => {
  vi.mocked(compareBillDocuments).mockResolvedValue(result(6, "added"));
  const user = show();
  await user.click(screen.getByRole("button", { name: "Compare versions" }));
  expect(await screen.findByText("New passage SEC. 1#1")).toBeVisible();
  expect(screen.queryByText("No corresponding text in this version.")).not.toBeInTheDocument();
  expect(screen.getAllByText("Added")).toHaveLength(5);
  expect(compareBillDocumentPassages).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("button", { name: "Next" }));
  expect(await screen.findByText("New passage SEC. 6#1")).toBeVisible();
  expect(screen.queryByText("New passage SEC. 1#1")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Prev" }));
  expect(await screen.findByText("New passage SEC. 1#1")).toBeVisible();
  expect(compareBillDocumentPassages).toHaveBeenCalledTimes(2);
});

it("highlights inline word edits, separates appended clauses, and toggles side-by-side view", async () => {
  vi.mocked(compareBillDocuments).mockResolvedValue(result(1, "modified"));
  vi.mocked(compareBillDocumentPassages).mockResolvedValue([
    {
      section_key: "SEC. 1#1",
      operations: [
        {
          operation: "replace",
          before: ["(B) A fiduciary may rely on Revenue Ruling 59-60 as in effect in 2025."],
          after: [
            "(B)",
            "(i) A fiduciary may rely on an independent appraiser using Revenue Ruling 59-60 as modified over time.",
            "(ii) Clause (i) shall not modify section 404 obligations.",
          ],
        },
      ],
      truncated: false,
      truncation_reasons: [],
    },
  ]);
  const user = show();
  await user.click(screen.getByRole("button", { name: "Compare versions" }));
  expect(await screen.findByText("Modified")).toBeVisible();
  expect(screen.getByText(/in effect in 2025/).closest("del")).not.toBeNull();
  expect(screen.getByText(/modified over time/).closest("ins")).not.toBeNull();
  expect(screen.getByText(/an independent appraiser/).closest("ins")).not.toBeNull();
  expect(screen.getByText("(ii) Clause (i) shall not modify section 404 obligations.")).toBeVisible();

  await user.click(screen.getByRole("button", { name: "Side by side" }));
  expect(screen.getByText("Before · Version 1")).toBeVisible();
  expect(screen.getByText("After · Version 3")).toBeVisible();
  expect(screen.getByText("Before · Version 1").parentElement?.textContent).toContain(
    "Revenue Ruling 59-60 as in effect in 2025.",
  );
  expect(screen.getByText("After · Version 3").parentElement?.textContent).toContain(
    "Revenue Ruling 59-60 as modified over time.",
  );
});

it("retries failed passage requests without showing verbose truncation banners", async () => {
  vi.mocked(compareBillDocuments).mockResolvedValue({ ...result(), truncated: true });
  vi.mocked(compareBillDocumentPassages).mockRejectedValueOnce(new Error("unavailable"));
  const user = show();
  await user.click(screen.getByRole("button", { name: "Compare versions" }));
  await user.click(await screen.findByRole("button", { name: "Retry comparison" }));
  expect(await screen.findByText("New passage SEC. 1#1")).toBeVisible();
  expect(screen.queryByText(/This comparison is incomplete/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Only part of this section/)).not.toBeInTheDocument();
});

it("does not display a stale request after changing versions or closing", async () => {
  let resolve!: (value: DocumentComparison) => void;
  vi.mocked(compareBillDocuments).mockReturnValueOnce(new Promise(done => { resolve = done; }));
  const user = show();
  await user.click(screen.getByRole("button", { name: "Compare versions" }));
  await user.selectOptions(screen.getByLabelText("Before version"), "2");
  expect(await screen.findByText("New passage SEC. 1#1")).toBeVisible();
  await act(async () => resolve(result(6)));
  expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument();
  expect(compareBillDocumentPassages).toHaveBeenLastCalledWith(10, 2, 3, ["SEC. 1#1"]);
  await user.click(screen.getByRole("button", { name: "Close comparison" }));
  expect(screen.queryByText("New passage SEC. 1#1")).not.toBeInTheDocument();
});

it("shows an honest empty state", async () => {
  vi.mocked(compareBillDocuments).mockResolvedValue(result(0));
  const user = show();
  await user.click(screen.getByRole("button", { name: "Compare versions" }));
  expect(await screen.findByText("No text changes were found between these versions.")).toBeVisible();
});

it("retains the committed page after a failed Next, retries that page, and reuses Prev", async () => {
  vi.mocked(compareBillDocuments).mockResolvedValue(result(6));
  const user = show();
  await user.click(screen.getByRole("button", { name: "Compare versions" }));
  expect(await screen.findByText("New passage SEC. 1#1")).toBeVisible();
  vi.mocked(compareBillDocumentPassages).mockRejectedValueOnce(new Error("temporary failure"));
  await user.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByRole("alert");
  expect(screen.getByText("New passage SEC. 1#1")).toBeVisible();
  expect(screen.getByText("Sections 1–5 of 6")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Retry comparison" }));
  expect(await screen.findByText("New passage SEC. 6#1")).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  vi.mocked(compareBillDocumentPassages).mockRejectedValue(new Error("network unavailable"));
  await user.click(screen.getByRole("button", { name: "Prev" }));
  expect(await screen.findByText("New passage SEC. 1#1")).toBeVisible();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("can retry an initial comparison failure", async () => {
  vi.mocked(compareBillDocuments).mockRejectedValueOnce(new Error("unavailable"));
  const user = show();
  await user.click(screen.getByRole("button", { name: "Compare versions" }));
  const retry = await screen.findByRole("button", { name: "Retry comparison" });
  expect(retry).toBeEnabled();
  await user.click(retry);
  expect(await screen.findByText("New passage SEC. 1#1")).toBeVisible();
});
