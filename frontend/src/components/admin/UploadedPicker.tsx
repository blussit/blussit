import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Images } from "lucide-react";
import { Spinner } from "../ui";
import { adminCatalogApi } from "../../api/admin";

/** "Choose From Uploaded": pictures already uploaded for the catalogue, to use again instead of uploading a copy. */
export function UploadedPicker({ value, onPick }: { value?: string | null; onPick: (url: string) => void }) {
  const [open, setOpen] = useState(false);
  const { data, isLoading, isError } = useQuery({ queryKey: ["catalogue-images"], queryFn: adminCatalogApi.images, enabled: open, staleTime: 0 });
  return (
    <div className="mt-2">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[#D5DDEA] px-3 text-[13px] font-semibold hover:bg-gray-50">
        <Images className="h-4 w-4" />{open ? "Close" : "Choose From Uploaded"}
      </button>
      {open && (
        <div className="mt-2 rounded-xl border border-[#E4E9F1] p-2">
          {isLoading ? <Spinner /> : isError ? <p className="p-2 text-sm text-[var(--color-error)]">Couldn't load the pictures.</p> : !data?.length ? <p className="p-2 text-sm text-[var(--color-text-secondary)]">No pictures uploaded yet.</p> : (
            <div className="grid max-h-52 grid-cols-3 gap-2 overflow-y-auto sm:grid-cols-5">
              {data.map((url) => (
                <button key={url} type="button" onClick={() => { onPick(url); setOpen(false); }} aria-pressed={url === value} className={`aspect-square overflow-hidden rounded-lg border-2 ${url === value ? "border-[var(--color-primary)]" : "border-transparent hover:border-[#C9D3E3]"}`}>
                  <img src={url} alt="Uploaded" loading="lazy" decoding="async" className="h-full w-full object-cover" />
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
