import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AlertsCard } from "@/components/alerts-card";
import type { AlertItem, AlertsResponse } from "@/lib/types";

const get = vi.fn();
vi.mock("@/lib/api", () => ({ api: { get: (...args: unknown[]) => get(...args) } }));

function envelope(alerts: AlertItem[]): AlertsResponse {
  return {
    name: "generate_alerts",
    inputs: {},
    date_range: { start: "2026-08-25", end: "2026-11-23" },
    included_accounts: [],
    excluded_accounts: [],
    metrics: {
      alerts,
      counts: {
        high: alerts.filter((a) => a.severity === "high").length,
        medium: alerts.filter((a) => a.severity === "medium").length,
        low: alerts.filter((a) => a.severity === "low").length,
      },
      total: alerts.length,
      kinds: alerts.map((a) => a.kind),
    },
    caveats: ["Thresholds are rule-based."],
    methodology: "Threshold rules.",
  };
}

function renderCard(payload: AlertsResponse) {
  get.mockResolvedValue(payload);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <AlertsCard />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

const overBudget: AlertItem = {
  key: "budget_over:1",
  kind: "budget_over",
  severity: "high",
  title: "Groceries is over budget",
  detail: "Spent $450.00 of $400.00 this month ($50.00 over).",
  amount: 50,
  date: "2026-11-23",
  route: "/spending",
  evidence: {},
};

const duplicate: AlertItem = {
  key: "duplicate:2",
  kind: "duplicate_charge",
  severity: "medium",
  title: "Possible duplicate charge: SPOTIFY USA",
  detail: "Two charges of $19.99 on 2026-11-17 and 2026-11-19.",
  amount: 19.99,
  date: "2026-11-19",
  route: "/transactions",
  evidence: {},
};

describe("AlertsCard", () => {
  beforeEach(() => get.mockReset());

  it("asks the alerts endpoint and renders each alert with its severity", async () => {
    renderCard(envelope([overBudget, duplicate]));

    expect(await screen.findByText("Groceries is over budget")).toBeInTheDocument();
    expect(screen.getByText("Possible duplicate charge: SPOTIFY USA")).toBeInTheDocument();
    expect(screen.getByText("Spent $450.00 of $400.00 this month ($50.00 over).")).toBeInTheDocument();
    expect(screen.getAllByText("high")).toHaveLength(1);
    expect(screen.getAllByText("medium")).toHaveLength(1);
    expect(screen.getByText("1 high")).toBeInTheDocument();
    expect(screen.getByText("1 medium")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Open" })).toHaveLength(2);
    expect(get).toHaveBeenCalledWith("/alerts");
  });

  it("says nothing crossed a threshold when the list is empty", async () => {
    renderCard(envelope([]));
    expect(await screen.findByText(/Nothing crossed a threshold/)).toBeInTheDocument();
    expect(screen.queryByText("high")).not.toBeInTheDocument();
  });

  it("shows the analytic caveats so thresholds are not black boxes", async () => {
    renderCard(envelope([overBudget]));
    expect(await screen.findByText(/Thresholds are rule-based/)).toBeInTheDocument();
  });
});
