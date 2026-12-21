import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { bookingPolicyApi } from "../../api/catalog";
import { freeCancelText } from "../../lib/cancelCopy";

const STEPS: { title: string; text: string }[] = [
  { title: "Choose", text: "Pick your vehicle type and a wash — Jet Wash, Star Wash, waterless wash, deep cleaning or bike wash." },
  { title: "Pick A Slot", text: "Choose a date and a time slot between 7:00 AM and 7:00 PM, any day of the week." },
  { title: "We Come To You", text: "A verified Blussit captain comes to your home, office or society parking and washes the vehicle right where it is parked — no driving, no queue." },
  { title: "Pay", text: "Pay online, or in cash after the wash where it is allowed." },
];

/**
 * The short, plain explanation under the booking flow on /book, folded into one dropdown so the booking form stays
 * the focus. It is a native <details>: the full text is in the page's HTML (and in the build-time pre-render,
 * src/prerender/entry.tsx), so a crawler reads exactly what a visitor can open — nothing is hidden or different.
 */
export function BookIntro() {
  const { data: policy } = useQuery({ queryKey: ["booking-policy"], queryFn: bookingPolicyApi.get, staleTime: 5 * 60 * 1000 });
  return (
    <section aria-labelledby="book-intro-title" className="mx-auto w-full max-w-[1200px] px-4 pb-12 pt-6 sm:px-6">
      <details className="group max-w-3xl rounded-[14px] border border-[#E4E9F1] bg-white">
        <summary className="flex min-h-[48px] cursor-pointer list-none items-center justify-between gap-3 px-4 py-3 [&::-webkit-details-marker]:hidden">
          <h2 id="book-intro-title" className="text-[14px] font-bold text-[#0E1A33]">
            How Booking A Doorstep Wash Works
          </h2>
          <span aria-hidden="true" className="text-[#5F6878] transition-transform duration-200 group-open:rotate-180">
            <svg width="16" height="16" viewBox="0 0 16 16" fill="none"><path d="M3 6l5 5 5-5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          </span>
        </summary>
        <div className="border-t border-[#EEF1F6] px-4 pb-4 pt-3">
          <p className="text-[13px] leading-relaxed text-[#3D4658]">
            Book a car or bike wash at your doorstep in Indore in about two minutes. Book as a guest with your name and mobile number,
            confirmed by a one-time code, or log in to use your saved addresses and plans.
          </p>
          <ol className="mt-3 space-y-2.5">
            {STEPS.map((step, i) => (
              <li key={step.title} className="flex gap-3">
                <span aria-hidden="true" className="mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-[#F3E5B5] text-[11px] font-bold text-[#0E1A33]">{i + 1}</span>
                <p className="text-[13px] leading-relaxed text-[#3D4658]">
                  <span className="font-semibold text-[#0E1A33]">{step.title}.</span> {step.text}
                </p>
              </li>
            ))}
          </ol>
          <p className="mt-3 rounded-[10px] bg-[#FAFBFD] px-3 py-2 text-[13px] text-[#3D4658]">
            <span className="font-semibold text-[#0E1A33]">Free Cancellation.</span> Cancelling is free up to {freeCancelText(policy)} before your slot.
          </p>
          <p className="mt-3 text-[13px] text-[#3D4658]">
            Washing every week?{" "}
            <Link to="/plans/monthly" className="font-semibold text-[#0E1A33] underline underline-offset-2">
              Build a monthly car wash plan
            </Link>{" "}
            or read the{" "}
            <Link to="/cancellation-policy" className="font-semibold text-[#0E1A33] underline underline-offset-2">
              cancellation policy
            </Link>
            .
          </p>
        </div>
      </details>
    </section>
  );
}
