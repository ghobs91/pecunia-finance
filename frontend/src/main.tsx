import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import App from "@/App";
import { AuthProvider } from "@/lib/auth";
import { registerPwa } from "@/lib/pwa";
import { ThemeProvider } from "@/lib/theme";
import { PrivacyProvider } from "@/lib/privacy";
import { Toaster } from "sonner";
import "@/index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
      staleTime: 30_000,
      // The service worker replays cached GETs while offline. TanStack's
      // default networkMode ("online") would pause those fetches instead of
      // asking, so nothing would ever be read from the cache.
      networkMode: "always",
    },
    mutations: {
      // Offline is read-only: fail fast with a real error rather than parking
      // the mutation in "paused" until the connection returns.
      networkMode: "always",
    },
  },
});

// Before render: Chrome fires beforeinstallprompt once, early, and a missed
// event means no install button for the whole session.
registerPwa();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <PrivacyProvider>
          <BrowserRouter>
            <AuthProvider>
              <App />
            </AuthProvider>
          </BrowserRouter>
        </PrivacyProvider>
      </ThemeProvider>
      <Toaster position="bottom-right" closeButton richColors visibleToasts={3} />
    </QueryClientProvider>
  </React.StrictMode>,
);
