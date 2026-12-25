import { useRef, useState } from "react";
import { ArrowLeft, ArrowRight, ImagePlus, Play, Link2, Trash2, Video } from "lucide-react";
import { getErrorMessage } from "../../../lib/api-client";
import { youtubeId, type MediaItem } from "../../../api/shop";

const IMAGE_OK = ["image/jpeg", "image/png", "image/webp"];
const IMAGE_MAX = 5 * 1024 * 1024;
const VIDEO_OK = ["video/mp4", "video/webm"];
const VIDEO_MAX = 30 * 1024 * 1024;
/** Same shapes the server accepts (watch, youtu.be, embed, shorts, live). */
const YT = /(?:youtu\.be\/|youtube(?:-nocookie)?\.com\/(?:watch\?(?:.*&)?v=|embed\/|shorts\/|live\/))([A-Za-z0-9_-]{11})/;

function imageProblem(f: File): string | null {
  if (!IMAGE_OK.includes(f.type)) return `${f.name}: use a JPG, PNG or WebP picture.`;
  if (f.size > IMAGE_MAX) return `${f.name} is over 5 MB. Choose a smaller picture.`;
  return null;
}

function videoProblem(f: File): string | null {
  if (!VIDEO_OK.includes(f.type)) return `${f.name}: use an MP4 or WebM video.`;
  if (f.size > VIDEO_MAX) return `${f.name} is over 30 MB. Choose a shorter video.`;
  return null;
}

const move = <T,>(list: T[], from: number, to: number): T[] => {
  if (from === to || to < 0 || to >= list.length) return list;
  const next = list.slice();
  const [it] = next.splice(from, 1);
  next.splice(to, 0, it);
  return next;
};

function Thumb({ item }: { item: MediaItem }) {
  if (item.type === "image") return <img src={item.url} alt="" loading="lazy" decoding="async" draggable={false} className="absolute inset-0 h-full w-full object-cover" />;
  if (item.type === "video") {
    return (
      <>
        <video src={`${item.url}#t=0.1`} preload="metadata" muted playsInline className="pointer-events-none absolute inset-0 h-full w-full bg-black object-cover" />
        <span className="absolute inset-0 flex items-center justify-center"><span className="flex h-9 w-9 items-center justify-center rounded-full bg-black/60 text-white"><Play className="h-4 w-4 fill-current" /></span></span>
      </>
    );
  }
  const id = youtubeId(item.url);
  return (
    <>
      {id ? <img src={`https://img.youtube.com/vi/${id}/hqdefault.jpg`} alt="" loading="lazy" decoding="async" draggable={false} className="absolute inset-0 h-full w-full object-cover" /> : <span className="absolute inset-0 bg-gray-200" />}
      <span className="absolute inset-0 flex items-center justify-center"><span className="flex h-9 w-9 items-center justify-center rounded-full bg-[#FF0033] text-white"><Play className="h-4 w-4 fill-current" /></span></span>
    </>
  );
}

const KIND_LABEL: Record<MediaItem["type"], string> = { image: "Picture", video: "Video", youtube: "YouTube" };

/**
 * Pictures and videos of one product in ONE ordered list, exactly the order customers see (first = cover).
 * Reorder by dragging a tile or with the Move Earlier / Move Later buttons (keyboard and touch friendly).
 */
