import type { ReactNode } from "react";
import { Building2 } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { featuresApi } from "../../api/features";
import { Spinner } from "../ui";

/** Wraps a society screen: shows it only while Society Features are on, otherwise a short "switched off" note. */
export function SocietyGate({ children }: { children: ReactNode }) {
  const { data, isLoading } = useQuery({ queryKey: ["features"], queryFn: featuresApi.get, staleTime: 5 * 60_000, retry: 1 });
  if (isLoading) return <Spinner />;
  if (data?.society_enabled === true) return <>{children}</>;
  return (
    <div className="mx-auto my-4 max-w-md rounded-2xl border border-[#E4E9F1] bg-white p-8 text-center" data-testid="society-off">
      <Building2 className="mx-auto h-8 w-8 text-gray-400" />
      <h1 className="mt-3 text-lg font-bold text-black">Society Features Are Off</h1>
      <p className="mt-1 text-sm text-gray-600">Society plans are not running right now. The admin can switch them on from Society Requests.</p>
      <button type="button" onClick={() => window.history.back()} className="mt-4 text-sm font-semibold text-[#0A66F0] hover:underline">
        Go Back
      </button>
    </div>
  );
}
