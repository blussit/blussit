import { shopReadable, useShopState } from "../hooks/useShopState";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { shopApi, type CartLineInput, type Quote } from "../api/shop";
import { getErrorStatus } from "../lib/api-client";
import { useAuth } from "./AuthContext";

const KEY = "blussit:cart2";
export const MAX_QTY = 10;

interface CartValue {
  /** What is in the cart: just kind, id and quantity. Prices, names and stock always come from the server's quote. */
  lines: CartLineInput[];
  count: number;
  quote: Quote | undefined;
  quoting: boolean;
  /** True when the server could not be reached for the price check (the cart itself is kept). */
  quoteFailed: boolean;
  retryQuote: () => void;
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
const EMPTY: CartValue = { lines: [], count: 0, quote: undefined, quoting: false, quoteFailed: false, retryQuote: noop, qtyOf: () => 0, add: noop, setQty: noop, remove: noop, clear: noop, open: false, setOpen: noop };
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
  const [hydrated, setHydrated] = useState(false);
  const loaded = useRef(false);
  const { user } = useAuth();

  useEffect(() => {
    setLines(read());
    loaded.current = true;
    setHydrated(true);
  }, []);
  useEffect(() => {
    const onStorage = (e: StorageEvent) => e.key === KEY && setLines(read());
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  // Mirrors the cart server-side while signed in, purely for the admin's cart-recovery list — a
  // best-effort, fire-and-forget push, never awaited by anything the customer is doing. Guarded on
  // `hydrated` so the real (not yet loaded) cart is never mistaken for "empty" and wipes a
  // previous session's mirrored cart the instant the page opens.
  // Not while the shop is offline: the server refuses it, and a customer there has no shop to mirror.
  const shopOpen = shopReadable(useShopState());
  useEffect(() => {
    if (!hydrated || !shopOpen || user?.role !== "customer") return;
    const t = window.setTimeout(() => {
      void shopApi.syncCart(lines).catch(() => {});
    }, 1200);
    return () => window.clearTimeout(t);
  }, [lines, hydrated, shopOpen, user?.id, user?.role]);

  const commit = useCallback((next: CartLineInput[]) => {
    setLines(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      /* storage blocked: the cart still works for this visit */
    }
  }, []);

  const key = JSON.stringify(lines.map((l) => [l.kind, l.id, l.qty]));
  const { data: quote, isFetching, isError, refetch } = useQuery({
    queryKey: ["shop-cart-quote", key],
    enabled: lines.length > 0,
    placeholderData: (prev) => prev,
    staleTime: 20_000,
    retry: false,
    queryFn: async () => {
      // A refused request (4xx) means something in the cart is gone; no answer at all (offline, server down) must never empty the cart.
      const gone = (e: unknown) => {
        const st = getErrorStatus(e);
        return st !== undefined && st >= 400 && st < 500 && st !== 408 && st !== 429;
      };
      try {
        return await shopApi.quote({ items: lines });
      } catch (err) {
        if (!gone(err)) throw err;
        // Something in the cart is gone (a hidden or deleted product). Keep what still exists.
        const keep: CartLineInput[] = [];
        for (const l of lines) {
          try {
            await shopApi.quote({ items: [l] });
            keep.push(l);
          } catch (e) {
            if (!gone(e)) throw e;
          }
        }
        if (keep.length !== lines.length) commit(keep);
        return keep.length ? shopApi.quote({ items: keep }) : null;
      }
    },
  });

  const value = useMemo<CartValue>(() => {
    const same = (l: CartLineInput, id: string, kind: string) => l.id === id && l.kind === kind;
    const clamp = (q: number) => Math.max(0, Math.min(MAX_QTY, Math.floor(q)));
    return {
      lines,
      count: lines.reduce((n, l) => n + l.qty, 0),
      quote: lines.length ? quote ?? undefined : undefined,
      quoting: isFetching,
      quoteFailed: isError && !quote,
      retryQuote: () => void refetch(),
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
  }, [lines, quote, isFetching, isError, refetch, open, commit]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useCart = () => useContext(Ctx);
