import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { Markdown } from "@/components/markdown";

/**
 * Fixture is a real advisor narrative shape: `##` sections, `**label:**`
 * bullets, an indented sub-list and numbered questions. Before the renderer
 * understood inline markers this text showed literal `**` and flattened the
 * sub-bullets into the parent list.
 */
const NARRATIVE = `## What the ledger shows

- **Cash Position:** Checking is $13,541.57 against a target of $14,520.51 (a $978.94 gap). High-yield savings is $104,076.38 against a target of $87,123.06 (an $16,953.32 surplus).
- **Account Allocation:** Current balances are Checking ($13,541.57), High-Yield Savings ($104,076.38), Taxable S&P 500 Index ($28,033.81), and Retirement ($155,019.50).
- **Recurring Charges:** No recurring discretionary charges were detected in the last 12 months.

## What the data supports

- **Return Assumption:** The projection uses a historical geometric real CAGR of 6.88% with a worst year of -31.13%.
- **Tax Breaks:**
  - **Child Tax Credit (IRC 24):** High confidence match based on 1 dependent; estimated savings $2,200.
  - **401(k) Contribution Limit (IRC 402(g)):** Medium confidence; deferring up to $24,500 could save ~$5,880 in tax at the top rate.

## Questions to confirm

1. Is the measured monthly income of ~$27k stable enough to sustain the $12,004/mo surplus allocation?
2. Does your employer plan allow for "Mega Backdoor Roth" contributions (after-tax 401(k) to Roth conversion)?
3. What is your filing status and state of residence to confirm SALT deduction and state tax break eligibility?
`;

function renderText(text: string) {
  return render(<Markdown text={text} />).container;
}

describe("Markdown", () => {
  it("renders bold labels as elements instead of literal asterisks", () => {
    const container = renderText(NARRATIVE);
    expect(container.textContent).not.toContain("**");
    const strong = Array.from(container.querySelectorAll("strong")).map((el) => el.textContent);
    expect(strong).toContain("Cash Position:");
    expect(strong).toContain("Return Assumption:");
  });

  it("keeps sections as headings and does not leak the ## marker", () => {
    const container = renderText(NARRATIVE);
    expect(container.querySelectorAll("h3")).toHaveLength(3);
    expect(container.textContent).not.toContain("##");
    expect(container.querySelector("h3")?.textContent).toBe("What the ledger shows");
  });

  it("nests indented bullets under their parent item", () => {
    const container = renderText(NARRATIVE);
    const nested = container.querySelectorAll("ul ul");
    expect(nested).toHaveLength(1);
    expect(nested[0].querySelectorAll("li")).toHaveLength(2);
    const parent = nested[0].closest("li");
    expect(parent?.querySelector(":scope > strong, :scope > * > strong")?.textContent).toBe("Tax Breaks:");
  });

  it("renders numbered questions as an ordered list", () => {
    const container = renderText(NARRATIVE);
    const ordered = container.querySelectorAll("ol");
    expect(ordered).toHaveLength(1);
    expect(ordered[0].querySelectorAll("li")).toHaveLength(3);
  });

  it("joins wrapped source lines into one paragraph instead of one per line", () => {
    const container = renderText("A line that\nwraps onto the next\n\nand a second paragraph.");
    const paragraphs = Array.from(container.querySelectorAll("p")).map((el) => el.textContent);
    expect(paragraphs).toEqual(["A line that wraps onto the next", "and a second paragraph."]);
  });

  it("supports inline code, italics and links", () => {
    const container = renderText("Call `run review` and read *allocation only* at [the plan](/plan).");
    expect(container.querySelector("code")?.textContent).toBe("run review");
    expect(container.querySelector("em")?.textContent).toBe("allocation only");
    const link = container.querySelector("a");
    expect(link?.getAttribute("href")).toBe("/plan");
    expect(link?.getAttribute("rel")).toBe("noreferrer");
  });
});
