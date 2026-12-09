import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { getProduct, type Product } from "../data/products";

const KEY = "blussit:cart";
const MAX_QTY = 10;

export interface CartLine {
  product: Product;
  qty: number;
}

interface CartValue {
  lines: CartLine[];
  count: number;
  subtotal: number;
  qtyOf: (id: string) => number;
  add: (id: string, qty?: number) => void;
  setQty: (id: string, qty: number) => void;
  remove: (id: string) => void;
  clear: () => void;
  open: boolean;
  setOpen: (v: boolean) => void;
}

const noop = () => {};
// Without a provider (the build-time prerender) the cart is simply empty.
const EMPTY: CartValue = { lines: [], count: 0, subtotal: 0, qtyOf: () => 0, add: noop, setQty: noop, remove: noop, clear: noop, open: false, setOpen: noop };
const Ctx = createContext<CartValue>(EMPTY);

type Stored = Record<string, number>;

function read(): Stored {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "{}");
    return raw && typeof raw === "object" ? raw : {};
  } catch {
    return {};
  }
}

/** The shop cart: product ids and quantities in localStorage, priced from the catalogue on every render. */
export function CartProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Stored>({});
  const [open, setOpen] = useState(false);

  useEffect(() => setItems(read()), []);
  useEffect(() => {
    const onStorage = (e: StorageEvent) => e.key === KEY && setItems(read()); // another tab changed the cart
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const commit = useCallback((next: Stored) => {
    setItems(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      /* storage blocked: the cart still works for this visit */
    }
  }, []);

  const value = useMemo<CartValue>(() => {
    const lines = Object.entries(items).flatMap(([id, qty]) => {
      const product = getProduct(id);
      return product && qty > 0 ? [{ product, qty: Math.min(qty, MAX_QTY) }] : [];
    });
    const clampQty = (q: number) => Math.max(0, Math.min(MAX_QTY, Math.floor(q)));
    return {
      lines,
      count: lines.reduce((n, l) => n + l.qty, 0),
      subtotal: lines.reduce((n, l) => n + l.qty * l.product.price, 0),
      qtyOf: (id) => items[id] ?? 0,
      add: (id, qty = 1) => commit({ ...items, [id]: clampQty((items[id] ?? 0) + qty) }),
      setQty: (id, qty) => {
        const next = { ...items };
        if (clampQty(qty) === 0) delete next[id];
        else next[id] = clampQty(qty);
        commit(next);
      },
      remove: (id) => {
        const next = { ...items };
        delete next[id];
        commit(next);
      },
      clear: () => commit({}),
      open,
      setOpen,
    };
  }, [items, open, commit]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useCart = () => useContext(Ctx);
export { MAX_QTY };
