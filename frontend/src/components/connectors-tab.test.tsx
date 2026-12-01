import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ConnectorsTab } from "@/components/connectors-tab";
import type { ConnectorStatus, Institution } from "@/lib/types";

const get = vi.fn();
vi.mock("@/lib/api", () => ({ api: { get: (...args: unknown[]) => get(...args), put: vi.fn(), post: vi.fn(), del: vi.fn() } }));

const CSV_INSTITUTION: Institution = {
  id: "inst-1",
  household_id: "hh-1",
  name: "Example Community Bank",
  connector_type: "csv",
  website: null,
  created_at: "2026-01-01T00:00:00Z",
} as unknown as Institution;

const STATUS: ConnectorStatus = {
  institution_id: "inst-1",
  connector: "csv",
  configured: false,
  supported: false,
  credential: null,
  last_sync: null,
} as unknown as ConnectorStatus;

function renderTab() {
  get.mockImplementation((path: string) =>
    Promise.resolve(path.includes("connector-status") ? STATUS : [CSV_INSTITUTION]),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ConnectorsTab />
    </QueryClientProvider>,
  );
}

describe("ConnectorsTab", () => {
  it("offers the setup-token field for an institution created for CSV imports", async () => {
    renderTab();

    expect(await screen.findByText("Example Community Bank")).toBeInTheDocument();
    expect(screen.getByLabelText("SimpleFIN setup token or access URL")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save & connect" })).toBeDisabled();
  });

  it("reports which credential the server holds without exposing it", async () => {
    get.mockImplementation((path: string) =>
      Promise.resolve(
        path.includes("connector-status")
          ? { ...STATUS, connector: "simplefin", configured: true, credential: "access_url" }
          : [{ ...CSV_INSTITUTION, connector_type: "simplefin" }],
      ),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <ConnectorsTab />
      </QueryClientProvider>,
    );

    expect(await screen.findByText(/claimed access URL/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sync now" })).toBeEnabled();
  });
});
