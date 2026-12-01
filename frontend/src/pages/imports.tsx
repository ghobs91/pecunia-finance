import { useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, uploadCsv, type CsvParseResponse } from "@/lib/api";
import { SectionCard } from "@/components/stat-card";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { fmtDate, fmtMoney, fmtMonth } from "@/lib/format";
import { resolvePreset } from "@/lib/dates";
import type { Account, ImportBatchOut, ImportMapping, ImportPreviewResponse } from "@/lib/types";
import { PageHeader } from "@/components/page-header";

const FIELD_LABELS: Record<string, string> = {
  date: "Date (required)",
  authorized_date: "Authorized date",
  description: "Description",
  payee: "Merchant / payee",
  amount: "Amount (signed)",
  debit: "Debit column",
  credit: "Credit column",
  category: "Category (hint)",
  external_id: "External transaction ID",
  currency: "Currency",
};

const DATE_FORMATS = [
  { value: "auto", label: "Auto-detect" },
  { value: "ymd", label: "YYYY-MM-DD" },
  { value: "mdy", label: "MM/DD/YYYY" },
  { value: "dmy", label: "DD/MM/YYYY" },
  { value: "ymd_dot", label: "YYYY.MM.DD" },
  { value: "mdy_compact", label: "MMDDYYYY" },
];

