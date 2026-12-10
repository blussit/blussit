import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Search, X } from "lucide-react";
import { ShopProductArt } from "./ShopProductArt";
import { INR } from "../public/landing/shared";
import { priceOf } from "./ProductCard";
import { searchProducts } from "../../lib/shop";
import { IVORY, MUTED, NAVY, RULE } from "./tokens";
import type { ShopProduct } from "../../api/shop";

/**
 * The shop search. What is typed lives here, so each key press redraws only this box; the page hears about it a moment
 * later (and at once on Enter). Matching runs on the products already loaded, so suggestions appear instantly.
 */
export function SearchBox({ value, onSearch, products }: { value: string; onSearch: (q: string) => void; products: ShopProduct[] }) {
  const [text, setText] = useState(value);
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(-1);
  const navigate = useNavigate();
  const listId = useId();
  const sent = useRef(value);
  const search = useRef(onSearch);
  search.current = onSearch;
  // The page can change the search too (a banner button, Clear All).
  useEffect(() => {
    if (value !== sent.current) {
      sent.current = value;
      setText(value);
    }
  }, [value]);
  useEffect(() => {
    if (text === sent.current) return;
    const t = window.setTimeout(() => { sent.current = text; search.current(text); }, 180);
    return () => window.clearTimeout(t);
  }, [text]);

  const hits = useMemo(() => (text.trim() ? searchProducts(products, text).slice(0, 6) : []), [products, text]);
  const show = open && !!text.trim();
  const go = (p: ShopProduct) => { setOpen(false); navigate(`/products/${p.slug}`); };
  const submit = () => {
    setOpen(false);
    sent.current = text;
    search.current(text);
    document.getElementById("shop-results")?.scrollIntoView({ block: "start", behavior: "smooth" });
  };

  return (
    <div className="relative min-w-0 flex-1" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOpen(false); }}>
      <form role="search" onSubmit={(e) => { e.preventDefault(); if (at >= 0 && hits[at]) go(hits[at]); else submit(); }}>
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2" style={{ color: MUTED }} aria-hidden="true" />
        <input
          type="search"
          role="combobox"
          aria-label="Search products"
          aria-expanded={show}
          aria-controls={listId}
          aria-activedescendant={at >= 0 ? `${listId}-${at}` : undefined}
          autoComplete="off"
          enterKeyHint="search"
          placeholder="Search products"
          value={text}
          onFocus={() => setOpen(true)}
          onChange={(e) => { setText(e.target.value); setOpen(true); setAt(-1); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setAt((n) => Math.min(hits.length - 1, n + 1)); }
            else if (e.key === "ArrowUp") { e.preventDefault(); setAt((n) => Math.max(-1, n - 1)); }
            else if (e.key === "Escape") setOpen(false);
          }}
          className="h-10 w-full rounded-[10px] border bg-white pl-10 pr-9 text-[14px] outline-none transition-shadow placeholder:text-[#98A0B3] focus:shadow-[0_0_0_3px_rgba(35,64,142,0.18)] [&::-webkit-search-cancel-button]:hidden"
          style={{ borderColor: RULE, color: NAVY }}
        />
        {text && (
          <button type="button" aria-label="Clear search" onClick={() => { setText(""); sent.current = ""; search.current(""); }} className="absolute right-1.5 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-lg hover:bg-[#EEF1F8]" style={{ color: MUTED }}>
            <X className="h-4 w-4" />
          </button>
        )}
      </form>
      {show && (
        <div className="shop-panel absolute inset-x-0 top-[calc(100%+6px)] z-40 overflow-hidden !rounded-xl shadow-[0_24px_48px_-20px_rgba(15,26,58,0.35)]">
          <ul id={listId} role="listbox" aria-label="Suggestions">
            {hits.map((p, i) => {
              const { now, was } = priceOf(p);
              return (
                <li key={p.id} id={`${listId}-${i}`} role="option" aria-selected={i === at}>
                  <button type="button" tabIndex={-1} onMouseEnter={() => setAt(i)} onClick={() => go(p)} className="flex w-full items-center gap-3 px-3 py-2 text-left" style={{ backgroundColor: i === at ? IVORY : "#fff" }}>
                    <span className="flex h-11 w-11 shrink-0 items-end justify-center overflow-hidden rounded-lg" style={{ backgroundColor: p.images[0] ? "#fff" : IVORY }}><ShopProductArt p={p} className="h-full w-auto max-w-full" /></span>
                    <span className="min-w-0 flex-1"><span className="block truncate text-[13.5px] font-semibold" style={{ color: NAVY }}>{p.name}</span><span className="block truncate text-[12px]" style={{ color: MUTED }}>{[p.size_label, p.category?.name].filter(Boolean).join(", ")}</span></span>
                    <span className="shrink-0 text-right text-[13px] tabular-nums"><b className="block" style={{ color: NAVY }}>{INR(now)}</b>{was != null && <span className="text-[11.5px] text-[#98A0B3] line-through">{INR(was)}</span>}</span>
                  </button>
                </li>
              );
            })}
          </ul>
          {!hits.length && <p className="px-4 py-4 text-[13px]" style={{ color: MUTED }}>Nothing matches “{text.trim()}”.</p>}
        </div>
      )}
    </div>
  );
}
