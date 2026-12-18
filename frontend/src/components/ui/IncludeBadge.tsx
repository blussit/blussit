import { Check, X } from "lucide-react";

/** Corner mark for a "what's included" tile: green tick = covered, red cross = not covered.
 *  Sits half over the tile's corner so the picture underneath stays fully visible. */
export function IncludeBadge({ included, className = "" }: { included: boolean; className?: string }) {
  return (
    <span
      role="img"
      aria-label={included ? "Included" : "Not included"}
      className={`absolute -right-1 -top-1 flex h-[19px] w-[19px] items-center justify-center rounded-full text-white ring-2 ring-white ${included ? "bg-[#16A34A]" : "bg-[#E5484D]"} ${className}`}
    >
      {included ? <Check className="h-3 w-3" strokeWidth={3.6} aria-hidden="true" /> : <X className="h-3 w-3" strokeWidth={3.6} aria-hidden="true" />}
    </span>
  );
}
