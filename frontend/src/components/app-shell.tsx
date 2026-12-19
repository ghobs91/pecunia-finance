import { useEffect, useState } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import {
  ChevronDown,
  Eye,
  EyeOff,
  ChevronsLeft,
  ChevronsRight,
  LogOut,
  Menu as MenuIcon,
  Moon,
  MonitorSmartphone,
  MoreHorizontal,
  Search,
  Sparkles,
  SunMedium,
  Tag,
  X,
} from "lucide-react";
import { useAuth } from "@/lib/auth";
import { usePrivacy } from "@/lib/privacy";
import { useTheme } from "@/lib/theme";
import { useAccounts, visibleAccounts } from "@/lib/queries";
import { fmtMoney } from "@/lib/format";
import { accountIcon, ALL_NAV_ITEMS, MOBILE_TABS, NAV_GROUPS, type NavItem } from "@/lib/nav";
import { modKey } from "@/lib/hotkeys";
import { emitUiEvent, UI_EVENT } from "@/lib/ui-events";
import { cn } from "@/lib/utils";
import { DateRangePicker } from "@/components/date-range-picker";
import { CommandPalette } from "@/components/command-palette";
import { InstallPrompt } from "@/components/install-prompt";
import { OfflineBanner } from "@/components/pwa-status";
import { PullToRefresh } from "@/components/pull-to-refresh";
import { QuickCategorize } from "@/components/quick-categorize";
import { Menu, MenuItem, MenuLabel, MenuSeparator } from "@/components/ui/menu";
import { Button } from "@/components/ui/button";

const SIDEBAR_KEY = "pecunia.sidebar";

/**
 * Mobile tab styling lives in one place so the router links and the "More"
 * button cannot drift apart. The active tab is a frosted pill floating inside
 * the glass pane rather than a flat highlight on the bar itself.
 */
const MOBILE_TAB_CLASS =
  "group relative flex h-[52px] flex-1 flex-col items-center justify-center gap-0.5 rounded-[22px] text-[10px] leading-none transition-all duration-300 ease-out active:scale-[0.96] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const MOBILE_TAB_ACTIVE =
  "bg-white/85 text-foreground ring-1 ring-black/[0.04] shadow-[0_1px_2px_rgba(2,6,23,0.12),0_6px_16px_-6px_rgba(2,6,23,0.42),inset_0_1px_0_rgba(255,255,255,1)] dark:bg-white/[0.2] dark:ring-white/[0.14] dark:shadow-[0_1px_2px_rgba(0,0,0,0.5),inset_0_1px_0_rgba(255,255,255,0.28)]";
const MOBILE_TAB_IDLE = "text-muted-foreground hover:bg-white/40 hover:text-foreground dark:hover:bg-white/[0.06]";

/** Pages that are driven by the shared date range. */
const DATED_ROUTES = ["/", "/spending", "/net-worth", "/cash-planning"];

