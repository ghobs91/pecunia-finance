import { useState } from "react";
import {
  LayoutDashboard,
  ReceiptText,
  Landmark,
  PiggyBank,
  TrendingUp,
  ListOrdered,
  Upload,
  MessageSquareText,
  Settings,
  LogOut,
} from "lucide-react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "@/lib/auth";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { DateRangePicker } from "@/components/date-range-picker";

const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/spending", label: "Spending", icon: ReceiptText },
  { to: "/net-worth", label: "Net worth", icon: Landmark },
  { to: "/cash-planning", label: "Cash planning", icon: PiggyBank },
  { to: "/investments", label: "Investments", icon: TrendingUp },
  { to: "/transactions", label: "Transactions", icon: ListOrdered },
  { to: "/imports", label: "Import", icon: Upload },
  { to: "/assistant", label: "AI Assistant", icon: MessageSquareText },
  { to: "/settings", label: "Settings", icon: Settings },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const { user, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [mobileOpen, setMobileOpen] = useState(false);

  const showDatePicker = ["/", "/spending", "/net-worth", "/cash-planning"].some((p) =>
    p === "/" ? location.pathname === "/" : location.pathname.startsWith(p),
  );

  return (
    <div className="flex min-h-screen">
      <aside className="hidden w-56 shrink-0 flex-col border-r bg-card md:flex">
        <div className="flex h-14 items-center gap-2 border-b px-4">
          <div className="flex h-7 w-7 items-center justify-center rounded-md bg-primary text-sm font-bold text-primary-foreground">
            P
          </div>
          <span className="font-semibold tracking-tight">Pecunia</span>
        </div>
        <nav className="flex-1 space-y-0.5 p-2">
          {NAV.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-2.5 rounded-md px-3 py-2 text-sm transition-colors",
                  isActive
                    ? "bg-primary text-primary-foreground"
                    : "text-muted-foreground hover:bg-accent hover:text-accent-foreground",
                )
              }
            >
              <item.icon className="h-4 w-4" />
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="border-t p-2">
          <div className="px-3 py-2 text-xs text-muted-foreground">
            <div className="truncate font-medium text-foreground">{user?.display_name}</div>
            <div className="truncate">{user?.email}</div>
            <div className="mt-0.5 capitalize">{user?.role}</div>
          </div>
          <Button variant="ghost" size="sm" className="w-full justify-start gap-2.5 text-muted-foreground" onClick={() => void logout()}>
            <LogOut className="h-4 w-4" /> Sign out
          </Button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between gap-3 border-b px-4 md:px-6">
          <div className="flex items-center gap-2 md:hidden">
            <button
              className="rounded-md border p-1.5"
              onClick={() => setMobileOpen((v) => !v)}
              aria-label="Toggle navigation"
            >
              <ListOrdered className="h-4 w-4" />
            </button>
            <span className="font-semibold">Pecunia</span>
          </div>
          <div className="hidden text-sm font-medium text-muted-foreground md:block">
            {location.pathname === "/" ? "Overview" : NAV.find((n) => location.pathname.startsWith(n.to) && n.to !== "/")?.label ?? ""}
          </div>
          <div className="flex items-center gap-2">
            {showDatePicker && <DateRangePicker />}
            <Button variant="outline" size="sm" onClick={() => navigate("/assistant")}>
              <MessageSquareText className="h-4 w-4" /> Ask
            </Button>
          </div>
        </header>

        {mobileOpen && (
          <div className="border-b bg-card p-2 md:hidden">
            {NAV.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                onClick={() => setMobileOpen(false)}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-2.5 rounded-md px-3 py-2 text-sm",
                    isActive ? "bg-primary text-primary-foreground" : "text-muted-foreground",
                  )
                }
              >
                <item.icon className="h-4 w-4" />
                {item.label}
              </NavLink>
            ))}
          </div>
        )}

        <main className="flex-1 space-y-6 overflow-y-auto p-4 md:p-6">{children}</main>
      </div>
    </div>
  );
}
