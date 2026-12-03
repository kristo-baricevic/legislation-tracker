import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import BillDeck from "@/app/components/BillDeck";
import Home from "@/app/page";
import { authGet, authPost, getBill, getMyTracking, getSession, getBillFilterOptions, getAllCurrentRepresentatives } from "@/lib/api";

const recommendationRow = vi.hoisted(() => ({ loading: false }));
vi.mock("@/app/components/RecommendationsPreview", () => ({
  default: function RecommendationsPreview() {
    return recommendationRow.loading ? <span role="status">Pending recommendations</span> : <h2>Recommendation section</h2>;
  },
}));

it("retains followed cards after a same-session refresh failure", async () => {
  const bill = { id: 463, title: "Saved bill", bill_number: "HR 9300", session: 119, jurisdiction: "federal", status: "introduced", sponsor_name: null, introduced_at: null, last_action_at: null, topics: [] };
  vi.mocked(getMyTracking).mockResolvedValue({ bills: [{ id: 1, bill, created_at: "2026-01-01" }], topics: [], legislators: [], is_staff: false });
  render(<BillDeck />);
  const card = await screen.findByRole("button", { name: "Saved bill" });
  vi.mocked(getMyTracking).mockRejectedValue(new Error("offline"));
  await act(async () => (await import("@/lib/personalized-scope")).announceTrackingChange());
  await screen.findByRole("alert");
  expect(screen.getByRole("button", { name: "Saved bill" })).toBe(card);
});

vi.mock("@/lib/api", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api")>(),
  getSession: vi.fn(),
  getMyTracking: vi.fn(),
  getBillFilterOptions: vi.fn().mockResolvedValue({ jurisdictions: ["federal"], current_congress: 119 }),
  getAllCurrentRepresentatives: vi.fn().mockResolvedValue([]),
  authGet: vi.fn(),
  authPost: vi.fn(),
  getBill: vi.fn().mockRejectedValue(new Error("offline")),
}));

it("opens dashboard bill titles in a modal whose title links to the full page", async () => {
  vi.mocked(getBill).mockRejectedValue(new Error("offline"));
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value() { this.setAttribute("open", ""); } });
  Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value() { this.removeAttribute("open"); } });
  const bill = { id: 463, title: "Student Success Act", bill_number: "HR 9300", session: 119, jurisdiction: "federal", status: "introduced", sponsor_id: null, sponsor_name: null, sponsor_bioguide_id: null, introduced_at: null, last_action_at: null, topics: [] };
  vi.mocked(getMyTracking).mockResolvedValue({ bills: [{ id: 1, bill, created_at: "2026-01-01" }], topics: [], legislators: [], is_staff: false });
  render(<BillDeck />);
  await userEvent.click(await screen.findByRole("button", { name: bill.title }));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByRole("link", { name: bill.title })).toHaveAttribute("href", "/bills/463");
  await userEvent.click(within(dialog).getByRole("button", { name: "Close bill details" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

beforeEach(() => {
  // Each case starts a separate signed-in session.
  window.dispatchEvent(new StorageEvent("storage", { key: "legislation-tracker-session-epoch" }));
  vi.clearAllMocks();
  recommendationRow.loading = false;
  localStorage.clear();
  localStorage.setItem("legislation-tracker-ingestion-telemetry", "true");
  vi.mocked(getBillFilterOptions).mockResolvedValue({ jurisdictions: ["federal"], current_congress: 119 });
  vi.mocked(getAllCurrentRepresentatives).mockResolvedValue([]);
  vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "reader@example.com" } });
  vi.mocked(getMyTracking).mockResolvedValue({ bills: [], topics: [], legislators: [], is_staff: false });
});

it.each(["false", "true"])("always uses the card dashboard despite saved preference %s", async preference => {
  localStorage.setItem("legislation-tracker-dashboard-cards", preference);
  render(<Home />);
  expect(await screen.findByRole("heading", { name: "Follow the bills that matter to you." })).toBeVisible();
  expect(screen.queryByRole("checkbox", { name: "Use card dashboard on this browser" })).not.toBeInTheDocument();
});

it("keeps followed bills in one collection with sorting and topic filtering", async () => {
  const makeBill = (id: number, title: string, date: string, topic: string) => ({ id, title, bill_number: `HR ${id}`, session: 119, jurisdiction: "federal", status: "introduced", sponsor_id: null, sponsor_name: null, sponsor_bioguide_id: null, introduced_at: date, last_action_at: date, topics: [{ topic_id: id, name: topic, slug: topic, confidence_score: 1 }] });
  const bills = [makeBill(1, "Alpha", "2025-01-01", "Health"), makeBill(2, "Zulu", "2025-02-01", "Education")];
  vi.mocked(getMyTracking).mockResolvedValue({ bills: bills.map(bill => ({ id: bill.id, bill, created_at: "2025-03-01" })), topics: [], legislators: [], is_staff: false });
  render(<BillDeck />);
  await screen.findByRole("button", { name: "Alpha" });
  expect(screen.getAllByRole("region", { name: "Followed bills" })).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "View all bills" })).not.toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Followed bills" }).compareDocumentPosition(screen.getByRole("heading", { name: "Recommendation section" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const titles = () => screen.getAllByRole("article").map(card => card.querySelector("h3")?.textContent);
  expect(titles()).toEqual(["Zulu", "Alpha"]);
  const user = userEvent.setup();
  await user.selectOptions(screen.getByLabelText("Sort bills"), "title");
  expect(titles()).toEqual(["Alpha", "Zulu"]);
  await user.selectOptions(screen.getByLabelText("Topic", { exact: true }), "2");
  expect(titles()).toEqual(["Zulu"]);
  expect(screen.queryByRole("heading", { name: "Education" })).not.toBeInTheDocument();
});

