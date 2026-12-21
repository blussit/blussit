import { useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Button } from "../ui";
import { moneyApi, type BackfillPreview, type BackfillState } from "../../api/moneyCheck";
import { getErrorMessage } from "../../lib/api-client";

const num = (n?: number) => (n ?? 0).toLocaleString("en-IN");

/**
 * Admin only: open the money history of every OLDER booking. Each booking gets one opening line holding the numbers it already
 * has — no number changes, nothing is guessed. Preview first; Run works through the bookings in small slices (you can pause and
 * come back: it remembers its place). Safe to run twice: a booking that already has a history is skipped.
 */
export function MoneyBackfillPanel() {
  const ledger = useQuery({ queryKey: ["money-ledger-switch"], queryFn: moneyApi.ledger, retry: false, staleTime: 30_000 });
  const status = useQuery({ queryKey: ["money-backfill-status"], queryFn: moneyApi.backfillStatus, retry: false, staleTime: 10_000 });
  const [preview, setPreview] = useState<BackfillPreview | null>(null);
  const [progress, setProgress] = useState<BackfillState | null>(null);
  const [running, setRunning] = useState(false);
  const [message, setMessage] = useState("");
  const pausedRef = useRef(false);

  const previewMut = useMutation({
    mutationFn: () => moneyApi.backfillPreview(),
    onSuccess: (data) => {
      setPreview(data);
      setMessage("");
    },
  });

  async function run(restart: boolean) {
    pausedRef.current = false;
    setRunning(true);
    setMessage("");
    try {
      let first = restart;
      for (;;) {
        const res = await moneyApi.backfillRun({ limit: 200, restart: first });
        first = false;
        setProgress(res.state);
        if (res.done) {
          setMessage("Finished — Every Older Booking Now Has Its Money History Opened.");
          break;
        }
        if (pausedRef.current) {
          setMessage("Paused — Run Again To Continue Where It Stopped.");
          break;
        }
        await new Promise((r) => setTimeout(r, 150));
      }
      void status.refetch();
    } catch (err) {
      setMessage(getErrorMessage(err));
    } finally {
      setRunning(false);
    }
  }

  if (status.isError) return null; // not an admin
  const state = progress ?? status.data?.state ?? {};
  const total = preview?.to_open ?? 0;
  const done = state.opened ?? 0;
  const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : state.done ? 100 : 0;

  return (
    <div className="space-y-3 rounded-xl border border-gray-100 p-3" data-testid="money-backfill">
      <div>
        <p className="text-sm font-semibold text-black">Open Older Bookings' Money History</p>
        <p className="text-xs text-[var(--color-text-secondary)]">
          Each older booking gets one opening line with the numbers it already has. No number changes. Pause any time — it remembers its place.
        </p>
      </div>
      {ledger.data && !ledger.data.enabled && (
        <p className="rounded-lg bg-amber-50 p-2 text-xs text-amber-900" data-testid="money-backfill-warning">
          Money History Is Off. Turn It On First, So New Changes Keep Adding Up After The Backfill.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" isLoading={previewMut.isPending} disabled={running} onClick={() => previewMut.mutate()}>
          Preview
        </Button>
        <Button size="sm" disabled={running || !preview} onClick={() => void run(false)}>
          {state.cursor && !state.done ? "Continue Backfill" : "Run Backfill"}
        </Button>
        {running && (
          <Button size="sm" variant="outline" onClick={() => (pausedRef.current = true)}>
            Pause
          </Button>
        )}
        {!running && !!state.cursor && (
          <Button size="sm" variant="ghost" disabled={!preview} onClick={() => void run(true)}>
            Start Over
          </Button>
        )}
      </div>
      {previewMut.isError && <p role="alert" className="text-xs text-[var(--color-error)]">{getErrorMessage(previewMut.error)}</p>}
      {preview && (
        <div className="text-sm" data-testid="money-backfill-preview">
          <p>
            <span className="font-semibold">{num(preview.bookings)}</span> Bookings · <span className="font-semibold">{num(preview.already_opened)}</span> Already Opened ·{" "}
            <span className="font-semibold">{num(preview.to_open)}</span> To Open
          </p>
          {preview.samples.length > 0 && (
            <ul className="mt-1 text-xs text-[var(--color-text-secondary)]">
              {preview.samples.slice(0, 5).map((s) => (
                <li key={s.booking_id}>
                  {s.booking_number || s.booking_id} — Bill ₹{num(s.total)} · Received ₹{num(s.received)}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {(running || done > 0 || state.scanned) && (
        <div data-testid="money-backfill-progress">
          <div className="h-2 w-full overflow-hidden rounded-full bg-gray-100" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Backfill Progress">
            <div className="h-full rounded-full bg-black" style={{ width: `${pct}%` }} />
          </div>
          <p className="mt-1 text-xs text-[var(--color-text-secondary)]">
            {num(state.scanned)} Checked · {num(state.opened)} Opened · {num(state.skipped)} Already Had History · {num(state.errors)} Errors
          </p>
        </div>
      )}
      {message && <p className="text-xs font-semibold text-black">{message}</p>}
      {(state.error_samples?.length ?? 0) > 0 && (
        <ul className="text-xs text-[var(--color-error)]">
          {state.error_samples!.slice(0, 5).map((e) => (
            <li key={e.booking_id}>
              {e.booking_number || e.booking_id}: {e.error}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
