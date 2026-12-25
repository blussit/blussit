import { BadgeCheck, ShieldAlert, UserRound } from "lucide-react";

export const KYC_CHIP: Record<string, { label: string; cls: string }> = {
  pending: { label: "Not Verified", cls: "bg-gray-100 text-gray-600" },
  submitted: { label: "KYC To Review", cls: "bg-amber-100 text-amber-700" },
  verified: { label: "Verified", cls: "bg-green-100 text-green-700" },
  rejected: { label: "KYC Rejected", cls: "bg-red-100 text-red-700" },
};

export function KycChip({ status }: { status?: string | null }) {
  const chip = KYC_CHIP[status || "pending"] || KYC_CHIP.pending;
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold ${chip.cls}`}>
      {status === "verified" ? <BadgeCheck className="h-3 w-3" /> : <ShieldAlert className="h-3 w-3" />}
      {chip.label}
    </span>
  );
}

export function CaptainAvatar({ photoUrl, name, className = "h-11 w-11" }: { photoUrl?: string | null; name: string; className?: string }) {
  return photoUrl ? (
    <img src={photoUrl} alt={name} loading="lazy" decoding="async" className={`${className} shrink-0 rounded-full border border-gray-200 object-cover`} />
  ) : (
    <span className={`${className} flex shrink-0 items-center justify-center rounded-full bg-[var(--color-primary-light)] text-[var(--color-primary)]`}>
      <UserRound className="h-[45%] w-[45%]" />
    </span>
  );
}
