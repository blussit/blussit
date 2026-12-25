import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, ImagePlus, Pencil, Plus, Trash2, X } from "lucide-react";
import { Button, Input, Spinner } from "../ui";
import { adminCatalogApi } from "../../api/admin";
import { getErrorMessage } from "../../lib/api-client";
import type { ServiceIncludeItem } from "../../types";

/** The words in a service's old description line that point at a library tile (so existing services open pre-ticked). */
const KEYWORDS: [RegExp, string][] = [
  [/waterless/i, "waterless-exterior-clean"],
  [/pressure/i, "exterior-pressure-wash"],
  [/bike/i, "bike-foam-wash"],
  [/vacuum/i, "interior-vacuum"],
  [/dust/i, "interior-dusting"],
  [/dashboard/i, "dashboard-polish"],
  [/seat/i, "seat-cleaning"],
  [/floor|mats?\b/i, "floor-mats-cleaning"],
  [/pedal|door|gate/i, "pedal-door-cleaning"],
  [/tyre|tire/i, "tyre-polish"],
  [/polish|wax/i, "body-polish"],
  [/foam|exterior/i, "exterior-foam-wash"],
];

/** Old description lines -> the library tiles they mean, plus the lines nothing matched. */
export function tilesFromDescription(description: string | null | undefined, library: ServiceIncludeItem[]): { ids: string[]; extra: string[] } {
  const bySlug = new Map(library.map((i) => [i.slug, i.id]));
  const ids: string[] = [];
  const extra: string[] = [];
  for (const raw of (description ?? "").split(/\r?\n/)) {
    const line = raw.replace(/^[\s\-–—•*✓✔·]+/, "").trim();
    if (!line) continue;
    // "Foam wash, vacuum & dashboard polish" names three things: tick every one it mentions.
    const hits = KEYWORDS.filter(([re]) => re.test(line)).map(([, slug]) => bySlug.get(slug)).filter((x): x is string => !!x);
    if (!hits.length) extra.push(line);
    for (const h of hits) if (!ids.includes(h)) ids.push(h);
  }
  return { ids, extra };
}

function Tile({ item, state, blocked, onClick }: { item: ServiceIncludeItem; state: "off" | "in" | "out"; blocked: boolean; onClick: () => void }) {
  const on = state !== "off";
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={blocked}
      aria-pressed={on}
      className={`relative flex flex-col items-center gap-1 rounded-xl border p-2 text-center text-[12px] font-semibold leading-tight transition-colors disabled:cursor-not-allowed disabled:opacity-35 ${
        state === "in" ? "border-[#0A66F0] bg-[#EEF4FF]" : state === "out" ? "border-[#E5484D] bg-[#FFF1F1]" : "border-[#E4E9F1] bg-white hover:bg-[#F5F8FC]"
      }`}
    >
      <img src={item.image} alt="" className="h-12 w-12 object-contain" loading="lazy" decoding="async" />
      <span>{item.name}</span>
      {on && (
        <span className={`absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-full text-white ${state === "in" ? "bg-[#0A66F0]" : "bg-[#E5484D]"}`}>
          {state === "in" ? <Check className="h-3 w-3" strokeWidth={3.4} /> : <X className="h-3 w-3" strokeWidth={3.4} />}
        </span>
      )}
    </button>
  );
}

