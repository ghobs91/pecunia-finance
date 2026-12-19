import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { DateRangePicker, useDateRange } from "@/components/date-range-picker";
import { resolvePreset } from "@/lib/dates";

const STORAGE_KEY = "pecunia.date-range";

function RangeReadout() {
  const range = useDateRange();
  return <output data-testid="range">{`${range.preset}|${range.start}|${range.end}`}</output>;
}

function renderApp(initialEntry = "/") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <DateRangePicker />
      <RangeReadout />
    </MemoryRouter>,
  );
}

describe("DateRangePicker persistence", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("keeps the preset the user picked when the page reloads without URL params", async () => {
    const first = renderApp();
    fireEvent.click(screen.getByRole("button"));
    fireEvent.click(await screen.findByRole("button", { name: "Last 12 months" }));

    const expected = resolvePreset("last_12_months");
    await waitFor(() => {
      expect(screen.getByTestId("range").textContent).toBe(
        `last_12_months|${expected.start}|${expected.end}`,
      );
    });
    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "{}")).toEqual({
      preset: "last_12_months",
      start: expected.start,
      end: expected.end,
    });

    first.unmount();
    renderApp("/");
    expect(screen.getByTestId("range").textContent).toBe(
      `last_12_months|${expected.start}|${expected.end}`,
    );
  });

  it("persists a custom range from the URL when the next load has no params", async () => {
    const first = renderApp("/?preset=custom&start=2025-01-01&end=2025-01-31");
    await waitFor(() => {
      expect(screen.getByTestId("range").textContent).toBe(
        "custom|2025-01-01|2025-01-31",
      );
    });
    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "{}")).toEqual({
      preset: "custom",
      start: "2025-01-01",
      end: "2025-01-31",
    });

    first.unmount();
    renderApp("/");
    expect(screen.getByTestId("range").textContent).toBe(
      "custom|2025-01-01|2025-01-31",
    );
  });
});