function useCollapsed() {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(SIDEBAR_KEY) === "collapsed");
  useEffect(() => {
    localStorage.setItem(SIDEBAR_KEY, collapsed ? "collapsed" : "expanded");
  }, [collapsed]);
  return [collapsed, setCollapsed] as const;
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const location = useLocation();
  const [collapsed, setCollapsed] = useCollapsed();
  const [drawerOpen, setDrawerOpen] = useState(false);

  // Close the mobile drawer whenever the route changes.
  useEffect(() => {
    setDrawerOpen(false);
  }, [location.pathname]);

  useEffect(() => {
    if (!drawerOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDrawerOpen(false);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [drawerOpen]);

  const current = ALL_NAV_ITEMS.find((item) =>
    item.end ? location.pathname === item.to : location.pathname.startsWith(item.to),
  );
  const showDateRange = DATED_ROUTES.some((route) =>
    route === "/" ? location.pathname === "/" : location.pathname.startsWith(route),
  );

  return (
    <div className="min-h-screen bg-background">
      <CommandPalette />
      <QuickCategorize />

      {/* Desktop sidebar */}
      <aside
        className={cn(
          "fixed inset-y-0 start-0 z-40 hidden flex-col border-e border-sidebar-border bg-sidebar text-sidebar-foreground transition-[width] duration-200 ease-out md:flex",
          collapsed ? "w-16" : "w-60",
        )}
      >
        <div className={cn("flex h-14 shrink-0 items-center gap-2 px-3", collapsed && "justify-center px-0")}>
          <Link to="/" className="flex min-w-0 items-center gap-2" aria-label="Pecunia home">
            <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-primary text-sm font-bold text-primary-foreground">
              P
            </span>
            {!collapsed && (
              <span className="min-w-0">
                <span className="block truncate text-sm font-semibold leading-tight">Pecunia</span>
                <span className="block truncate text-2xs text-sidebar-muted">Household finance</span>
              </span>
            )}
          </Link>
          {!collapsed && (
            <button
              type="button"
              onClick={() => setCollapsed(true)}
              className="ms-auto grid h-7 w-7 place-items-center rounded-md text-sidebar-muted hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
              aria-label="Collapse sidebar"
            >
              <ChevronsLeft className="h-4 w-4" />
            </button>
          )}
        </div>

        <div className={cn("pb-1", collapsed ? "px-2" : "px-2")}>
          <button
            type="button"
            onClick={() => emitUiEvent(UI_EVENT.command)}
            className={cn(
              "flex w-full items-center gap-2 rounded-md border border-sidebar-border bg-background/60 px-2 py-1.5 text-xs text-sidebar-muted transition-colors hover:border-sidebar-muted/40 hover:text-sidebar-foreground",
              collapsed && "justify-center px-0",
            )}
            aria-label={`Search — ${modKey}K`}
          >
            <Search className="h-3.5 w-3.5 shrink-0" />
            {!collapsed && (
              <>
                <span className="truncate">Search…</span>
                <kbd className="ms-auto rounded border border-sidebar-border px-1 font-mono text-[10px]">
                  {modKey}K
                </kbd>
              </>
            )}
          </button>
        </div>

        <nav aria-label="Main" className="scrollbar-thin flex-1 overflow-y-auto overflow-x-hidden px-2 py-2">
          {NAV_GROUPS.map((group) => (
            <div key={group.label || "root"} className={group.label ? "mt-4 first:mt-0" : ""}>
              {group.label && !collapsed && (
                <p className="mb-1 px-2 text-2xs font-medium tracking-wide text-sidebar-muted uppercase">
                  {group.label}
                </p>
              )}
              {group.label && collapsed && (
                <div className="mx-auto my-2 h-px w-6 bg-sidebar-border" role="presentation" />
              )}
              <ul className="space-y-0.5">
                {group.items.map((item) => (
                  <li key={item.to}>
                    <NavItemLink item={item} collapsed={collapsed} />
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </nav>

        <AccountRail collapsed={collapsed} />
        <UserMenu collapsed={collapsed} />
      </aside>

      {/* Mobile drawer */}
      {drawerOpen && (
        <div className="fixed inset-0 z-50 md:hidden">
          <button
            type="button"
            aria-label="Close navigation"
            className="absolute inset-0 bg-black/50"
            onClick={() => setDrawerOpen(false)}
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Navigation"
            className="absolute inset-y-0 start-0 flex w-[82%] max-w-72 flex-col border-e border-sidebar-border bg-sidebar text-sidebar-foreground"
          >
            <div className="flex h-14 items-center gap-2 px-3">
              <span className="grid h-8 w-8 place-items-center rounded-lg bg-primary text-sm font-bold text-primary-foreground">
                P
              </span>
              <span className="text-sm font-semibold">Pecunia</span>
              <button
                type="button"
                onClick={() => setDrawerOpen(false)}
                className="ms-auto grid h-8 w-8 place-items-center rounded-md hover:bg-sidebar-accent"
                aria-label="Close navigation"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <button
              type="button"
              onClick={() => {
                setDrawerOpen(false);
                emitUiEvent(UI_EVENT.command);
              }}
              className="mx-2 mb-2 flex items-center gap-2 rounded-md border border-sidebar-border px-2 py-2 text-sm text-sidebar-muted"
            >
              <Search className="h-4 w-4" /> Search everything
            </button>
            <nav aria-label="Main" className="scrollbar-thin flex-1 overflow-y-auto px-2 pb-3">
              {NAV_GROUPS.map((group) => (
                <div key={group.label || "root"} className={group.label ? "mt-3" : ""}>
                  {group.label && (
                    <p className="mb-1 px-2 text-2xs font-medium tracking-wide text-sidebar-muted uppercase">
                      {group.label}
                    </p>
                  )}
                  <ul className="space-y-0.5">
                    {group.items.map((item) => (
                      <li key={item.to}>
                        <NavItemLink item={item} collapsed={false} onNavigate={() => setDrawerOpen(false)} />
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </nav>
            <AccountRail collapsed={false} />
            <UserMenu collapsed={false} />
          </div>
        </div>
      )}

      <div
        className={cn(
          "flex min-h-screen flex-col transition-[padding] duration-200",
          collapsed ? "md:ps-16" : "md:ps-60",
        )}
      >
        <OfflineBanner />
        <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-2 border-b bg-background/85 px-3 backdrop-blur supports-[backdrop-filter]:bg-background/70 sm:px-4">
          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            className="grid h-9 w-9 place-items-center rounded-md border hover:bg-accent md:hidden"
            aria-label="Open navigation"
          >
            <MenuIcon className="h-4 w-4" />
          </button>
          {collapsed && (
            <button
              type="button"
              onClick={() => setCollapsed(false)}
              className="hidden h-8 w-8 place-items-center rounded-md text-muted-foreground hover:bg-accent md:grid"
              aria-label="Expand sidebar"
            >
              <ChevronsRight className="h-4 w-4" />
            </button>
          )}

          <div className="flex min-w-0 items-center gap-2">
            <span className="truncate text-sm font-medium">{current?.label ?? "Pecunia"}</span>
            <span className="hidden text-2xs text-muted-foreground sm:inline" aria-hidden="true">
              /
            </span>
            <span className="hidden truncate text-2xs text-muted-foreground sm:inline">Household</span>
          </div>

          <div className="ms-auto flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => emitUiEvent(UI_EVENT.command)}
              className="hidden items-center gap-2 rounded-md border px-2 py-1.5 text-xs text-muted-foreground hover:bg-accent hover:text-foreground sm:flex"
              aria-label={`Search — ${modKey}K`}
            >
              <Search className="h-3.5 w-3.5" />
              <span className="hidden lg:inline">Search</span>
              <kbd className="kbd hidden lg:inline-flex">{modKey}K</kbd>
            </button>
            <button
              type="button"
              onClick={() => emitUiEvent(UI_EVENT.quickCategorize)}
              className="hidden items-center gap-1.5 rounded-md border px-2 py-1.5 text-xs text-muted-foreground hover:bg-accent hover:text-foreground lg:flex"
              aria-label="Categorize uncategorized transactions"
            >
              <Tag className="h-3.5 w-3.5" />
              Triage
            </button>
            {showDateRange && <DateRangePicker />}
            <PrivacyToggle />
            <ThemeToggle />
            <Button variant="outline" size="sm" asChild className="hidden xl:inline-flex">
              <Link to="/assistant">
                <Sparkles className="h-3.5 w-3.5" /> Ask
              </Link>
            </Button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1440px] flex flex-1 flex-col px-3.5 py-4 pb-28 sm:px-5 sm:py-6 md:pb-8">
          <PullToRefresh>{children}</PullToRefresh>
        </main>
      </div>

      {/* Mobile tab bar — a floating pane of liquid glass, not an edge-to-edge bar. */}
      <nav
        aria-label="Primary"
        className="pointer-events-none fixed inset-x-0 bottom-0 z-30 px-3 pb-[max(env(safe-area-inset-bottom),0.5rem)] md:hidden"
      >
        <div className="liquid-glass pointer-events-auto mx-auto flex w-full max-w-md items-stretch gap-0.5 overflow-hidden rounded-[28px] p-1.5">
          {MOBILE_TABS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => cn(MOBILE_TAB_CLASS, isActive ? MOBILE_TAB_ACTIVE : MOBILE_TAB_IDLE)}
            >
              {({ isActive }) => (
                <>
                  <item.icon
                    className={cn(
                      "h-[21px] w-[21px] transition-transform duration-300 group-active:scale-90",
                      isActive && "text-primary",
                    )}
                    aria-hidden="true"
                  />
                  <span className={cn(isActive && "font-medium")}>{item.short ?? item.label}</span>
                </>
              )}
            </NavLink>
          ))}
          <button
            type="button"
            onClick={() => setDrawerOpen(true)}
            className={cn(MOBILE_TAB_CLASS, MOBILE_TAB_IDLE)}
          >
            <MoreHorizontal className="h-[21px] w-[21px] transition-transform duration-300 group-active:scale-90" aria-hidden="true" />
            <span>More</span>
          </button>
        </div>
      </nav>

      <InstallPrompt />
    </div>
  );
}

function NavItemLink({
  item,
  collapsed,
  onNavigate,
}: {
  item: NavItem;
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  return (
    <NavLink
      to={item.to}
      end={item.end}
      onClick={onNavigate}
      title={collapsed ? item.label : undefined}
      className={({ isActive }) =>
        cn(
          "group relative flex items-center gap-2.5 rounded-md py-1.5 text-sm transition-colors",
          collapsed ? "justify-center px-0" : "px-2",
          isActive
            ? "bg-sidebar-accent font-medium text-sidebar-accent-foreground"
            : "text-sidebar-muted hover:bg-sidebar-accent/60 hover:text-sidebar-foreground",
        )
      }
    >
      {({ isActive }) => (
        <>
          {/* Accent bar marks the active row without shifting the label. */}
          <span
            aria-hidden="true"
            className={cn(
              "absolute inset-y-1.5 start-0 w-[3px] rounded-full bg-primary transition-opacity",
              isActive ? "opacity-100" : "opacity-0",
            )}
          />
          <item.icon className="h-4 w-4 shrink-0" aria-hidden="true" />
          {!collapsed && <span className="truncate">{item.label}</span>}
          {collapsed && <span className="sr-only">{item.label}</span>}
        </>
      )}
    </NavLink>
  );
}

function AccountRail({ collapsed }: { collapsed: boolean }) {
  const accounts = useAccounts();
  const [expanded, setExpanded] = useState(false);
  const list = visibleAccounts(accounts.data);
  if (list.length === 0) return null;

  const shown = expanded ? list : list.slice(0, 3);
  const hidden = list.length - shown.length;

  if (collapsed) {
    return (
      <div className="border-t border-sidebar-border px-2 py-2">
        <Link
          to="/settings?tab=accounts"
          className="grid h-9 w-full place-items-center rounded-md text-sidebar-muted hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
          title={`${list.length} accounts`}
        >
          <span className="text-2xs font-medium">{list.length}</span>
        </Link>
      </div>
    );
  }

  return (
    <div className="border-t border-sidebar-border px-2 py-2">
      <div className="mb-1 flex items-center justify-between px-2">
        <span className="text-2xs font-medium tracking-wide text-sidebar-muted uppercase">Accounts</span>
        <Link
          to="/settings?tab=accounts"
          className="text-2xs text-sidebar-muted underline underline-offset-2 hover:text-sidebar-foreground"
        >
          Manage
        </Link>
      </div>
      <ul className="space-y-0.5">
        {shown.map((account) => {
          const Icon = accountIcon(account.type);
          return (
            <li key={account.id}>
              <Link
                to={`/transactions?account_id=${account.id}`}
                className="flex items-center gap-2 rounded-md px-2 py-1 text-xs text-sidebar-muted transition-colors hover:bg-sidebar-accent/60 hover:text-sidebar-foreground"
              >
                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate">{account.name}</span>
                <span
                  data-money
                  className={cn(
                    "shrink-0 tabular-nums",
                    (account.current_balance ?? 0) < 0 ? "text-negative" : "text-sidebar-foreground",
                  )}
                >
                  {fmtMoney(account.current_balance, 0)}
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
      {(hidden > 0 || expanded) && (
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          className="mt-1 flex w-full items-center gap-1 rounded-md px-2 py-1 text-2xs text-sidebar-muted hover:bg-sidebar-accent/60 hover:text-sidebar-foreground"
        >
          <ChevronDown className={cn("h-3 w-3 transition-transform", expanded && "rotate-180")} />
          {expanded ? "Show fewer" : `${hidden} more`}
        </button>
      )}
    </div>
  );
}

function UserMenu({ collapsed }: { collapsed: boolean }) {
  const { user, logout } = useAuth();
  const { mode, setMode } = useTheme();
  const { masked, toggle } = usePrivacy();
  if (!user) return null;

  const initials = (user.display_name || user.email)
    .split(/\s+/)
    .map((part) => part[0])
    .filter(Boolean)
    .slice(0, 2)
    .join("")
    .toUpperCase();

  return (
    <div className="border-t border-sidebar-border p-2">
      <Menu
        label="Account"
        align="start"
        className="bottom-full mb-1 mt-0 w-56"
        trigger={(props) => (
          <button
            {...props}
            type="button"
            className={cn(
              "flex w-full items-center gap-2 rounded-md py-1.5 text-start text-xs hover:bg-sidebar-accent",
              collapsed ? "justify-center px-0" : "px-2",
            )}
            aria-label={`Account menu for ${user.display_name}`}
          >
            <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-sidebar-accent text-2xs font-semibold">
              {initials || "P"}
            </span>
            {!collapsed && (
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium leading-tight">{user.display_name}</span>
                <span className="block truncate text-2xs capitalize text-sidebar-muted">{user.role}</span>
              </span>
            )}
          </button>
        )}
      >
        {(close) => (
          <>
            <MenuLabel>{user.email}</MenuLabel>
            <MenuSeparator />
            <MenuLabel>Appearance</MenuLabel>
            <MenuItem
              checked={mode === "light"}
              onSelect={() => {
                setMode("light");
                close();
              }}
            >
              <SunMedium className="h-3.5 w-3.5" /> Light
            </MenuItem>
            <MenuItem
              checked={mode === "dark"}
              onSelect={() => {
                setMode("dark");
                close();
              }}
            >
              <Moon className="h-3.5 w-3.5" /> Dark
            </MenuItem>
            <MenuItem
              checked={mode === "system"}
              onSelect={() => {
                setMode("system");
                close();
              }}
            >
              <MonitorSmartphone className="h-3.5 w-3.5" /> System
            </MenuItem>
            <MenuSeparator />
            <MenuItem
              checked={masked}
              onSelect={() => {
                toggle();
                close();
              }}
            >
              <EyeOff className="h-3.5 w-3.5" /> Hide balances
            </MenuItem>
            <MenuSeparator />
            <MenuItem onSelect={() => void logout()}>
              <LogOut className="h-3.5 w-3.5" /> Sign out
            </MenuItem>
          </>
        )}
      </Menu>
    </div>
  );
}

function PrivacyToggle() {
  const { masked, toggle } = usePrivacy();
  return (
    <button
      type="button"
      onClick={toggle}
      aria-pressed={masked}
      aria-label={masked ? "Show balances" : "Hide balances"}
      title={masked ? "Show balances" : "Hide balances"}
      className={cn(
        "grid h-8 w-8 place-items-center rounded-md border text-muted-foreground transition-colors hover:bg-accent hover:text-foreground",
        masked && "border-primary/40 bg-primary/10 text-primary",
      )}
    >
      {masked ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
    </button>
  );
}

function ThemeToggle() {
  const { mode, cycle, resolved } = useTheme();
  const Icon = mode === "system" ? MonitorSmartphone : resolved === "dark" ? Moon : SunMedium;
  return (
    <button
      type="button"
      onClick={cycle}
      aria-label={`Theme: ${mode}. Switch theme`}
      title={`Theme: ${mode}`}
      className="grid h-8 w-8 place-items-center rounded-md border text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
    >
      <Icon className="h-4 w-4" />
    </button>
  );
}
