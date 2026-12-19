import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { SankeySegmentTransactions } from "@/components/sankey-segment-transactions";
import { api } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  api: {
    get: vi.fn(),
  },
}));

const get = vi.mocked(api.get);

const TXN = {
  id: "txn-1",
  posted_date: "2026-03-04",
  amount: -42.5,
  original_description: "TRADER JOES 123",
  payee: "Trader Joe's",
  category_name: "Groceries",
  category_source: "user",
  split_count: 0,
  account_id: "acct-1",
};

beforeEach(() => {
  get.mockReset();
  get.mockImplementation((path: string) => {
    if (path === "/accounts") {
      return Promise.resolve([{ id: "acct-1", name: "Checking", type: "checking", subtype: null }]);
    }
    if (path.startsWith("/analytics/income-allocation/transactions?")) {
      return Promise.resolve({ transactions: [TXN], count: 1, truncated: false, caveat: null });
    }
    return Promise.reject(new Error(`unexpected GET ${path}`));
  });
});

it("fetches transactions for the selected category segment and renders them", async () => {
  const onClear = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SankeySegmentTransactions
        start="2026-01-01"
        end="2026-03-31"
        selection={{ label: "Groceries", segment: { type: "category", category: "Groceries" } }}
        onClear={onClear}
      />
    </QueryClientProvider>,
  );

  expect(await screen.findByText("TRADER JOES 123")).toBeTruthy();
  expect(screen.getByText("Groceries")).toBeTruthy();
  expect(screen.getByText("-$42.50")).toBeTruthy();
  expect(screen.getByText("1 transaction")).toBeTruthy();
  expect(get).toHaveBeenCalledWith(
    "/analytics/income-allocation/transactions?start=2026-01-01&end=2026-03-31&segment=category&category=Groceries",
  );

  fireEvent.click(screen.getByRole("button", { name: "Clear selected segment" }));
  expect(onClear).toHaveBeenCalledTimes(1);
});

it("passes folded merchant exclusions and surfaces the backend caveat", async () => {
  get.mockImplementation((path: string) => {
    if (path === "/accounts") return Promise.resolve([]);
    if (path.startsWith("/analytics/income-allocation/transactions?")) {
      return Promise.resolve({
        transactions: [],
        count: 0,
        truncated: false,
        caveat: "Excludes the 12 largest merchants in this category.",
      });
    }
    return Promise.reject(new Error(`unexpected GET ${path}`));
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <SankeySegmentTransactions
        start="2026-01-01"
        end="2026-03-31"
        selection={{
          label: "Other merchants",
          segment: {
            type: "other_merchants",
            category: "Groceries",
            excludeCategories: ["Dining"],
          },
        }}
        onClear={() => {}}
      />
    </QueryClientProvider>,
  );

  await waitFor(() =>
    expect(get).toHaveBeenCalledWith(
      "/analytics/income-allocation/transactions?start=2026-01-01&end=2026-03-31&segment=other_merchants&category=Groceries&exclude_categories=Dining",
    ),
  );
  expect(await screen.findByText("Excludes the 12 largest merchants in this category.")).toBeTruthy();
  expect(screen.getByText("No individual transactions for this segment in this period.")).toBeTruthy();
});
