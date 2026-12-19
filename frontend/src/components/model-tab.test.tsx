import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ModelTab } from "@/components/model-tab";

const settings = (overrides: Record<string, unknown> = {}) => ({
  mock_mode: false,
  active: {
    id: "e1",
    name: "Lounge Mac mini",
    provider: "ollama",
    base_url: "http://localhost:11434",
    model: "qwen2.5:7b",
    temperature: 0.2,
    timeout_seconds: 120,
    is_active: true,
    has_api_key: false,
    source: "database",
  },
  config: {
    provider: "ollama",
    base_url: "http://localhost:11434",
    model: "qwen2.5:7b",
    temperature: 0.2,
    timeout_seconds: 120,
    source: "database",
    has_api_key: false,
  },
  endpoints: [
    {
      id: "e1",
      name: "Lounge Mac mini",
      provider: "ollama",
      base_url: "http://localhost:11434",
      model: "qwen2.5:7b",
      temperature: 0.2,
      timeout_seconds: 120,
      is_active: true,
      has_api_key: false,
    },
  ],
  providers: [
    { id: "openai_compatible", label: "OpenAI-compatible (LM Studio…)", hint: "http://localhost:1234/v1" },
    { id: "ollama", label: "Ollama (native API)", hint: "http://localhost:11434" },
  ],
  env_default: {
    provider: "ollama",
    base_url: "http://localhost:11434",
    model: "llama3.1",
    temperature: 0.2,
    timeout_seconds: 120,
    source: "environment",
    has_api_key: false,
  },
  ...overrides,
});

const get = vi.fn();
const post = vi.fn();

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ApiError: actual.ApiError,
    api: {
      get: (...args: unknown[]) => get(...args),
      post: (...args: unknown[]) => post(...args),
      patch: vi.fn(),
      del: vi.fn(),
    },
  };
});

function renderTab() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <ModelTab />
    </QueryClientProvider>,
  );
}

describe("ModelTab", () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it("names the model that is answering and lists saved servers", async () => {
    get.mockResolvedValue(settings());
    renderTab();

    await waitFor(() => expect(get).toHaveBeenCalledWith("/llm/settings"));
    // The name shows twice: once as the active model, once in the saved table.
    expect((await screen.findAllByText("Lounge Mac mini")).length).toBe(2);
    expect(screen.getByText("saved endpoint")).toBeTruthy();
    expect(screen.getByText(/env default: http:\/\/localhost:11434/i)).toBeTruthy();
  });

  it("warns when the analyst is running on mock replies", async () => {
    get.mockResolvedValue(
      settings({
        mock_mode: true,
        active: null,
        endpoints: [],
        config: { ...settings().config, source: "mock", model: "mock" },
      }),
    );
    renderTab();

    expect(await screen.findByText(/Mock mode is on/)).toBeTruthy();
    expect(screen.getByText(/Nothing saved yet/)).toBeTruthy();
  });

  it("shows why model discovery failed next to the button", async () => {
    const { ApiError } = await import("@/lib/api");
    get.mockResolvedValue(settings({ active: null, endpoints: [] }));
    post.mockRejectedValue(
      new ApiError(
        400,
        "Nothing accepted a connection at http://192.168.1.220:8889/v1/models " +
          "(host 192.168.1.220:8889), and the lookup is made by the Pecunia server",
      ),
    );
    const { fireEvent } = await import("@testing-library/react");
    renderTab();

    fireEvent.change(await screen.findByLabelText("Base URL"), {
      target: { value: "http://192.168.1.220:8889/v1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Find models" }));

    // The reason must appear in this card: on a phone the card above is off-screen.
    expect(await screen.findByText(/made by the Pecunia server/)).toBeTruthy();
  });
});