export function ProductMediaManager({ value, onChange, uploadImage, uploadVideo, max = 12 }: { value: MediaItem[]; onChange: (items: MediaItem[]) => void; uploadImage: (f: File) => Promise<string>; uploadVideo: (f: File) => Promise<string>; max?: number }) {
  const imgRef = useRef<HTMLInputElement>(null);
  const vidRef = useRef<HTMLInputElement>(null);
  const latest = useRef(value);
  latest.current = value;
  const [busyImages, setBusyImages] = useState(0);
  const [busyVideo, setBusyVideo] = useState(false);
  const [err, setErr] = useState("");
  const [yt, setYt] = useState("");
  const [ytErr, setYtErr] = useState("");
  const [drag, setDrag] = useState<number | null>(null);
  const [over, setOver] = useState<number | null>(null);
  const [fileOver, setFileOver] = useState(false);
  const busy = busyImages > 0 || busyVideo;
  const room = max - value.length - busyImages - (busyVideo ? 1 : 0);

  const commit = (next: MediaItem[]) => { latest.current = next; onChange(next); };
  const append = (item: MediaItem) => commit([...latest.current, item]);

  const sendImages = async (list: FileList | File[] | null) => {
    const files = list ? Array.from(list) : [];
    if (!files.length) return;
    const bad = files.map(imageProblem).find(Boolean);
    if (bad) return setErr(bad);
    if (files.length > room) setErr(room <= 0 ? `Up to ${max} pictures and videos fit.` : `Only ${room} more fit (up to ${max}). The first ${room} were added.`);
    else setErr("");
    const batch = files.slice(0, Math.max(room, 0));
    setBusyImages(batch.length);
    try {
      for (const f of batch) {
        append({ type: "image", url: await uploadImage(f) });
        setBusyImages((n) => n - 1);
      }
    } catch (e) {
      setErr(getErrorMessage(e));
    } finally {
      setBusyImages(0);
      if (imgRef.current) imgRef.current.value = "";
    }
  };

  const sendVideo = async (list: FileList | null) => {
    const f = list?.[0];
    if (!f) return;
    if (room <= 0) return setErr(`Up to ${max} pictures and videos fit.`);
    const bad = videoProblem(f);
    if (bad) { if (vidRef.current) vidRef.current.value = ""; return setErr(bad); }
    setErr("");
    setBusyVideo(true);
    try {
      append({ type: "video", url: await uploadVideo(f) });
    } catch (e) {
      setErr(getErrorMessage(e));
    } finally {
      setBusyVideo(false);
      if (vidRef.current) vidRef.current.value = "";
    }
  };

  const addYoutube = () => {
    const m = YT.exec(yt.trim());
    if (!m) return setYtErr("Paste a YouTube link, for example https://youtu.be/abcdefghijk");
    if (room <= 0) return setYtErr(`Up to ${max} pictures and videos fit.`);
    append({ type: "youtube", url: `https://www.youtube.com/watch?v=${m[1]}` });
    setYt("");
    setYtErr("");
  };

  const reorder = (from: number, to: number) => commit(move(latest.current, from, to));
  const endDrag = () => { setDrag(null); setOver(null); };

  return (
    <div>
      <div
        onDragOver={(e) => { if (drag === null && e.dataTransfer.types.includes("Files")) { e.preventDefault(); setFileOver(true); } }}
        onDragLeave={() => setFileOver(false)}
        onDrop={(e) => { if (drag === null && e.dataTransfer.files.length) { e.preventDefault(); setFileOver(false); void sendImages(e.dataTransfer.files); } }}
        className={`rounded-2xl border-2 border-dashed p-3 transition-colors sm:p-4 ${fileOver ? "border-[var(--color-primary)] bg-[#E8F0FE]" : "border-[#C9D3E3] bg-[#F7FAFF]"}`}
      >
        {(value.length > 0 || busy) && (
          <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4" aria-label="Pictures and videos, in the order customers see them">
            {value.map((m, i) => {
              const target = over === i && drag !== null && drag !== i;
              return (
                <li
                  key={`${i}-${m.url}`}
                  draggable
                  onDragStart={(e) => { setDrag(i); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(i)); }}
                  onDragOver={(e) => { if (drag !== null) { e.preventDefault(); e.dataTransfer.dropEffect = "move"; if (over !== i) setOver(i); } }}
                  onDrop={(e) => { if (drag !== null) { e.preventDefault(); reorder(drag, i); } endDrag(); }}
                  onDragEnd={endDrag}
                  className={`relative min-w-0 rounded-xl border bg-white p-1.5 transition-opacity ${drag === i ? "opacity-40" : ""} ${target ? "border-[var(--color-primary)] ring-2 ring-[var(--color-primary)]/30" : "border-[#E4E9F1]"}`}
                >
                  {target && <span aria-hidden="true" className={`absolute -bottom-1 -top-1 z-10 w-1 rounded-full bg-[var(--color-primary)] ${drag !== null && drag < i ? "-right-2" : "-left-2"}`} />}
                  <div className="relative aspect-square cursor-grab overflow-hidden rounded-lg bg-gray-100 active:cursor-grabbing">
                    <Thumb item={m} />
                    <span className={`absolute left-1 top-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${i === 0 ? "bg-[#0E1A33] text-white" : "bg-white/95 text-[#0E1A33] shadow"}`}>{i === 0 ? "Cover" : `${i + 1} · ${KIND_LABEL[m.type]}`}</span>
                    {i === 0 && m.type !== "image" && <span className="absolute bottom-1 left-1 rounded-full bg-white/95 px-2 py-0.5 text-[10px] font-bold text-[#0E1A33] shadow">{KIND_LABEL[m.type]}</span>}
                  </div>
                  <div className="mt-1.5 flex items-center gap-1">
                    <button type="button" aria-label={`Move Earlier: item ${i + 1}`} title="Move Earlier" disabled={i === 0} onClick={() => reorder(i, i - 1)} className="flex h-10 flex-1 items-center justify-center rounded-lg border border-[#D5DDEA] text-[#0E1A33] hover:bg-gray-50 disabled:opacity-30 sm:h-8"><ArrowLeft className="h-4 w-4" /></button>
                    <button type="button" aria-label={`Move Later: item ${i + 1}`} title="Move Later" disabled={i === value.length - 1} onClick={() => reorder(i, i + 1)} className="flex h-10 flex-1 items-center justify-center rounded-lg border border-[#D5DDEA] text-[#0E1A33] hover:bg-gray-50 disabled:opacity-30 sm:h-8"><ArrowRight className="h-4 w-4" /></button>
                    <button type="button" aria-label={`Remove: item ${i + 1}`} title="Remove" onClick={() => commit(value.filter((_, j) => j !== i))} className="flex h-10 flex-1 items-center justify-center rounded-lg border border-[#F1C9C5] text-[#B42318] hover:bg-red-50 sm:h-8"><Trash2 className="h-4 w-4" /></button>
                  </div>
                  {i > 0 && <button type="button" onClick={() => reorder(i, 0)} className="mt-1 flex h-10 w-full items-center justify-center rounded-lg text-xs font-semibold text-[var(--color-primary)] hover:bg-[#EEF3FA] sm:h-8">Make Cover</button>}
                </li>
              );
            })}
            {Array.from({ length: busyImages }).map((_, i) => (
              <li key={`bi${i}`} className="min-w-0 rounded-xl border border-[#E4E9F1] bg-white p-1.5"><div className="flex aspect-square items-center justify-center rounded-lg bg-gray-100 text-xs text-[#5F6878]">Uploading…</div></li>
            ))}
            {busyVideo && <li className="min-w-0 rounded-xl border border-[#E4E9F1] bg-white p-1.5"><div className="flex aspect-square items-center justify-center rounded-lg bg-gray-100 px-2 text-center text-xs text-[#5F6878]">Uploading Video…</div></li>}
          </ul>
        )}
        {value.length === 0 && !busy && <p className="mb-3 text-sm text-[#5F6878]">Add pictures or a video, or drop pictures here. The first one is the cover.</p>}
        <div className={`flex flex-wrap gap-2 ${value.length > 0 || busy ? "mt-3" : ""}`}>
          <button type="button" onClick={() => imgRef.current?.click()} disabled={busy || room <= 0} className="inline-flex h-10 items-center gap-1.5 rounded-lg border border-[#C9D3E3] bg-white px-3 text-sm font-semibold text-[#0E1A33] hover:bg-gray-50 disabled:opacity-50"><ImagePlus className="h-4 w-4" />Add Pictures</button>
          <button type="button" onClick={() => vidRef.current?.click()} disabled={busy || room <= 0} className="inline-flex h-10 items-center gap-1.5 rounded-lg border border-[#C9D3E3] bg-white px-3 text-sm font-semibold text-[#0E1A33] hover:bg-gray-50 disabled:opacity-50"><Video className="h-4 w-4" />{busyVideo ? "Uploading…" : "Upload Video"}</button>
        </div>
        <form className="mt-3 flex flex-wrap items-start gap-2" onSubmit={(e) => { e.preventDefault(); addYoutube(); }}>
          <div className="min-w-0 flex-1 basis-56">
            <input value={yt} onChange={(e) => { setYt(e.target.value); setYtErr(""); }} aria-label="YouTube Link" aria-invalid={ytErr ? true : undefined} placeholder="Paste a YouTube link" className={`h-10 w-full rounded-lg border bg-white px-3 text-sm outline-none focus:border-[var(--color-primary)] ${ytErr ? "border-[var(--color-error)]" : "border-[#D5DDEA]"}`} />
            {ytErr && <p className="mt-1 text-xs text-[var(--color-error)]" role="alert">{ytErr}</p>}
          </div>
          <button type="submit" disabled={!yt.trim() || room <= 0} className="inline-flex h-10 items-center gap-1.5 rounded-lg border border-[#C9D3E3] bg-white px-3 text-sm font-semibold text-[#0E1A33] hover:bg-gray-50 disabled:opacity-50"><Link2 className="h-4 w-4" />Add YouTube Link</button>
        </form>
      </div>
      <input ref={imgRef} type="file" multiple accept="image/jpeg,image/png,image/webp" className="hidden" aria-label="Choose Pictures" onChange={(e) => void sendImages(e.target.files)} />
      <input ref={vidRef} type="file" accept="video/mp4,video/webm" className="hidden" aria-label="Choose Video" onChange={(e) => void sendVideo(e.target.files)} />
      <p className="mt-1.5 text-xs text-[var(--color-text-secondary)]">Up to {max} items. Pictures: JPG, PNG or WebP, 5 MB each. One video at a time: MP4 or WebM, up to 30 MB. Drag a tile, or use the arrows, to change the order.</p>
      {err && <p className="mt-1 text-sm text-[var(--color-error)]" role="alert">{err}</p>}
    </div>
  );
}
