import { useCallback, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useShopAddresses } from "../address/useShopAddresses";
import { addressErrors, addressFields, BLANK_ADDRESS } from "../../../lib/shopAddress";
import { shopApi, type DeliveryAddress, type SavedAddress } from "../../../api/shop";
import type { User } from "../../../types";

const store = (key: string, value: string | null) => {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch { /* storage blocked: the choice lasts for this visit */ }
};

/** Which address this order goes to. The choice and a half-typed new address are remembered, so leaving checkout to
 *  add a product and coming back changes nothing. */
export function useDeliveryAddress(user: User | null | undefined) {
  const userId = user?.role === "customer" ? user.id : undefined;
  const book = useShopAddresses(userId);
  const key = userId ? `blussit:shop-addr:${userId}` : "";
  const [form, setForm] = useState<DeliveryAddress>(BLANK_ADDRESS);
  const [editing, setEditing] = useState<{ id: string | null } | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [makeDefault, setMakeDefault] = useState(false);
  const [picked, setPicked] = useState("");
  const [tried, setTried] = useState(false);

  // With nothing saved yet the form opens by itself, filled from the last order or the account.
  const empty = book.fetched && !book.error && book.list.length === 0;
  const formOpen = !!userId && (!!editing || empty);
  const selected = book.list.find((a) => a.id === picked) ?? book.list.find((a) => a.is_default) ?? book.list[0];
  const { data: last } = useQuery({ queryKey: ["shop-last-address", userId ?? ""], queryFn: shopApi.lastAddress, enabled: !!userId && empty });
  const mine = useCallback(() => ({ name: user?.full_name ?? "", phone: (user?.phone ?? "").replace(/\D/g, "").slice(-10) }), [user]);
  useEffect(() => {
    if (!empty) return;
    setForm((cur) => (cur.line1 || cur.pincode ? cur : { ...BLANK_ADDRESS, ...mine(), ...(last ?? {}) }));
  }, [empty, last, mine]);

  useEffect(() => {
    if (!key) return;
    try {
      setPicked(localStorage.getItem(`${key}:picked`) ?? "");
      const draft = JSON.parse(localStorage.getItem(key) || "null");
      if (draft && typeof draft.line2 === "string") {
        setForm({ ...BLANK_ADDRESS, ...draft });
        setEditing({ id: null });
      }
    } catch { /* no draft */ }
  }, [key]);
  useEffect(() => {
    if (key && formOpen && !editing?.id && (form.line1 || form.pincode)) store(key, JSON.stringify(form));
  }, [key, formOpen, editing, form]);

  const pick = (id: string) => {
    setPicked(id);
    setExpanded(false);
    if (key) store(`${key}:picked`, id);
  };
  const openForm = (a: SavedAddress | null) => {
    setForm(a ? addressFields(a) : { ...BLANK_ADDRESS, ...mine() });
    setMakeDefault(a?.is_default ?? false);
    setTried(false);
    setEditing({ id: a?.id ?? null });
  };
  const closeForm = () => {
    setEditing(null);
    setTried(false);
    if (key) store(key, null);
  };
  /** Saves what is typed and delivers there. False when something still needs fixing. */
  const save = async (): Promise<boolean> => {
    setTried(true);
    if (Object.keys(addressErrors(form)).length) {
      window.setTimeout(() => {
        const bad = document.querySelector<HTMLElement>('[aria-invalid="true"]');
        bad?.focus({ preventScroll: true });
        bad?.scrollIntoView({ block: "center", behavior: "smooth" });
      }, 0);
      return false;
    }
    try {
      const saved = await book.save.mutateAsync({ id: editing?.id ?? null, body: { ...addressFields(form), is_default: makeDefault || empty } });
      pick(saved.id);
    } catch {
      return false; // the hook has already said why
    }
    closeForm();
    return true;
  };
  const forget = () => {
    if (key) [key, `${key}:picked`].forEach((k) => store(k, null));
  };

  return {
    book, form, setForm, editing, empty, formOpen, selected, expanded, setExpanded, tried, makeDefault, setMakeDefault, pick, openForm, closeForm, save, forget,
    /** The address the total and the delivery check are for. */
    active: (formOpen ? form : selected) as DeliveryAddress | undefined,
  };
}

export type DeliveryChoice = ReturnType<typeof useDeliveryAddress>;
