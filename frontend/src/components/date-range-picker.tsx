import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { PRESETS, resolvePreset } from "@/lib/dates";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { CalendarRange } from "lucide-react";

const DATE_RANGE_STORAGE_KEY = "pecunia.date-range";

interface StoredDateRange {
  preset: string;
  start: string;
  end: string;
}

function isIsoDate(value: unknown): value is string {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
}

function readStoredRange(): StoredDateRange | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(DATE_RANGE_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredDateRange>;
    if (
      isIsoDate(parsed.start) &&
      isIsoDate(parsed.end) &&
      parsed.start <= parsed.end &&
      typeof parsed.preset === "string"
    ) {
      return { preset: parsed.preset, start: parsed.start, end: parsed.end };
    }
  } catch {
    // Storage can be unavailable (private mode / blocked cookies); fall back to defaults.
  }
  return null;
}

function writeStoredRange(range: StoredDateRange) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(DATE_RANGE_STORAGE_KEY, JSON.stringify(range));
  } catch {
    // Persistence is best-effort; the URL still carries the active range.
  }
}

function rangeFromParams(params: URLSearchParams): StoredDateRange | null {
  const start = params.get("start");
  const end = params.get("end");
  const urlPreset = params.get("preset");
  if (isIsoDate(start) && isIsoDate(end) && start <= end) {
    return { preset: urlPreset ?? "custom", start, end };
  }
  if (urlPreset) {
    const resolved = resolvePreset(urlPreset);
    return { preset: urlPreset, start: resolved.start, end: resolved.end };
  }
  return null;
}

function resolveRange(params: URLSearchParams): StoredDateRange {
  return (
    rangeFromParams(params) ??
    readStoredRange() ?? {
      preset: "last_3_months",
      ...resolvePreset("last_3_months"),
    }
  );
}

/**
 * Global date-range control. State lives in the URL (?start=&end=&preset=)
 * so every page shares the same window, and is mirrored to localStorage so a
 * reload without URL params keeps the window the user picked.
 */
export function DateRangePicker() {
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(false);
  const range = resolveRange(params);
  const preset = range.preset;
  const [customStart, setCustomStart] = useState(range.start);
  const [customEnd, setCustomEnd] = useState(range.end);

  // Persist any explicit URL window too, so links and first-load choices both
  // survive a later reload of a bare URL.
  useEffect(() => {
    const fromUrl = rangeFromParams(params);
    if (fromUrl) writeStoredRange(fromUrl);
  }, [params]);

  const applyPreset = (key: string) => {
    const r = resolvePreset(key);
    const stored = { preset: key, start: r.start, end: r.end };
    writeStoredRange(stored);
    setParams({ preset: key, start: r.start, end: r.end });
  };

  const applyCustom = () => {
    if (customStart && customEnd && customStart <= customEnd) {
      const stored = { preset: "custom", start: customStart, end: customEnd };
      writeStoredRange(stored);
      setParams({ preset: "custom", start: customStart, end: customEnd });
      setOpen(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <CalendarRange className="h-4 w-4" />
          <span className="hidden sm:inline">
            {range.start.slice(0, 10)} → {range.end.slice(0, 10)}
          </span>
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Date range</DialogTitle>
        </DialogHeader>
        <div className="grid grid-cols-2 gap-2">
          {PRESETS.map((p) => (
            <Button
              key={p.key}
              variant={preset === p.key ? "default" : "outline"}
              size="sm"
              onClick={() => {
                applyPreset(p.key);
                setOpen(false);
              }}
            >
              {p.label}
            </Button>
          ))}
        </div>
        <div className="space-y-3 border-t pt-4">
          <div className="text-sm font-medium">Custom range</div>
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <Label htmlFor="dr-start">Start</Label>
              <Input id="dr-start" type="date" value={customStart} onChange={(e) => setCustomStart(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="dr-end">End</Label>
              <Input id="dr-end" type="date" value={customEnd} onChange={(e) => setCustomEnd(e.target.value)} />
            </div>
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button onClick={applyCustom} disabled={!customStart || !customEnd || customStart > customEnd}>
            Apply
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Reads the shared date range from the URL, falling back to the last stored choice. */
export function useDateRange(): { start: string; end: string; preset: string } {
  const [params] = useSearchParams();
  const range = resolveRange(params);
  useEffect(() => {
    const fromUrl = rangeFromParams(params);
    if (fromUrl) writeStoredRange(fromUrl);
  }, [params]);
  return range;
}