/** Tick tiles for what a service covers and what it leaves out; new tiles (a tag and a picture) are added right here. */
export function ServiceIncludesPicker({
  library,
  included,
  excluded,
  onChange,
}: {
  library: ServiceIncludeItem[];
  included: string[];
  excluded: string[];
  onChange: (next: { included: string[]; excluded: string[] }) => void;
}) {
  const qc = useQueryClient();
  const [adding, setAdding] = useState<"in" | "out" | null>(null);
  const [name, setName] = useState("");
  const [image, setImage] = useState("");
  const [uploading, setUploading] = useState(false);
  const [err, setErr] = useState("");
  const [manage, setManage] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const tiles = library.filter((i) => i.is_active);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["include-items-admin"] });
    void qc.invalidateQueries({ queryKey: ["include-items"] });
  };
  const rename = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) => adminCatalogApi.updateIncludeItem(id, { name }),
    onSuccess: refresh,
    onError: (e) => setErr(getErrorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (id: string) => adminCatalogApi.deleteIncludeItem(id),
    onSuccess: (_d, id) => {
      refresh();
      onChange({ included: included.filter((x) => x !== id), excluded: excluded.filter((x) => x !== id) });
    },
    onError: (e) => setErr(getErrorMessage(e)),
  });

  const toggle = (id: string, list: "in" | "out") => {
    if (list === "in") onChange({ included: included.includes(id) ? included.filter((x) => x !== id) : [...included, id], excluded });
    else onChange({ included, excluded: excluded.includes(id) ? excluded.filter((x) => x !== id) : [...excluded, id] });
  };

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setErr("");
    setUploading(true);
    try {
      setImage(await adminCatalogApi.uploadImage(file));
    } catch (e) {
      setErr(getErrorMessage(e));
    } finally {
      setUploading(false);
    }
  };
  const create = useMutation({
    mutationFn: () => adminCatalogApi.createIncludeItem({ name: name.trim(), image }),
    onSuccess: (item) => {
      void qc.invalidateQueries({ queryKey: ["include-items-admin"] });
      void qc.invalidateQueries({ queryKey: ["include-items"] });
      if (adding === "in") onChange({ included: [...included, item.id], excluded });
      else onChange({ included, excluded: [...excluded, item.id] });
      setAdding(null);
      setName("");
      setImage("");
    },
    onError: (e) => setErr(getErrorMessage(e)),
  });

  const grid = (list: "in" | "out") => {
    const mine = list === "in" ? included : excluded;
    const other = list === "in" ? excluded : included;
    return (
      <>
        <div className="grid grid-cols-3 gap-2 sm:grid-cols-4">
          {tiles.map((t) =>
            manage ? (
              <div key={t.id} className="flex flex-col items-center gap-1 rounded-xl border border-[#E4E9F1] bg-white p-2 text-center text-[12px] font-semibold leading-tight">
                <img src={t.image} alt="" className="h-12 w-12 object-contain" loading="lazy" decoding="async" />
                <span>{t.name}</span>
                <span className="flex gap-1">
                  <button type="button" aria-label={`Rename ${t.name}`} className="rounded-md p-1.5 hover:bg-gray-100" onClick={() => { const n = window.prompt("New tag for this item", t.name); if (n && n.trim().length >= 2 && n.trim() !== t.name) rename.mutate({ id: t.id, name: n.trim() }); }}>
                    <Pencil className="h-3.5 w-3.5" />
                  </button>
                  <button type="button" aria-label={`Delete ${t.name}`} className="rounded-md p-1.5 text-[var(--color-error)] hover:bg-red-50" onClick={() => { if (window.confirm(`Delete "${t.name}"? It must not be on any service.`)) remove.mutate(t.id); }}>
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </span>
              </div>
            ) : (
              <Tile key={t.id} item={t} state={mine.includes(t.id) ? list : "off"} blocked={other.includes(t.id)} onClick={() => toggle(t.id, list)} />
            ),
          )}
          <button
            type="button"
            onClick={() => { setAdding(adding === list ? null : list); setErr(""); }}
            className="flex min-h-[88px] flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-[#B8C4D6] text-[12px] font-semibold text-[var(--color-text-secondary)] hover:bg-[#F5F8FC]"
          >
            <Plus className="h-5 w-5" />
            New Item
          </button>
        </div>
        {adding === list && (
          <div className="mt-3 space-y-3 rounded-xl border border-[#E4E9F1] bg-[#FAFBFD] p-3">
            <Input label="Tag" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder="Wheel Arch Clean" />
            <div className="flex items-center gap-3">
              <input ref={fileRef} type="file" accept="image/jpeg,image/png,image/webp" className="hidden" onChange={(e) => { void upload(e.target.files?.[0]); e.target.value = ""; }} />
              <button
                type="button"
                onClick={() => fileRef.current?.click()}
                className="flex h-16 w-16 shrink-0 items-center justify-center overflow-hidden rounded-xl border border-dashed border-[#B8C4D6] bg-white text-[var(--color-text-secondary)]"
                aria-label="Upload the item's picture"
              >
                {uploading ? <Spinner /> : image ? <img src={image} alt="" className="h-full w-full object-contain" /> : <ImagePlus className="h-5 w-5" />}
              </button>
              <p className="text-xs text-[var(--color-text-secondary)]">Small picture of the item (JPG, PNG or WebP, up to 5 MB). A square picture on a plain background looks best.</p>
            </div>
            {err && <p className="text-xs text-[var(--color-error)]">{err}</p>}
            <div className="flex justify-end gap-2">
              <Button type="button" size="sm" variant="ghost" onClick={() => setAdding(null)}>Cancel</Button>
              <Button type="button" size="sm" disabled={name.trim().length < 2 || !image || uploading} isLoading={create.isPending} onClick={() => create.mutate()}>Add Item</Button>
            </div>
          </div>
        )}
      </>
    );
  };

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs text-[var(--color-text-secondary)]">{manage ? "Rename or delete items. A deleted item must not be on any service." : "Tick the items this service covers and leaves out."}</span>
        <Button type="button" size="sm" variant="ghost" className="shrink-0 whitespace-nowrap" onClick={() => setManage((m) => !m)}>{manage ? "Done" : "Edit Items"}</Button>
      </div>
      {err && <p className="text-xs text-[var(--color-error)]">{err}</p>}
      <div>
        <p className="mb-2 text-sm font-medium text-[var(--color-text-primary)]">What&apos;s Included <span className="font-normal text-[var(--color-text-secondary)]">({included.length} Picked)</span></p>
        {grid("in")}
      </div>
      <div>
        <p className="mb-2 text-sm font-medium text-[var(--color-text-primary)]">Not Included <span className="font-normal text-[var(--color-text-secondary)]">({excluded.length} Picked)</span></p>
        {grid("out")}
      </div>
    </div>
  );
}
