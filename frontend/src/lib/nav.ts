import {
  ArrowLeftRight,
  Compass,
  Banknote,
  Inbox,
  ChartPie,
  LayoutDashboard,
  LineChart,
  Settings,
  Sparkles,
  TrendingUp,
  Upload,
  Wallet,
  type LucideIcon,
} from "lucide-react";

export interface NavItem {
  to: string;
  label: string;
  /** Short label for the mobile tab bar. */
  short?: string;
  icon: LucideIcon;
  end?: boolean;
  /** Words the command palette should also match. */
  keywords?: string[];
}

export interface NavGroup {
  label: string;
  items: NavItem[];
}

/**
 * Navigation is grouped by what the user is trying to do — see the numbers,
 * plan with them, or manage the data behind them — instead of one flat list of
 * nine equal-weight links.
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    label: "",
    items: [
      {
        to: "/",
        label: "Overview",
        icon: LayoutDashboard,
        end: true,
        keywords: ["dashboard", "home", "summary", "net worth"],
      },
      {
        to: "/triage",
        label: "Triage inbox",
        short: "Triage",
        icon: Inbox,
        keywords: ["inbox", "decisions", "uncategorized", "refunds", "alerts"],
      },
    ],
  },
  {
    label: "Plan",
    items: [
      { to: "/spending", label: "Spending", icon: ChartPie, keywords: ["expenses", "budget", "merchants"] },
      { to: "/net-worth", label: "Net worth", icon: TrendingUp, keywords: ["assets", "liabilities", "history"] },
      { to: "/cash-planning", label: "Cash planning", icon: Wallet, keywords: ["reserve", "runway", "emergency"] },
      { to: "/investments", label: "Investments", icon: LineChart, keywords: ["portfolio", "allocation", "drift"] },
      {
        to: "/advisor",
        label: "AI advisor",
        icon: Compass,
        keywords: ["advisor", "savings", "optimal", "risk", "allocation", "llm"],
      },
    ],
  },
  {
    label: "Activity",
    items: [
      {
        to: "/transactions",
        label: "Transactions",
        icon: ArrowLeftRight,
        keywords: ["ledger", "categorize", "payees", "search"],
      },
      { to: "/imports", label: "Import", short: "Import", icon: Upload, keywords: ["csv", "upload", "sync"] },
    ],
  },
  {
    label: "Tools",
    items: [
      { to: "/assistant", label: "AI assistant", short: "Assistant", icon: Sparkles, keywords: ["ask", "chat", "llm"] },
      { to: "/settings", label: "Settings", icon: Settings, keywords: ["accounts", "rules", "members", "model", "backup"] },
    ],
  },
];

export const ALL_NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((group) => group.items);

/** Four destinations plus a "More" sheet on small screens. */
export const MOBILE_TABS: NavItem[] = [
  ALL_NAV_ITEMS[0],
  ALL_NAV_ITEMS.find((i) => i.to === "/spending")!,
  ALL_NAV_ITEMS.find((i) => i.to === "/transactions")!,
  ALL_NAV_ITEMS.find((i) => i.to === "/assistant")!,
];

const ICONS: Record<string, LucideIcon> = { cash: Banknote };

/** Icon for an account type, used by the sidebar account rail. */
export function accountIcon(type: string): LucideIcon {
  const normalized = type.toLowerCase();
  if (normalized.includes("brokerage") || normalized.includes("investment")) return LineChart;
  if (normalized.includes("credit") || normalized.includes("loan")) return ArrowLeftRight;
  if (normalized.includes("savings") || normalized.includes("deposit")) return Wallet;
  return ICONS.cash ?? Wallet;
}
