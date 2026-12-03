import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import DashboardRowBody from "@/app/components/DashboardRowBody";

afterEach(() => vi.useRealTimers());

it("does not flash a loading indicator when a row settles quickly", () => {
  vi.useFakeTimers();
  const row = (pending: boolean) => <DashboardRowBody kind="bill" loading={pending} label="Loading followed bills"><button>Open bill</button></DashboardRowBody>;
  const {rerender} = render(row(true));
  expect(screen.queryByRole("button")).toBeNull();
  act(() => vi.advanceTimersByTime(100));
  expect(screen.queryByRole("status")).toBeNull();
  rerender(row(false));
  act(() => vi.advanceTimersByTime(300));
  expect(screen.getByRole("button")).toBeVisible();
  expect(screen.queryByRole("status")).toBeNull();
});
