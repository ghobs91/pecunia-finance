import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowRightLeft,
  Eye,
  EyeOff,
  LogOut,
  Moon,
  Search,
  Settings,
  SunMedium,
  Tag,
  Wallet,
} from "lucide-react";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from "@/components/ui/command";
import { useAuth } from "@/lib/auth";
import { usePrivacy } from "@/lib/privacy";
import { useTheme } from "@/lib/theme";
import { useAccounts, visibleAccounts } from "@/lib/queries";
import { useHotkey, modKey } from "@/lib/hotkeys";
import { fmtMoney } from "@/lib/format";
import { accountIcon, ALL_NAV_ITEMS } from "@/lib/nav";
import { emitUiEvent, UI_EVENT } from "@/lib/ui-events";

/**
 * ⌘K command palette: every destination, every account, and the handful of
 * global actions (theme, privacy, categorize, sign out) reachable from one
 * keystroke. Typing also offers a full-text transaction search.
 */
export function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const navigate = useNavigate();
  const { cycle, mode } = useTheme();
  const { masked, toggle } = usePrivacy();
  const { logout } = useAuth();
  const accounts = useAccounts();
  const queryClient = useQueryClient();

  useHotkey({ key: "k", meta: true }, () => setOpen((prev) => !prev));

  useEffect(() => {
    const onOpen = () => setOpen(true);
    window.addEventListener(UI_EVENT.command, onOpen);
    return () => window.removeEventListener(UI_EVENT.command, onOpen);
  }, []);

  useEffect(() => {
    if (!open) setQuery("");
  }, [open]);

  const run = (action: () => void) => {
    setOpen(false);
    // Let the dialog finish closing before the navigation paints.
    requestAnimationFrame(action);
  };

  const navItems = ALL_NAV_ITEMS.filter((item) => item.to !== "/settings");
  const accountList = useMemo(() => visibleAccounts(accounts.data), [accounts.data]);
  const trimmed = query.trim();

  return (
    <CommandDialog open={open} onOpenChange={setOpen} label="Command palette">
      <CommandInput
        value={query}
        onValueChange={setQuery}
        placeholder="Search pages, accounts, transactions…"
        aria-label="Search pages, accounts and transactions"
      />
      <CommandList>
        <CommandEmpty>Nothing matches “{trimmed}”.</CommandEmpty>

        {trimmed.length > 1 && (
          <CommandGroup heading="Transactions">
            <CommandItem
              value={`search transactions ${trimmed}`}
              onSelect={() => run(() => navigate(`/transactions?q=${encodeURIComponent(trimmed)}`))}
            >
              <Search className="h-4 w-4 text-muted-foreground" />
              <span>
                Find transactions matching <span className="font-medium">“{trimmed}”</span>
              </span>
            </CommandItem>
          </CommandGroup>
        )}

        <CommandGroup heading="Go to">
          {navItems.map((item) => (
            <CommandItem
              key={item.to}
              value={`${item.label} ${item.keywords?.join(" ") ?? ""}`}
              onSelect={() => run(() => navigate(item.to))}
            >
              <item.icon className="h-4 w-4 text-muted-foreground" />
              {item.label}
            </CommandItem>
          ))}
        </CommandGroup>

        {accountList.length > 0 && (
          <CommandGroup heading="Accounts">
            {accountList.map((account) => {
              const Icon = accountIcon(account.type);
              return (
                <CommandItem
                  key={account.id}
                  value={`${account.name} account`}
                  onSelect={() => run(() => navigate(`/transactions?account_id=${account.id}`))}
                >
                  <Icon className="h-4 w-4 text-muted-foreground" />
                  <span className="truncate">{account.name}</span>
                  <CommandShortcut>
                    <span data-money>{fmtMoney(account.current_balance)}</span>
                  </CommandShortcut>
                </CommandItem>
              );
            })}
          </CommandGroup>
        )}

        <CommandSeparator />

        <CommandGroup heading="Actions">
          <CommandItem value="categorize uncategorized transactions tag" onSelect={() => run(() => emitUiEvent(UI_EVENT.quickCategorize))}>
            <Tag className="h-4 w-4 text-muted-foreground" />
            Categorize uncategorized
            <CommandShortcut>⌥C</CommandShortcut>
          </CommandItem>
          <CommandItem
            value="import csv upload sync"
            onSelect={() => run(() => navigate("/imports"))}
          >
            <ArrowRightLeft className="h-4 w-4 text-muted-foreground" />
            Import transactions
          </CommandItem>
          <CommandItem
            value="accounts settings manage"
            onSelect={() => run(() => navigate("/settings?tab=accounts"))}
          >
            <Wallet className="h-4 w-4 text-muted-foreground" />
            Manage accounts
          </CommandItem>
          <CommandItem value="theme dark light appearance" onSelect={() => cycle()}>
            {mode === "dark" ? <Moon className="h-4 w-4 text-muted-foreground" /> : <SunMedium className="h-4 w-4 text-muted-foreground" />}
            Theme: <span className="font-medium">{mode}</span>
            <CommandShortcut>switch</CommandShortcut>
          </CommandItem>
          <CommandItem
            value="privacy hide balances mask amounts"
            onSelect={() => {
              toggle();
              setOpen(false);
            }}
          >
            {masked ? <EyeOff className="h-4 w-4 text-muted-foreground" /> : <Eye className="h-4 w-4 text-muted-foreground" />}
            {masked ? "Show balances" : "Hide balances"}
          </CommandItem>
          <CommandItem value="settings" onSelect={() => run(() => navigate("/settings"))}>
            <Settings className="h-4 w-4 text-muted-foreground" />
            Settings
          </CommandItem>
          <CommandItem
            value="sign out log out"
            onSelect={() => {
              queryClient.clear();
              void logout();
            }}
          >
            <LogOut className="h-4 w-4 text-muted-foreground" />
            Sign out
          </CommandItem>
        </CommandGroup>
      </CommandList>
      <div className="flex items-center gap-3 border-t px-3 py-2 text-2xs text-muted-foreground">
        <span className="flex items-center gap-1">
          <span className="kbd">↑</span>
          <span className="kbd">↓</span> navigate
        </span>
        <span className="flex items-center gap-1">
          <span className="kbd">↵</span> open
        </span>
        <span className="flex items-center gap-1">
          <span className="kbd">Esc</span> close
        </span>
        <span className="ml-auto flex items-center gap-1">
          <span className="kbd">{modKey}</span>
          <span className="kbd">K</span>
        </span>
      </div>
    </CommandDialog>
  );
}
