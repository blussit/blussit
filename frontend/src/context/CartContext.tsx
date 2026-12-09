import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { shopApi, type CartLineInput, type Quote } from "../api/shop";

const KEY = "blussit:cart2";
export const MAX_QTY = 10;

interface CartValue {
  /** What is in the cart: just kind, id and quantity. Prices, names and stock always come from the server's quote. */
  lines: CartLineInput[];
  count: number;
  quote: Quote | undefined;
  quoting: boolean;
  qtyOf: (id: string, kind?: "product" | "combo") => number;
  add: (id: string, qty?: number, kind?: "product" | "combo") => void;
  setQty: (id: string, qty: number, kind?: "product" | "combo") => void;
  remove: (id: string, kind?: "product" | "combo") => void;
  clear: () => void;
  open: boolean;
  setOpen: (v: boolean) => void;
}

const noop = () => {};
// Without a provider (the build-time prerender) the cart is simply empty.
const EMPTY: CartValue = { lines: [], count: 0, quote: undefined, quoting: false, qtyOf: () => 0, add: noop, setQty: noop, remove: noop, clear: noop, open: false, setOpen: noop };
const Ctx = createContext<CartValue>(EMPTY);

function read(): CartLineInput[] {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "[]");
    return Array.isArray(raw) ? raw.filter((l) => l && typeof l.id === "string" && (l.kind === "product" || l.kind === "combo") && Number(l.qty) > 0).slice(0, 30) : [];
  } catch {
    return [];
  }
}

/** The shop cart: ids and quantities in localStorage; the server prices them (GET the quote) so a stale price can never be paid. */
export function CartProvider({ children }: { children: ReactNode }) {
  const [lines, setLines] = useState<CartLineInput[]>([]);
  const [open, setOpen] = useState(false);
  const loaded = useRef(false);

  useEffect(() => {
    setLines(read());
    loaded.current = true;
  }, []);
  useEffect(() => {
    const onStorage = (e: StorageEvent) => e.key === KEY && setLines(read());
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const commit = useCallback((next: CartLineInput[]) => {
    setLines(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      /* storage blocked: the cart still works for this visit */
    }
  }, []);

  const key = JSON.stringify(lines.map((l) => [l.kind, l.id, l.qty]));
  const { data: quote, isFetching } = useQuery({
    queryKey: ["shop-cart-quote", key],
    enabled: lines.length > 0,
    placeholderData: (prev) => prev,
    staleTime: 20_000,
    retry: false,
    queryFn: async () => {
      try {
        return await shopApi.quote({ items: lines });
      } catch {
        // Something in the cart is gone (a hidden or deleted product). Keep what still exists.
        const keep: CartLineInput[] = [];
        for (const l of lines) {
          try {
            await shopApi.quote({ items: [l] });
            keep.push(l);
          } catch {
            /* drop it */
          }
        }
        if (keep.length !== lines.length) commit(keep);
        return keep.length ? shopApi.quote({ items: keep }) : (undefined as unknown as Quote);
      }
    },
  });

  const value = useMemo<CartValue>(() => {
    const same = (l: CartLineInput, id: string, kind: string) => l.id === id && l.kind === kind;
    const clamp = (q: number) => Math.max(0, Math.min(MAX_QTY, Math.floor(q)));
    return {
      lines,
      count: lines.reduce((n, l) => n + l.qty, 0),
      quote: lines.length ? quote : undefined,
      quoting: isFetching,
      qtyOf: (id, kind = "product") => lines.find((l) => same(l, id, kind))?.qty ?? 0,
      add: (id, qty = 1, kind = "product") => {
        const cur = lines.find((l) => same(l, id, kind));
        commit(cur ? lines.map((l) => (l === cur ? { ...l, qty: clamp(l.qty + qty) } : l)) : [...lines, { kind, id, qty: clamp(qty) }].slice(0, 30));
      },
      setQty: (id, qty, kind = "product") => commit(clamp(qty) === 0 ? lines.filter((l) => !same(l, id, kind)) : lines.map((l) => (same(l, id, kind) ? { ...l, qty: clamp(qty) } : l))),
      remove: (id, kind = "product") => commit(lines.filter((l) => !same(l, id, kind))),
      clear: () => commit([]),
      open,
      setOpen,
    };
  }, [lines, quote, isFetching, open, commit]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useCart = () => useContext(Ctx);