it("hides ingestion from regular accounts without starting work", async () => {
  render(<BillDeck />);
  await screen.findByRole("heading", { name: "Your collection starts with a bill" });
  expect(screen.queryByText("24 sample")).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Legislation ingestion" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Start discovery and ingestion" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Expand legislation ingestion" })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Show ingestion telemetry preview")).not.toBeInTheDocument();
  expect(authGet).not.toHaveBeenCalled();
  expect(authPost).not.toHaveBeenCalled();
});

it("hides ingestion from staff who are not superusers", async () => {
  vi.mocked(getMyTracking).mockResolvedValue({ bills: [], topics: [], legislators: [], is_staff: true });
  render(<BillDeck />);
  await screen.findByRole("heading", { name: "Your collection starts with a bill" });
  expect(screen.queryByRole("heading", { name: "Legislation ingestion" })).not.toBeInTheDocument();
  expect(authGet).not.toHaveBeenCalled();
});

it("hides ingestion while session is loading and when signed out", async () => {
  vi.mocked(getSession).mockResolvedValue(null);
  render(<BillDeck />);
  expect(screen.queryByRole("heading", { name: "Legislation ingestion" })).not.toBeInTheDocument();
  await screen.findByRole("heading", { name: "Start your collection" });
  expect(screen.queryByRole("heading", { name: "Legislation ingestion" })).not.toBeInTheDocument();
});

it("shows authorized ingestion independently of recommendation loading", async () => {
  vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "admin@example.com", is_superuser: true } });
  recommendationRow.loading = true;
  const { rerender } = render(<BillDeck />);
  const ingestion = await screen.findByText("Legislation ingestion");
  expect(ingestion).toBeVisible();
  recommendationRow.loading = false;
  rerender(<BillDeck />);
  expect(screen.getByRole("heading", { name: "Recommendation section" })).toBeVisible();
  expect(ingestion).toBeVisible();
});

it("shows real telemetry only to superusers", async () => {
  vi.mocked(getSession).mockResolvedValue({ authenticated: true, user: { email: "admin@example.com", is_superuser: true } });
  vi.mocked(getMyTracking).mockResolvedValue({ bills: [], topics: [], legislators: [], is_staff: true });
  vi.mocked(authGet).mockImplementation(async path => path.includes("source-readiness")
    ? { available: false, missing_unqueued_metadata: null }
    : { observed_at: "2026-10-15T12:00:00Z", last_discovery_completed_at: null, last_successful_work_item_at: null, counts_by_kind_and_status: [{ kind: "bill", status: "pending", count: 17 }], stale_leases: 0, discovery_run: null, recent_work_states: [] });
  const user = userEvent.setup();
  render(<BillDeck />);
  await user.click(await screen.findByRole("button", { name: "Expand legislation ingestion" }));
  await user.click(await screen.findByRole("button", { name: "Refresh telemetry" }));
  const queue = screen.getByRole("list", { name: "Queued background tasks" });
  expect(queue).toHaveTextContent("Bill metadata17");
  vi.mocked(authGet).mockImplementation(() => new Promise(() => {}));
  await user.click(screen.getByRole("button", { name: "Refresh telemetry" }));
  expect(screen.getByRole("list", { name: "Queued background tasks" })).toBe(queue);
  expect(queue).toHaveTextContent("Bill metadata17");
  expect(screen.queryByLabelText("Show ingestion telemetry preview")).not.toBeInTheDocument();
  expect(screen.queryByText("24 sample")).not.toBeInTheDocument();
  expect(authPost).not.toHaveBeenCalled();
});

it("delays dashboard loading feedback and lets ready content appear immediately", async () => {
  let finish!: (value: Awaited<ReturnType<typeof getMyTracking>>) => void;
  vi.mocked(getMyTracking).mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
  render(<BillDeck />);
  expect(screen.queryByRole("status", { name: "Loading followed bills" })).not.toBeInTheDocument();
  expect(await screen.findByRole("status", { name: "Loading followed bills" })).toBeVisible();
  expect(await screen.findByRole("status", { name: "Loading tracked legislators" })).toBeVisible();
  await act(async () => finish({ bills: [], topics: [], legislators: [], is_staff: false }));
  expect(screen.getByText("Your collection starts with a bill")).toBeVisible();
  expect(screen.queryByRole("status", { name: "Loading followed bills" })).not.toBeInTheDocument();
});