export default function ImportsPage() {
  const queryClient = useQueryClient();
  const fileInput = useRef<HTMLInputElement>(null);

  const [step, setStep] = useState<"upload" | "map" | "preview" | "done">("upload");
  const [parsed, setParsed] = useState<CsvParseResponse | null>(null);
  const [rows, setRows] = useState<Record<string, string>[]>([]);
  const [mapping, setMapping] = useState<Record<string, string | null>>({});
  const [accountId, setAccountId] = useState<string>("");
  const [institutionId, setInstitutionId] = useState<string>("");
  const [dateFormat, setDateFormat] = useState("auto");
  const [amountMode, setAmountMode] = useState<"signed" | "debit_credit">("signed");
  const [debitNegative, setDebitNegative] = useState(true);
  const [invertAmounts, setInvertAmounts] = useState(false);
  const [mappingName, setMappingName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<ImportPreviewResponse | null>(null);
  const [result, setResult] = useState<ImportBatchOut | null>(null);

  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.get<Account[]>("/accounts") });
  const mappings = useQuery({
    queryKey: ["import-mappings"],
    queryFn: () => api.get<ImportMapping[]>("/imports/mappings"),
  });
  const batches = useQuery({
    queryKey: ["import-batches"],
    queryFn: () => api.get<ImportBatchOut[]>("/imports/batches"),
  });

  // What history do we actually have? Connectors serve a limited lookback, so
  // earlier months must be filled by statement imports.
  const trailing = resolvePreset("last_12_months");
  const coverage = useQuery({
    queryKey: ["import-coverage", trailing.start, trailing.end],
    queryFn: () =>
      api.get<{
        metrics: {
          coverage_start: string | null;
          months_in_range: number;
          months_with_data: number;
          missing_months: string[];
        };
      }>(`/analytics/cash-flow?start=${trailing.start}&end=${trailing.end}`),
  });
  const coverageMonths = coverage.data?.metrics;
  const missingMonths = coverageMonths?.missing_months ?? [];

  // A systematic parse failure (new bank dialect) shows up as the same reason
  // on every row; surface it instead of a wall of identical "error" badges.
  const errorReasons = useMemo(() => {
    const counts = new Map<string, number>();
    for (const row of preview?.rows ?? []) {
      if (row.status !== "error" || !row.error) continue;
      const reason = row.error.replace(/^Row \d+:\s*/, "");
      counts.set(reason, (counts.get(reason) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]);
  }, [preview]);

  const commit = useMutation({
    mutationFn: (payload: {
      rows: Record<string, string>[];
      config: Record<string, unknown>;
      file_name: string | null;
    }) => api.post<ImportBatchOut>("/imports/commit", payload),
    onSuccess: (batch) => {
      setResult(batch);
      setStep("done");
      void queryClient.invalidateQueries({ queryKey: ["import-batches"] });
      void queryClient.invalidateQueries({ queryKey: ["accounts"] });
    },
    onError: (e) => setError(String(e)),
  });

  const config = () => ({
    account_id: accountId || null,
    institution_id: institutionId || null,
    columns: mapping,
    date_format: dateFormat,
    amount_mode: amountMode,
    debit_negative: debitNegative,
    invert_amounts: invertAmounts,
    skip_rows: 0,
  });

  const onFile = async (file: File) => {
    setError(null);
    try {
      const p = await uploadCsv(file);
      setParsed(p);
      setRows(p.rows);
      setMapping({ ...p.guessed_mapping });
      setAmountMode(p.guessed_mapping.debit && p.guessed_mapping.credit ? "debit_credit" : "signed");
      setStep("map");
    } catch (e) {
      setError(String(e));
    }
  };

  const loadMapping = (id: string) => {
    const m = (mappings.data ?? []).find((x) => x.id === id);
    if (!m || !parsed) return;
    setMapping({ ...m.config.columns });
    setDateFormat(m.config.date_format);
    setAmountMode(m.config.amount_mode);
    setDebitNegative(m.config.debit_negative ?? true);
    setInvertAmounts(m.config.invert_amounts ?? false);
    if (m.config.account_id) setAccountId(m.config.account_id);
    if (m.config.institution_id) setInstitutionId(m.config.institution_id ?? "");
  };

  const runPreview = async () => {
    setError(null);
    if (!accountId) {
      setError("Choose the target account for these transactions.");
      return;
    }
    if (!parsed) return;
    try {
      const p = await api.post<ImportPreviewResponse>("/imports/preview", {
        headers: parsed.headers,
        rows,
        config: config(),
        file_name: parsed.file_name,
      });
      setPreview(p);
      setStep("preview");
    } catch (e) {
      setError(String(e));
    }
  };

  const saveMapping = async () => {
    await api.post("/imports/mappings", { name: mappingName || "Saved mapping", config: config() });
    void queryClient.invalidateQueries({ queryKey: ["import-mappings"] });
  };

  return (
    <>
      <PageHeader
        section="Activity"
        title="Import transactions"
        description={
          <>
            Guided CSV import: upload → map columns → preview → commit. Imports are idempotent; duplicates are
            detected and skipped.
          </>
        }
      />

      <div className="flex gap-2 text-sm">
        {(["upload", "map", "preview", "done"] as const).map((s, i) => (
          <div key={s} className="flex items-center gap-2">
            <Badge variant={step === s ? "default" : "secondary"}>
              {i + 1}. {s}
            </Badge>
          </div>
        ))}
      </div>

      {error && <Alert variant="warning">{error}</Alert>}

      {missingMonths.length > 0 && (
        <Alert variant="warning">
          <span>
            Imported history starts {fmtDate(coverageMonths?.coverage_start)}, so {missingMonths.length} of
            the last 12 months have no transactions:{" "}
            {missingMonths.map((key) => fmtMonth(`${key}-01`)).join(", ")}.
          </span>{" "}
          <span className="text-xs">
            Connectors only serve a limited lookback — export those months from your bank and import them
            below so year-to-date income and spending include them.
          </span>
        </Alert>
      )}

      {step === "upload" && (
        <div className="grid gap-4 lg:grid-cols-2">
          <SectionCard
            title="Upload a CSV"
            subtitle="Banks and credit cards export CSV via their web portals. Max 25 MB."
          >
            <input
              ref={fileInput}
              type="file"
              accept=".csv,.txt"
              className="hidden"
              onChange={(e) => e.target.files?.[0] && void onFile(e.target.files[0])}
            />
            <Button onClick={() => fileInput.current?.click()}>Choose CSV file</Button>
            <p className="mt-3 text-xs text-muted-foreground">
              Supported: one signed Amount column, or separate Debit and Credit columns. Dates auto-detected
              or explicitly configured. A mapping preview is shown before anything is written.
            </p>
          </SectionCard>
          <SectionCard title="Or start from an example">
            <div className="space-y-3">
              <Button variant="outline" asChild>
                <a href="/api/imports/example.csv">Download example CSV</a>
              </Button>
              {(mappings.data ?? []).length > 0 && (
                <div className="space-y-1">
                  <Label>Saved mappings</Label>
                  <Select onValueChange={loadMapping}>
                    <SelectTrigger>
                      <SelectValue placeholder="Apply a saved mapping" />
                    </SelectTrigger>
                    <SelectContent>
                      {(mappings.data ?? []).map((m) => (
                        <SelectItem key={m.id} value={m.id}>
                          {m.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              )}
            </div>
          </SectionCard>
        </div>
      )}

      {step === "map" && parsed && (
        <SectionCard
          title="Map columns"
          subtitle={`${parsed.file_name} · ${parsed.total_rows} data rows · delimiter "${parsed.delimiter}"`}
        >
          <div className="grid gap-4 lg:grid-cols-2">
            <div className="space-y-3">
              {Object.entries(FIELD_LABELS).map(([field, label]) => (
                <div key={field} className="space-y-1">
                  <Label>{label}</Label>
                  <Select
                    value={mapping[field] ?? "__none__"}
                    onValueChange={(v) => setMapping((m) => ({ ...m, [field]: v === "__none__" ? null : v }))}
                  >
                    <SelectTrigger>
                      <SelectValue placeholder="(not mapped)" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__none__">(not mapped)</SelectItem>
                      {parsed.headers.map((h) => (
                        <SelectItem key={h} value={h}>
                          {h}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              ))}
            </div>
            <div className="space-y-4">
              <div className="space-y-1">
                <Label>Target account (required)</Label>
                <Select value={accountId} onValueChange={setAccountId}>
                  <SelectTrigger>
                    <SelectValue placeholder="Choose account" />
                  </SelectTrigger>
                  <SelectContent>
                    {(accounts.data ?? [])
                      .filter((a) => a.is_active)
                      .map((a) => (
                        <SelectItem key={a.id} value={a.id}>
                          {a.masked_number || a.name}
                        </SelectItem>
                      ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <Label>Amount convention</Label>
                <Select
                  value={amountMode}
                  onValueChange={(v) => setAmountMode(v as "signed" | "debit_credit")}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="signed">Single signed amount</SelectItem>
                    <SelectItem value="debit_credit">Separate debit / credit</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1">
                <Label>Date format</Label>
                <Select value={dateFormat} onValueChange={setDateFormat}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {DATE_FORMATS.map((f) => (
                      <SelectItem key={f.value} value={f.value}>
                        {f.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={invertAmounts}
                  onChange={(e) => setInvertAmounts(e.target.checked)}
                />
                Invert amounts (flip signs)
              </label>
              {amountMode === "debit_credit" && (
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={debitNegative}
                    onChange={(e) => setDebitNegative(e.target.checked)}
                  />
                  Debits are expenses (negative)
                </label>
              )}
              <div className="flex gap-2">
                <Input
                  placeholder="Mapping name (optional)"
                  value={mappingName}
                  onChange={(e) => setMappingName(e.target.value)}
                />
                <Button variant="outline" onClick={() => void saveMapping()}>
                  Save mapping
                </Button>
              </div>
            </div>
          </div>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="outline" onClick={() => setStep("upload")}>
              Back
            </Button>
            <Button onClick={() => void runPreview()}>Preview parsed rows</Button>
          </div>
        </SectionCard>
      )}

      {step === "preview" && preview && parsed && (
        <SectionCard
          title="Preview"
          subtitle={`${preview.new_count} new · ${preview.duplicate_count} duplicates · ${preview.error_count} errors`}
        >
          <div className="mb-3 flex gap-2">
            <Badge variant="positive">{preview.new_count} new</Badge>
            <Badge variant="warning">{preview.duplicate_count} duplicates (will be skipped)</Badge>
            <Badge variant="negative">{preview.error_count} errors (will be skipped)</Badge>
          </div>
          {errorReasons.length > 0 && (
            <Alert variant="warning">
              {errorReasons.length === 1
                ? "Every error has the same cause — "
                : "Rows failed for these reasons — "}
              {errorReasons
                .map(([reason, count]) => `${reason} (${count} row${count === 1 ? "" : "s"})`)
                .join("; ")}
              . Check the column mapping and amount convention above before importing.
            </Alert>
          )}
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>#</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Date</TableHead>
                <TableHead>Payee</TableHead>
                <TableHead>Description</TableHead>
                <TableHead className="text-right">Amount</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {preview.rows.slice(0, 100).map((r) =>
                r.status === "error" ? (
                  <TableRow key={r.row_number}>
                    <TableCell>{r.row_number}</TableCell>
                    <TableCell>
                      <Badge variant="negative">error</Badge>
                    </TableCell>
                    <TableCell colSpan={4} className="text-negative">
                      {r.error ?? "This row could not be parsed."}
                    </TableCell>
                  </TableRow>
                ) : (
                  <TableRow
                    key={r.row_number}
                    className={r.status === "duplicate" ? "opacity-60" : undefined}
                  >
                    <TableCell>{r.row_number}</TableCell>
                    <TableCell>
                      <Badge
                        variant={
                          r.status === "new" ? "positive" : r.status === "duplicate" ? "warning" : "negative"
                        }
                      >
                        {r.status}
                      </Badge>
                    </TableCell>
                    <TableCell>{r.posted_date ?? "—"}</TableCell>
                    <TableCell>{r.payee ?? "—"}</TableCell>
                    <TableCell className="max-w-[240px] truncate text-muted-foreground">
                      {r.description ?? "—"}
                    </TableCell>
                    <TableCell
                      className={`text-right tabular-nums ${Number(r.amount) < 0 ? "text-negative" : "text-positive"}`}
                    >
                      {r.amount ? fmtMoney(Number(r.amount)) : "—"}
                    </TableCell>
                  </TableRow>
                ),
              )}
              {preview.total_rows > 100 && (
                <TableRow>
                  <TableCell colSpan={6} className="text-center text-muted-foreground">
                    …and {preview.total_rows - 100} more rows
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="outline" onClick={() => setStep("map")}>
              Back
            </Button>
            <Button
              disabled={preview.new_count === 0 || commit.isPending}
              onClick={() => commit.mutate({ rows, config: config(), file_name: parsed.file_name })}
            >
              {commit.isPending ? "Importing…" : `Import ${preview.new_count} new transactions`}
            </Button>
          </div>
        </SectionCard>
      )}

      {step === "done" && result && (
        <>
          <Alert>
            Import complete: {result.rows_imported} imported, {result.rows_duplicate} duplicates skipped,{" "}
            {result.rows_error} errors. The batch is recorded for auditability — you can roll it back below.
          </Alert>
          <Button
            variant="outline"
            onClick={() => {
              setStep("upload");
              setParsed(null);
              setPreview(null);
              setResult(null);
            }}
          >
            Import another file
          </Button>
        </>
      )}

      {(batches.data ?? []).length > 0 && (
        <SectionCard
          title="Recent import batches"
          subtitle="Raw rows are retained for audit; rollback removes the imported transactions."
        >
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>File</TableHead>
                <TableHead>Source</TableHead>
                <TableHead className="text-right">Imported</TableHead>
                <TableHead className="text-right">Duplicates</TableHead>
                <TableHead className="text-right">Errors</TableHead>
                <TableHead>When</TableHead>
                <TableHead></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(batches.data ?? []).slice(0, 10).map((b) => (
                <TableRow key={b.id}>
                  <TableCell>{b.file_name ?? "—"}</TableCell>
                  <TableCell>{b.source_type}</TableCell>
                  <TableCell className="text-right tabular-nums">{b.rows_imported}</TableCell>
                  <TableCell className="text-right tabular-nums">{b.rows_duplicate}</TableCell>
                  <TableCell className="text-right tabular-nums">{b.rows_error}</TableCell>
                  <TableCell>{new Date(b.created_at).toLocaleDateString()}</TableCell>
                  <TableCell>
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={async () => {
                        await api.del(`/imports/batches/${b.id}`);
                        void queryClient.invalidateQueries({ queryKey: ["import-batches"] });
                      }}
                    >
                      Rollback
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </SectionCard>
      )}
    </>
  );
}
