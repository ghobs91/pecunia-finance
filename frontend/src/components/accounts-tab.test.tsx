import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AccountsTab } from "@/components/accounts-tab";
import type { Account, Institution } from "@/lib/types";

const get = vi.fn();
const patch = vi.fn();
vi.mock("@/lib/api", () => ({
  api: {
    get: (...args: unknown[]) => get(...args),
    patch: (...args: unknown[]) => patch(...args),
    put: vi.fn(),
    post: vi.fn(),
    del: vi.fn(),
  },
}));

const PNC: Institution = {
  id: "inst-pnc",
  name: "PNC Bank",
  website: null,
  connector_type: "simplefin",
  parent_institution_id: null,
  is_active: true,
};

const ALLY: Institution = {
  id: "inst-ally",
  name: "Ally Bank",
  website: null,
  connector_type: "simplefin",
  parent_institution_id: "inst-pnc",
  is_active: true,
};

const ACCOUNT: Account = {
  id: "acct-1",
  household_id: "hh-1",
  institution_id: "inst-pnc",
  institution_name: "PNC Bank",
  name: "Bond Account",
  type: "other_asset",
  subtype: null,
  currency: "USD",
  account_number_last4: "7734",
  source_account_id: "ACT-916836e8-1832",
  current_balance: 27089.03,
  is_active: true,
  exclude_from_reports: false,
  opened_at: null,
  closed_at: null,
  masked_number: "",
};

function renderTab(accounts: Account[] = [ACCOUNT]) {
  get.mockImplementation((path: string) =>
    Promise.resolve(path === "/institutions" ? [PNC, ALLY] : accounts),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AccountsTab />
    </QueryClientProvider>,
  );
}

describe("AccountsTab", () => {
  beforeEach(() => {
    get.mockReset();
    patch.mockReset();
    patch.mockResolvedValue(ACCOUNT);
  });

  it("shows the institution each account actually belongs to", async () => {
    renderTab();

    expect(await screen.findByText("Bond Account")).toBeInTheDocument();
    expect(screen.getByText("PNC Bank")).toBeInTheDocument();
    expect(screen.getByText("other asset")).toBeInTheDocument();
    expect(screen.getByText("•••7734")).toBeInTheDocument();
  });

  it("saves a corrected name, type and institution — only the changed fields", async () => {
    renderTab();

    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));

    fireEvent.change(screen.getByLabelText("Account name"), { target: { value: "Joint Brokerage" } });
    fireEvent.change(screen.getByLabelText("Account type"), { target: { value: "brokerage" } });
    fireEvent.change(screen.getByLabelText("Account institution"), { target: { value: "inst-ally" } });

    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith("/accounts/acct-1", {
        name: "Joint Brokerage",
        type: "brokerage",
        institution_id: "inst-ally",
      }),
    );
  });

  it("will not save a blank name", async () => {
    renderTab();

    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(screen.getByLabelText("Account name"), { target: { value: "   " } });

    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });
});
