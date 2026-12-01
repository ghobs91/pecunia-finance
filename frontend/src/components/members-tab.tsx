import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "@/lib/auth";
import { api, ApiError } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { HouseholdSummary, Member, Role } from "@/lib/types";

const ROLES: Role[] = ["owner", "member", "viewer"];
const ROLE_HINT: Record<Role, string> = {
  owner: "Full access, manages members",
  member: "Imports, edits, and planning",
  viewer: "Read-only access",
};

function fmtDate(value: string | null): string {
  if (!value) return "never";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleDateString();
}

function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    return typeof e.detail === "string" ? e.detail : JSON.stringify(e.detail);
  }
  return e instanceof Error ? e.message : String(e);
}

/**
 * Household members.
 *
 * Inviting creates the account with a temporary password the owner sets and
 * hands over — there is no email delivery in a self-hosted install. The
 * inviter's own session is untouched by this call.
 */
export function MembersTab() {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const [invite, setInvite] = useState({ email: "", display_name: "", password: "", role: "member" as Role });
  const [status, setStatus] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const household = useQuery({ queryKey: ["household"], queryFn: () => api.get<HouseholdSummary>("/household") });
  const members = useQuery({ queryKey: ["members"], queryFn: () => api.get<Member[]>("/household/members") });

  const isOwner = user?.role === "owner";
  const activeOwners = (members.data ?? []).filter((m) => m.role === "owner" && m.is_active).length;

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["members"] });
    void queryClient.invalidateQueries({ queryKey: ["household"] });
  };

  const createMember = useMutation({
    mutationFn: () =>
      api.post<{ user: Member }>("/auth/register", {
        email: invite.email.trim(),
        display_name: invite.display_name.trim() || invite.email.trim(),
        password: invite.password,
        role: invite.role,
      }),
    onSuccess: (data) => {
      setInvite({ email: "", display_name: "", password: "", role: "member" });
      setStatus({
        kind: "ok",
        text: `${data.user.email} added. Share the temporary password with them — they sign in at /login and can change it in Settings.`,
      });
      refresh();
    },
    onError: (e) => setStatus({ kind: "error", text: errorText(e) }),
  });

  const updateMember = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Partial<Pick<Member, "role" | "is_active" | "display_name">> }) =>
      api.patch(`/household/members/${id}`, patch),
    onSuccess: () => {
      setStatus(null);
      refresh();
    },
    onError: (e) => setStatus({ kind: "error", text: errorText(e) }),
  });

  const removeMember = useMutation({
    mutationFn: (m: Member) => api.del(`/household/members/${m.id}`),
    onSuccess: () => {
      setStatus(null);
      refresh();
    },
    onError: (e) => setStatus({ kind: "error", text: errorText(e) }),
  });

  const canInvite = invite.email.trim().length > 0 && invite.password.length >= 8;

  return (
    <div className="space-y-4">
      {status && <Alert variant={status.kind === "error" ? "warning" : "default"}>{status.text}</Alert>}

      <SectionCard
        title="Household"
        subtitle={
          household.data
            ? `${household.data.name} · ${household.data.currency} · ${household.data.member_count} members · ${household.data.account_count} accounts`
            : "Loading…"
        }
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Member</TableHead>
              <TableHead>Role</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Last signed in</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {(members.data ?? []).map((m) => {
              const isSelf = m.id === user?.id;
              const lastOwner = m.role === "owner" && m.is_active && activeOwners <= 1;
              return (
                <TableRow key={m.id}>
                  <TableCell>
                    <div className="font-medium">{m.display_name}</div>
                    <div className="text-xs text-muted-foreground">
                      {m.email}
                      {isSelf && " · you"}
                    </div>
                  </TableCell>
                  <TableCell>
                    {isOwner ? (
                      <select
                        aria-label={`Role for ${m.email}`}
                        className="h-8 rounded-md border border-input bg-transparent px-2 text-sm disabled:opacity-60"
                        value={m.role}
                        disabled={updateMember.isPending || lastOwner}
                        title={lastOwner ? "The household must keep an active owner" : ROLE_HINT[m.role]}
                        onChange={(e) =>
                          updateMember.mutate({ id: m.id, patch: { role: e.target.value as Role } })
                        }
                      >
                        {ROLES.map((r) => (
                          <option key={r} value={r}>
                            {r}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <Badge variant="secondary">{m.role}</Badge>
                    )}
                  </TableCell>
                  <TableCell>
                    {m.is_active ? (
                      <Badge variant="positive">active</Badge>
                    ) : (
                      <Badge variant="warning">deactivated</Badge>
                    )}
                  </TableCell>
                  <TableCell className="text-muted-foreground">{fmtDate(m.last_login_at)}</TableCell>
                  <TableCell className="text-right">
                    {isOwner && !isSelf && (
                      <div className="flex justify-end gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={updateMember.isPending || lastOwner}
                          onClick={() => updateMember.mutate({ id: m.id, patch: { is_active: !m.is_active } })}
                        >
                          {m.is_active ? "Deactivate" : "Reactivate"}
                        </Button>
                        <Button
                          size="sm"
                          variant="destructive"
                          disabled={removeMember.isPending || lastOwner}
                          onClick={() => {
                            if (window.confirm(`Remove ${m.email} from the household? Their sessions are revoked immediately.`)) {
                              removeMember.mutate(m);
                            }
                          }}
                        >
                          Remove
                        </Button>
                      </div>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
        <p className="mt-3 text-xs text-muted-foreground">
          Deactivating or removing a member signs them out everywhere. The household always keeps at least one active
          owner.
        </p>
      </SectionCard>

      {isOwner && (
        <SectionCard
          title="Add a member"
          subtitle="Set a temporary password and share it with them directly — this install sends no email."
        >
          <form
            className="grid items-end gap-2 sm:grid-cols-[1.1fr_1.1fr_1fr_9rem_auto]"
            onSubmit={(e) => {
              e.preventDefault();
              if (canInvite) createMember.mutate();
            }}
          >
            <div className="space-y-1">
              <Label htmlFor="invite-email">Email</Label>
              <Input
                id="invite-email"
                type="email"
                autoComplete="off"
                value={invite.email}
                onChange={(e) => setInvite((v) => ({ ...v, email: e.target.value }))}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="invite-name">Display name</Label>
              <Input
                id="invite-name"
                value={invite.display_name}
                onChange={(e) => setInvite((v) => ({ ...v, display_name: e.target.value }))}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="invite-password">Temporary password</Label>
              <Input
                id="invite-password"
                type="password"
                autoComplete="new-password"
                placeholder="min 8 characters"
                value={invite.password}
                onChange={(e) => setInvite((v) => ({ ...v, password: e.target.value }))}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="invite-role">Role</Label>
              <select
                id="invite-role"
                className="h-9 w-full rounded-md border border-input bg-transparent px-2 text-sm"
                value={invite.role}
                onChange={(e) => setInvite((v) => ({ ...v, role: e.target.value as Role }))}
              >
                <option value="member">member</option>
                <option value="viewer">viewer</option>
              </select>
            </div>
            <div className="flex items-end sm:pb-0">
              <Button type="submit" disabled={!canInvite || createMember.isPending}>
                {createMember.isPending ? "Adding…" : "Add member"}
              </Button>
            </div>
          </form>
          <p className="mt-3 text-xs text-muted-foreground">
            Owners are promoted from existing members in the table above.
          </p>
        </SectionCard>
      )}
    </div>
  );
}
