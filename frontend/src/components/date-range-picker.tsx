import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { PRESETS, resolvePreset } from "@/lib/dates";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { CalendarRange } from "lucide-react";

/**
 * Global date-range control. State lives in the URL (?start=&end=&preset=)
 * so every page shares the same window.
 */
export function DateRangePicker() {
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(false);
  const [customStart, setCustomStart] = useState(params.get("start") ?? "");
  const [customEnd, setCustomEnd] = useState(params.get("end") ?? "");

  const preset = params.get("preset") ?? "last_3_months";
  const range = params.get("start") && params.get("end")
    ? { start: params.get("start")!, end: params.get("end")! }
    : resolvePreset(preset);

  const applyPreset = (key: string) => {
    const r = resolvePreset(key);
    setParams({ preset: key, start: r.start, end: r.end });
  };

  const applyCustom = () => {
    if (customStart && customEnd && customStart <= customEnd) {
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

/** Reads the shared date range from the URL. */
export function useDateRange(): { start: string; end: string; preset: string } {
  const [params] = useSearchParams();
  const preset = params.get("preset") ?? "last_3_months";
  if (params.get("start") && params.get("end")) {
    return { start: params.get("start")!, end: params.get("end")!, preset };
  }
  const r = resolvePreset(preset);
  return { start: r.start, end: r.end, preset };
}
