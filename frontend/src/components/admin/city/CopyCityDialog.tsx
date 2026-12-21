/**
 * Give a city its own copy of another city's (or the primary) services and prices. An occasional job — done once
 * for a new service center — so it sits behind "More" and in that moment, never on the page itself.
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { cityAdminApi } from "../../../api/catalog";
import { useToast } from "../../../context/ToastContext";
import { getErrorMessage } from "../../../lib/api-client";
import { toTitle } from "../../../lib/titleCase";
import { Button, Modal, Select } from "../../ui";
import { cityKey } from "./cityPrices";

export function CopyCityDialog({ city, cities, intro, onClose }: { city: string; cities: string[]; intro?: string; onClose: () => void }) {
  const queryClient = useQueryClient();
  const { push } = useToast();
  const [source, setSource] = useState("");
  // Price lists no center files under any more (a renamed or removed city) can be adopted too.
  const unused = useQuery({ queryKey: ["unused-city-lists"], queryFn: () => cityAdminApi.unusedLists(), staleTime: 60_000, retry: false }).data ?? [];
  const target = toTitle(city);
  const from = source ? toTitle(source) : "Primary";
  const copy = useMutation({
    mutationFn: () => cityAdminApi.copy(city, source),
    onSuccess: (r) => {
      for (const key of ["admin-services", "admin-combos", "public-services", "unused-city-lists"]) void queryClient.invalidateQueries({ queryKey: [key] });
      push({ tone: "success", title: `Copied From ${from}`, message: r.changed ? `${r.changed} item${r.changed === 1 ? "" : "s"} set for ${target}.` : "Nothing was different." });
      onClose();
    },
  });

  return (
    <Modal open onClose={onClose} title={`Copy Services To ${target}`}>
      <div className="space-y-4">
        {intro && <p className="text-sm">{intro}</p>}
        <Select label="Copy Services From" value={source} onChange={(e) => setSource(e.target.value)}>
          <option value="">Primary</option>
          {cities.filter((c) => cityKey(c) !== cityKey(city)).map((c) => (
            <option key={c} value={c}>{toTitle(c)}</option>
          ))}
          {unused.filter((u) => u.services > 0 && cityKey(u.city) !== cityKey(city)).map((u) => (
            <option key={`unused-${u.key}`} value={u.city}>
              Unused List: {toTitle(u.city)} ({u.services} {u.services === 1 ? "Service" : "Services"})
            </option>
          ))}
        </Select>
        <p className="text-sm text-[var(--color-text-secondary)]">
          {target} gets its own copy of what {from} sells: prices for every car type and cash on service. Anything already set for {target} is replaced (the old prices are kept in a backup); services added only for {target} stay. Later changes to {from} won't change {target}.
        </p>
        {copy.isError && <p className="text-sm text-[var(--color-error)]">{getErrorMessage(copy.error)}</p>}
        <Button className="w-full" isLoading={copy.isPending} onClick={() => copy.mutate()}>
          Copy To {target}
        </Button>
      </div>
    </Modal>
  );
}
