import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MerchantDetailDialog } from "@/components/merchant-detail-dialog";
import type { Category, ManagedMerchant, Transaction } from "@/lib/types";

const get = vi.fn();
const post = vi.fn();
vi.mock("@/lib/api", () => ({
  api: {
    get: (...args: unknown[]) => get(...args),
    post: (...args: unknown[]) => post(...args),
    patch: vi.fn(),
    put: vi.fn(),
    del: vi.fn(),
  },
}));

const DINNER: Category = {
  id: "cat-dining",
  name: "Dining",
  parent_id: null,
  kind: "expense",
  is_essential: false,
  exclude_from_reports: false,
  color: null,
};

const INVEST: Category = {
  id: "cat-invest",
  name: "Investments",
  parent_id: null,
  kind: "transfer",
  is_essential: false,
  exclude_from_reports: false,
  color: null,
};

const MERCHANT: ManagedMerchant = {
  id: "m-1",
  name: "Blue Bottle",
  default_category_id: DINNER.id,
  category_name: "Dining",
  exclude_from_reports: false,
  transaction_count: 2,
};

function txn(overrides: Partial<Transaction>): Transaction {
  return {
    id: "t-1",
    account_id: "acct-1",
    posted_date: "2026-03-04",
    authorized_date: null,
    amount: -6.5,
    currency: "USD",
    merchant_id: MERCHANT.id,
    merchant_name: MERCHANT.name,
    payee: "BLUE BOTTLE COFFEE",
    original_description: "BLUE BOTTLE COFFEE 123",
    category_id: null,
    category_name: null,
    category_source: "none",
    split_count: 0,
    is_transfer: false,
    status: "posted",
    is_recurring: false,
    source_transaction_id: null,
    import_batch_id: null,
    notes: null,
    ...overrides,
  };
}

const ROWS = [
  txn({ id: "t-1" }),
  txn({
    id: "t-2",
    posted_date: "2026-03-11",
    amount: -4.75,
    payee: "BLUE BOTTLE 456",
    original_description: "BLUE BOTTLE 456",
  }),
];

function renderDialog() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <MerchantDetailDialog
          merchantId={MERCHANT.id}
          name={MERCHANT.name}
          start="2026-03-01"
          end="2026-03-31"
          onClose={() => undefined}
        />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

describe("MerchantDetailDialog", () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
    get.mockImplementation((path: string) => {
      if (path === "/categories") return Promise.resolve([DINNER]);
      if (path.startsWith("/merchants/")) return Promise.resolve(MERCHANT);
      if (path.startsWith("/transactions?")) return Promise.resolve(ROWS);
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    post.mockResolvedValue({
      merchant: MERCHANT,
      updated_transactions: 2,
      skipped_transactions: 0,
    });
  });

  it("lists the merchant's transactions for the selected period", async () => {
    renderDialog();
    expect((await screen.findAllByText("BLUE BOTTLE COFFEE 123")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("BLUE BOTTLE 456").length).toBeGreaterThan(0);
    expect(screen.getByText("Blue Bottle")).toBeTruthy();
    expect(get).toHaveBeenCalledWith(
      `/transactions?merchant_id=${MERCHANT.id}&start_date=2026-03-01&end_date=2026-03-31&limit=2000`,
    );
  });

  it("shows the statement text and account behind a transaction when expanded", async () => {
    get.mockImplementation((path: string) => {
      if (path === "/categories") return Promise.resolve([DINNER]);
      if (path === "/accounts")
        return Promise.resolve([{ id: "acct-1", name: "Blue Bottle Checking", type: "checking", subtype: null }]);
      if (path.startsWith("/merchants/"))
        return Promise.resolve({
          ...MERCHANT,
          first_seen: "2026-03-04",
          last_seen: "2026-03-11",
          period_transactions: 2,
          period_total: 11.25,
          uncategorized_transactions: 2,
          accounts: [{ id: "acct-1", name: "Blue Bottle Checking", transaction_count: 2, total: 11.25 }],
          descriptors: [{ text: "BLUE BOTTLE COFFEE 123", transaction_count: 2, last_seen: "2026-03-11" }],
        });
      if (path.startsWith("/transactions?")) return Promise.resolve(ROWS);
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });

    renderDialog();
    expect(await screen.findByText("How it appears on statements")).toBeTruthy();
    expect(screen.getAllByText(/Blue Bottle Checking/).length).toBeGreaterThan(0);

    fireEvent.click(screen.getAllByText("BLUE BOTTLE 456")[0]);

    expect(await screen.findByText("Statement text")).toBeTruthy();
    expect(screen.getByText("not categorized")).toBeTruthy();
    expect(screen.getAllByText(/Blue Bottle Checking/).length).toBeGreaterThan(1);
  });

  it("saves the merchant default without touching history by default", async () => {
    renderDialog();
    const saveButton = await screen.findByRole("button", { name: "Save category" });
    await waitFor(() => expect(saveButton.hasAttribute("disabled")).toBe(false));
    fireEvent.click(saveButton);
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post).toHaveBeenCalledWith(`/merchants/${MERCHANT.id}/categorize`, {
      category_id: DINNER.id,
      apply_existing: false,
    });
  });

  it("offers saving & investing categories so investments leave spending", async () => {
    get.mockImplementation((path: string) => {
      if (path === "/categories") return Promise.resolve([DINNER, INVEST]);
      if (path.startsWith("/merchants/"))
        return Promise.resolve({ ...MERCHANT, default_category_id: INVEST.id });
      if (path.startsWith("/transactions?")) return Promise.resolve(ROWS);
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    renderDialog();
    expect(await screen.findByText(/is a transfer category/)).toBeTruthy();
    expect(screen.getByText(/count as investing/)).toBeTruthy();
  });

  it("recategorizes the viewed period when asked", async () => {
    renderDialog();
    const saveButton = await screen.findByRole("button", { name: "Save category" });
    await waitFor(() => expect(saveButton.hasAttribute("disabled")).toBe(false));
    fireEvent.click(screen.getByLabelText(/Also recategorize existing transactions/));
    fireEvent.click(saveButton);
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post).toHaveBeenCalledWith(`/merchants/${MERCHANT.id}/categorize`, {
      category_id: DINNER.id,
      apply_existing: true,
      start_date: "2026-03-01",
      end_date: "2026-03-31",
    });
  });
});
