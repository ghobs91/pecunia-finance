import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "@/lib/auth";
import { api, ApiError } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

export default function LoginPage() {
  const { login, register } = useAuth();
  const navigate = useNavigate();
  const [bootstrap, setBootstrap] = useState<{ has_household: boolean; allow_open_registration: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [householdName, setHouseholdName] = useState("");

  useEffect(() => {
    api
      .get<{ has_household: boolean; allow_open_registration: boolean }>("/auth/bootstrap-status")
      .then(setBootstrap)
      .catch(() => setBootstrap({ has_household: true, allow_open_registration: false }));
  }, []);

  const setupEnabled = bootstrap === null || bootstrap.allow_open_registration || !bootstrap.has_household;

  const doLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email, password);
      navigate("/");
    } catch (err) {
      setError(err instanceof ApiError ? String(err.detail ?? err.message) : "Login failed");
    } finally {
      setBusy(false);
    }
  };

  const doRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await register({ email, password, display_name: displayName || "Owner", household_name: householdName || undefined });
      navigate("/");
    } catch (err) {
      setError(err instanceof ApiError ? String(err.detail ?? err.message) : "Registration failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-muted/40 p-4">
      <div className="w-full max-w-sm space-y-4">
        <div className="flex items-center gap-2">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary font-bold text-primary-foreground">P</div>
          <div>
            <div className="font-semibold leading-tight">Pecunia</div>
            <div className="text-xs text-muted-foreground">Self-hosted household financial intelligence</div>
          </div>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>Welcome</CardTitle>
            <CardDescription>
              {bootstrap === null
                ? "Checking server…"
                : bootstrap.has_household && setupEnabled
                  ? "Sign in, or create your own household."
                  : "Sign in to your household."}
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue={setupEnabled ? "register" : "login"}>
              <TabsList className="grid w-full grid-cols-2">
                <TabsTrigger value="login">Sign in</TabsTrigger>
                <TabsTrigger value="register" disabled={!setupEnabled}>
                  First-time setup
                </TabsTrigger>
              </TabsList>
              <TabsContent value="login">
                <form onSubmit={doLogin} className="space-y-3 pt-2">
                  <div className="space-y-1">
                    <Label htmlFor="email">Email</Label>
                    <Input id="email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="password">Password</Label>
                    <Input id="password" type="password" required value={password} onChange={(e) => setPassword(e.target.value)} />
                  </div>
                  {error && <p className="text-sm text-negative">{error}</p>}
                  <Button className="w-full" type="submit" disabled={busy}>
                    {busy ? "Signing in…" : "Sign in"}
                  </Button>
                </form>
              </TabsContent>
              <TabsContent value="register">
                <form onSubmit={doRegister} className="space-y-3 pt-2">
                  {bootstrap?.has_household && (
                    <p className="rounded-md bg-muted/60 p-2 text-xs text-muted-foreground">
                      A household already exists on this server. Registering here creates a <b>new, separate
                      household</b> with you as its owner.
                    </p>
                  )}
                  <div className="space-y-1">
                    <Label htmlFor="r-household">Household name</Label>
                    <Input id="r-household" value={householdName} onChange={(e) => setHouseholdName(e.target.value)} placeholder="The Smith Household" />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="r-name">Your name</Label>
                    <Input id="r-name" required value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="r-email">Email</Label>
                    <Input id="r-email" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
                  </div>
                  <div className="space-y-1">
                    <Label htmlFor="r-password">Password (min 10 characters)</Label>
                    <Input id="r-password" type="password" minLength={10} required value={password} onChange={(e) => setPassword(e.target.value)} />
                  </div>
                  {error && <p className="text-sm text-negative">{error}</p>}
                  <Button className="w-full" type="submit" disabled={busy}>
                    {busy ? "Creating…" : "Create household"}
                  </Button>
                </form>
              </TabsContent>
            </Tabs>
          </CardContent>
        </Card>
        <p className="text-center text-xs text-muted-foreground">
          Local-first: your data stays on your server. Access is intended for your LAN or private VPN only.
        </p>
      </div>
    </div>
  );
}
