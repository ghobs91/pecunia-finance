import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "@/lib/auth";
import { AppShell } from "@/components/app-shell";
import { Skeleton } from "@/components/ui/skeleton";
import LoginPage from "@/pages/login";
import OverviewPage from "@/pages/overview";
import SpendingPage from "@/pages/spending";
import NetWorthPage from "@/pages/networth";
import CashPlanningPage from "@/pages/cash";
import InvestmentsPage from "@/pages/investments";
import TransactionsPage from "@/pages/transactions";
import ImportsPage from "@/pages/imports";
import AssistantPage from "@/pages/assistant";
import SettingsPage from "@/pages/settings";

function Protected({ children }: { children: React.ReactNode }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Skeleton className="h-8 w-48" />
      </div>
    );
  }
  if (!user) return <Navigate to="/login" state={{ from: location }} replace />;
  return <AppShell>{children}</AppShell>;
}

export default function App() {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Skeleton className="h-8 w-48" />
      </div>
    );
  }
  if (user && location.pathname === "/login") return <Navigate to="/" replace />;

  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/" element={<Protected><OverviewPage /></Protected>} />
      <Route path="/spending" element={<Protected><SpendingPage /></Protected>} />
      <Route path="/net-worth" element={<Protected><NetWorthPage /></Protected>} />
      <Route path="/cash-planning" element={<Protected><CashPlanningPage /></Protected>} />
      <Route path="/investments" element={<Protected><InvestmentsPage /></Protected>} />
      <Route path="/transactions" element={<Protected><TransactionsPage /></Protected>} />
      <Route path="/imports" element={<Protected><ImportsPage /></Protected>} />
      <Route path="/assistant" element={<Protected><AssistantPage /></Protected>} />
      <Route path="/settings" element={<Protected><SettingsPage /></Protected>} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
