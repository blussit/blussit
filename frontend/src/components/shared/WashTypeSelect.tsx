import { useQuery } from "@tanstack/react-query";
import { catalogApi } from "../../api/catalog";
import { Select } from "../ui";

/** "Wash Type" filter: the washes on sale (add-ons aren't a kind of wash). */
export function WashTypeSelect({ value, onChange }: { value: string; onChange: (serviceId: string) => void }) {
  const { data } = useQuery({ queryKey: ["queue-wash-types"], queryFn: () => catalogApi.services({ page: 1, page_size: 100, active_only: true }), staleTime: 5 * 60_000 });
  return (
    <Select label="Wash Type" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">All Wash Types</option>
      {(data?.data || [])
        .filter((s) => !s.is_addon)
        .map((s) => (
          <option key={s.id} value={s.id}>
            {s.name}
          </option>
        ))}
    </Select>
  );
}
