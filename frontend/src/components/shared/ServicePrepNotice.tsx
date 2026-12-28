import type { Service } from "../../types";
import { needsWaterPower } from "../../lib/waterNotice";

/**
 * The one thing the customer must actually DO before the captain arrives —
 * a captain who turns up to no water or no power is a wasted trip for both sides.
 *
 * A warning, not a footnote: amber tint + border (never a solid fill), the water and electricity emoji so it reads at
 * a glance, a heading and ONE line. Parking, shade for a waterless wash and what a wash covers live on
 * /service-policy ("Read More"). A waterless-only visit needs neither, so it says nothing.
 */
export function WaterPowerNotice({ className = "", compact = false }: { className?: string; compact?: boolean }) {
  // The confirmation / pay screens: one quiet line, nothing highlighted — the full notice stays where it is read first.
  if (compact) {
    return (
      <p role="note" className={`whitespace-nowrap text-xs text-gray-500 ${className}`}>
        <span aria-hidden="true">💧⚡</span> Keep water and power ready.{" "}
        <a href="/service-policy" target="_blank" rel="noreferrer" className="font-medium text-gray-700 underline underline-offset-2">
          Read More
        </a>
      </p>
    );
  }
  return (
    <div role="note" className={`flex items-start gap-3 rounded-[14px] border border-[#F2C879] bg-[#FFF8E8] p-3.5 ${className}`}>
      <span aria-hidden="true" className="text-[22px] leading-none">⚠️</span>
      <div className="min-w-0 text-[13px] leading-relaxed text-[#5A4A1F]">
        <p className="text-[14px] font-bold text-[#7A4B00]">
          Water <span aria-hidden="true">💧</span> And Electricity <span aria-hidden="true">⚡</span> Needed At Your Location
        </p>
        <p className="mt-0.5">
          Please keep a tap and a power socket within reach of the vehicle.{" "}
          <a href="/service-policy" target="_blank" rel="noreferrer" className="font-semibold text-[#7A4B00] underline underline-offset-2">
            Read More
          </a>
        </p>
      </div>
    </div>
  );
}

export function ServicePrepNotice({ services, className = "" }: { services: Service[]; className?: string }) {
  if (services.length === 0 || !needsWaterPower(services)) return null;
  return <WaterPowerNotice className={className} />;
}
