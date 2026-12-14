import { useRef, useState } from "react";
import { ImagePlus, Replace, Trash2, UploadCloud, X } from "lucide-react";
import { getErrorMessage } from "../../lib/api-client";
import { UploadedPicker } from "./UploadedPicker";

const OK = ["image/jpeg", "image/png", "image/webp"];
const MAX = 5 * 1024 * 1024;

function problem(f: File): string | null {
  if (!OK.includes(f.type)) return `${f.name}: use a JPG, PNG or WebP photo.`;
  if (f.size > MAX) return `${f.name} is over 5 MB. Choose a smaller photo.`;
  return null;
}

/** Click or drop: ONE picture. `upload` sends the file to the server and returns its public URL. */
export function ImageUploader({ value, onChange, upload, label = "Picture", hint, shape = "square", disabled, fromUploaded }: { value?: string | null; onChange: (url: string | null) => void; upload: (f: File) => Promise<string>; label?: string; hint?: string; shape?: "square" | "wide"; disabled?: boolean; /** Also offer pictures already uploaded for the catalogue. */ fromUploaded?: boolean }) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [err, setErr] = useState("");
  const send = async (files: FileList | File[] | null) => {
    const f = files && Array.from(files)[0];
    if (!f) return;
    const bad = problem(f);
    if (bad) return setErr(bad);
    setErr("");
    setBusy(true);
    try {
      onChange(await upload(f));
    } catch (e) {
      setErr(getErrorMessage(e));
    } finally {
      setBusy(false);
      if (ref.current) ref.current.value = "";
    }
  };
  const size = shape === "wide" ? "h-32 w-full max-w-[280px]" : "h-32 w-32";
  return (
    <div>
      <p className="mb-1.5 text-sm font-medium">{label}</p>
      <div className="flex flex-wrap items-start gap-3">
        <button
          type="button"
          disabled={busy || disabled}
          onClick={() => ref.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); void send(e.dataTransfer.files); }}
          aria-label={value ? `Change ${label.toLowerCase()}` : `Upload ${label.toLowerCase()}`}
          className={`relative flex ${size} shrink-0 flex-col items-center justify-center gap-1 overflow-hidden rounded-xl border-2 border-dashed text-xs font-semibold transition-colors disabled:opacity-60 ${over ? "border-[var(--color-primary)] bg-[#E8F0FE]" : "border-[#C9D3E3] bg-[#F7FAFF] hover:bg-[#EEF3FA]"}`}
        >
          {value ? <img src={value} alt="" className="absolute inset-0 h-full w-full object-cover" /> : <><UploadCloud className="h-6 w-6 text-[#5F6878]" /><span className="text-[#0E1A33]">Upload Picture</span><span className="font-normal text-[#5F6878]">Click or drop here</span></>}
          {busy && <span className="absolute inset-0 flex items-center justify-center bg-white/80 text-[#0E1A33]">Uploading...</span>}
        </button>
        {value && (
          <div className="flex flex-col gap-1.5">
            <button type="button" onClick={() => ref.current?.click()} disabled={busy || disabled} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[#D5DDEA] px-3 text-[13px] font-semibold hover:bg-gray-50"><Replace className="h-4 w-4" />Change</button>
            <button type="button" onClick={() => onChange(null)} disabled={busy || disabled} className="inline-flex h-9 items-center gap-1.5 rounded-lg px-3 text-[13px] font-semibold text-[#B42318] hover:bg-red-50"><Trash2 className="h-4 w-4" />Remove</button>
          </div>
        )}
      </div>
      <input ref={ref} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" onChange={(e) => void send(e.target.files)} />
      <p className="mt-1.5 text-xs text-[var(--color-text-secondary)]">{hint ?? "JPG, PNG or WebP, up to 5 MB."}</p>
      {err && <p className="mt-1 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
      {fromUploaded && !disabled && <UploadedPicker value={value} onPick={onChange} />}
    </div>
  );
}

