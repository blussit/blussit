import { useRef, useState } from "react";
import Cropper, { type Area } from "react-easy-crop";
import { Replace, Trash2, UploadCloud } from "lucide-react";
import { getErrorMessage } from "../../lib/api-client";
import { cropImageToFile } from "../../lib/cropImage";
import { useBodyScrollLock } from "../../hooks/useBodyScrollLock";
import { Button } from "../ui";

const OK = ["image/jpeg", "image/png", "image/webp"];
const MAX = 5 * 1024 * 1024;

function problem(f: File): string | null {
  if (!OK.includes(f.type)) return `${f.name}: use a JPG, PNG or WebP photo.`;
  if (f.size > MAX) return `${f.name} is over 5 MB. Choose a smaller photo.`;
  return null;
}

/** One picture, cropped to an exact shape before it uploads — so every banner comes out the
 *  size the carousel actually shows it at, instead of a stretched or oddly-cut photo. */
export function ImageCropUploader({
  value,
  onChange,
  upload,
  aspect,
  label = "Picture",
  hint,
  disabled,
}: {
  value?: string | null;
  onChange: (url: string | null) => void;
  upload: (f: File) => Promise<string>;
  aspect: number;
  label?: string;
  hint?: string;
  disabled?: boolean;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const [raw, setRaw] = useState<string | null>(null); // object URL of the just-picked file, mid-crop
  const [crop, setCrop] = useState({ x: 0, y: 0 });
  const [zoom, setZoom] = useState(1);
  const [area, setArea] = useState<Area | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useBodyScrollLock(!!raw);

  const pick = (files: FileList | File[] | null) => {
    const f = files && Array.from(files)[0];
    if (!f) return;
    const bad = problem(f);
    if (bad) return setErr(bad);
    setErr("");
    setCrop({ x: 0, y: 0 });
    setZoom(1);
    setArea(null);
    setRaw(URL.createObjectURL(f));
  };

  const cancelCrop = () => {
    if (raw) URL.revokeObjectURL(raw);
    setRaw(null);
    if (ref.current) ref.current.value = "";
  };

  const confirm = async () => {
    if (!raw || !area) return;
    setBusy(true);
    try {
      const file = await cropImageToFile(raw, area, "banner.jpg");
      onChange(await upload(file));
      cancelCrop();
    } catch (e) {
      setErr(getErrorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <p className="mb-1.5 text-sm font-medium">{label}</p>
      <div className="flex flex-wrap items-start gap-3">
        <button
          type="button"
          disabled={disabled}
          onClick={() => ref.current?.click()}
          aria-label={value ? `Change ${label.toLowerCase()}` : `Upload ${label.toLowerCase()}`}
          style={{ aspectRatio: aspect }}
          className="relative flex w-full max-w-[360px] shrink-0 flex-col items-center justify-center gap-1 overflow-hidden rounded-xl border-2 border-dashed border-[#C9D3E3] bg-[#F7FAFF] text-xs font-semibold transition-colors hover:bg-[#EEF3FA] disabled:opacity-60"
        >
          {value ? (
            <img src={value} alt="" className="absolute inset-0 h-full w-full object-cover" />
          ) : (
            <>
              <UploadCloud className="h-6 w-6 text-[#5F6878]" />
              <span className="text-[#0E1A33]">Upload Picture</span>
              <span className="font-normal text-[#5F6878]">Click to choose, then crop it to fit</span>
            </>
          )}
        </button>
        {value && (
          <div className="flex flex-col gap-1.5">
            <button type="button" onClick={() => ref.current?.click()} disabled={disabled} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[#D5DDEA] px-3 text-[13px] font-semibold hover:bg-gray-50"><Replace className="h-4 w-4" />Change</button>
            <button type="button" onClick={() => onChange(null)} disabled={disabled} className="inline-flex h-9 items-center gap-1.5 rounded-lg px-3 text-[13px] font-semibold text-[#B42318] hover:bg-red-50"><Trash2 className="h-4 w-4" />Remove</button>
          </div>
        )}
      </div>
      <input ref={ref} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" onChange={(e) => pick(e.target.files)} />
      <p className="mt-1.5 text-xs text-[var(--color-text-secondary)]">{hint ?? "JPG, PNG or WebP, up to 5 MB."}</p>
      {err && <p className="mt-1 text-sm text-[var(--color-error)]" role="alert">{err}</p>}

      {raw && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-gray-900/50 p-4" role="dialog" aria-modal="true" aria-label="Crop picture">
          <div className="w-full max-w-lg rounded-2xl border border-[var(--color-card-border)] bg-white p-5 shadow-[0_24px_60px_-16px_rgba(0,0,0,0.28)] sm:p-6">
            <h2 className="mb-3 text-base font-bold">Crop Picture</h2>
            <div className="relative h-72 w-full overflow-hidden rounded-xl bg-black">
              <Cropper image={raw} crop={crop} zoom={zoom} aspect={aspect} onCropChange={setCrop} onZoomChange={setZoom} onCropComplete={(_area, px) => setArea(px)} />
            </div>
            <div className="mt-3 flex items-center gap-3">
              <span className="text-xs font-medium text-[var(--color-text-secondary)]">Zoom</span>
              <input type="range" min={1} max={3} step={0.01} value={zoom} onChange={(e) => setZoom(Number(e.target.value))} className="flex-1" aria-label="Zoom" />
            </div>
            <p className="mt-2 text-xs text-[var(--color-text-secondary)]">Drag to reposition, use the slider to zoom.</p>
            {err && <p className="mt-2 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
            <div className="mt-4 flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={cancelCrop} disabled={busy}>Cancel</Button>
              <Button type="button" onClick={() => void confirm()} isLoading={busy} disabled={!area}>Use This Crop</Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
