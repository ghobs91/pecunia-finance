import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { Account, Category } from "@/lib/types";

/** Shared query definitions so the shell, palette and pages agree on keys. */
export const queryKeys = {
  accounts: ["accounts"] as const,
  categories: ["categories"] as const,
  me: ["auth", "me"] as const,
};

export function useAccounts() {
  return useQuery({
    queryKey: queryKeys.accounts,
    queryFn: () => api.get<Account[]>("/accounts"),
    staleTime: 60_000,
  });
}

export function useCategories() {
  return useQuery({
    queryKey: queryKeys.categories,
    queryFn: () => api.get<Category[]>("/categories"),
    staleTime: 60_000,
  });
}

/** Non-reportable accounts (closed, excluded) are noise in navigation. */
export function visibleAccounts(accounts: Account[] | undefined): Account[] {
  return (accounts ?? []).filter((account) => account.is_active && !account.exclude_from_reports);
}