/** Several pictures (a product's photos): the first is the main one. Click or drop any number at once. */
export function MultiImageUploader({ value, onChange, upload, max = 8 }: { value: string[]; onChange: (urls: string[]) => void; upload: (f: File) => Promise<string>; max?: number }) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(0);
  const [over, setOver] = useState(false);
  const [err, setErr] = useState("");
  const room = max - value.length;
  const send = async (list: FileList | File[] | null) => {
    const files = list ? Array.from(list) : [];
    if (!files.length) return;
    const bad = files.map(problem).find(Boolean);
    if (bad) return setErr(bad);
    if (files.length > room) setErr(`Only ${room} more photo${room === 1 ? "" : "s"} fit (up to ${max}). The first ${room} were added.`);
    else setErr("");
    const batch = files.slice(0, Math.max(room, 0));
    setBusy(batch.length);
    const added: string[] = [];
    try {
      for (const f of batch) {
        added.push(await upload(f));
        setBusy((n) => n - 1);
      }
    } catch (e) {
      setErr(getErrorMessage(e));
    } finally {
      if (added.length) onChange([...value, ...added]);
      setBusy(0);
      if (ref.current) ref.current.value = "";
    }
  };
  return (
    <div>
      <div
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); void send(e.dataTransfer.files); }}
        className={`rounded-2xl border-2 border-dashed p-4 transition-colors ${over ? "border-[var(--color-primary)] bg-[#E8F0FE]" : "border-[#C9D3E3] bg-[#F7FAFF]"}`}
      >
        <div className="flex flex-wrap gap-3">
          {value.map((u, i) => (
            <div key={u} className="relative">
              <img src={u} alt={`Photo ${i + 1}`} className="h-24 w-24 rounded-xl border border-[#E4E9F1] bg-white object-cover" />
              {i === 0 ? <span className="absolute bottom-1 left-1 rounded-full bg-[#0E1A33] px-1.5 py-0.5 text-[10px] font-bold text-white">Main</span> : (
                <button type="button" title="Make this the main photo" aria-label="Make main photo" onClick={() => onChange([u, ...value.filter((x) => x !== u)])} className="absolute bottom-1 left-1 rounded-full bg-white/95 px-1.5 py-0.5 text-[10px] font-bold text-[#0E1A33] shadow">Make Main</button>
              )}
              <button type="button" aria-label="Remove photo" onClick={() => onChange(value.filter((x) => x !== u))} className="absolute -right-1.5 -top-1.5 flex h-6 w-6 items-center justify-center rounded-full bg-white text-[#B42318] shadow ring-1 ring-[#E4E9F1]"><X className="h-3.5 w-3.5" /></button>
            </div>
          ))}
          {Array.from({ length: busy }).map((_, i) => <div key={`b${i}`} className="flex h-24 w-24 items-center justify-center rounded-xl border border-[#E4E9F1] bg-white text-xs text-[#5F6878]">Uploading...</div>)}
          {room > busy && (
            <button type="button" onClick={() => ref.current?.click()} disabled={busy > 0} className="flex h-24 w-24 flex-col items-center justify-center gap-1 rounded-xl border border-[#C9D3E3] bg-white text-xs font-semibold text-[#0E1A33] hover:bg-gray-50 disabled:opacity-50"><ImagePlus className="h-5 w-5" />Add Photos</button>
          )}
        </div>
        {value.length === 0 && busy === 0 && <p className="mt-3 text-sm text-[#5F6878]">Click <b>Add Photos</b> or drop pictures here. You can pick several at once.</p>}
      </div>
      <input ref={ref} type="file" multiple accept="image/jpeg,image/png,image/webp" className="hidden" onChange={(e) => void send(e.target.files)} />
      <p className="mt-1.5 text-xs text-[var(--color-text-secondary)]">Up to {max} photos, JPG, PNG or WebP, 5 MB each. The first photo is the main one.</p>
      {err && <p className="mt-1 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
    </div>
  );
}
