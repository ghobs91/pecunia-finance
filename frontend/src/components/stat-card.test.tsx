import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { StatCard } from "@/components/stat-card";

describe("StatCard", () => {
  it("renders title and value", () => {
    render(<StatCard title="Net worth" value="$1,234.00" sub="as of today" />);
    expect(screen.getByText("Net worth")).toBeInTheDocument();
    expect(screen.getByText("$1,234.00")).toBeInTheDocument();
    expect(screen.getByText("as of today")).toBeInTheDocument();
  });

  it("shows a skeleton while loading", () => {
    render(<StatCard title="Loading" value="hidden" loading />);
    expect(screen.queryByText("hidden")).not.toBeInTheDocument();
  });
});
