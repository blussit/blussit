import { Link } from "react-router-dom";

/**
 * The short, plain explanation under the booking flow on /book. It is real page content for everyone — the
 * same text is pre-rendered into the page's HTML at build time (src/prerender/entry.tsx), so a crawler that
 * doesn't run JavaScript reads exactly what a visitor can scroll to.
 */
export function BookIntro() {
  return (
    <section aria-labelledby="book-intro-title" className="mx-auto w-full max-w-[1200px] px-4 pb-12 pt-8 sm:px-6">
      <h2 id="book-intro-title" className="text-[15px] font-bold text-[#0E1A33]">
        How Booking A Doorstep Wash Works
      </h2>
      <p className="mt-1.5 max-w-3xl text-[13px] leading-relaxed text-[#5F6878]">
        Book a car or bike wash at your doorstep in Indore in about two minutes. Choose your vehicle type and a wash — Jet Wash, Star Wash,
        waterless wash, deep cleaning or bike wash — then pick a date and a time slot between 7:00 AM and 7:00 PM, any day of the week. A
        verified Blussit captain comes to your home, office or society parking and washes the vehicle right where it is parked, so you never
        drive anywhere or wait in a queue. Book as a guest with your name and mobile number, confirmed by a one-time code, or log in to use
        your saved addresses and plans. Pay online, or in cash after the wash where it is allowed. Cancelling is free up to 4 hours before
        your slot.
      </p>
      <p className="mt-2 text-[13px] text-[#5F6878]">
        Washing every week?{" "}
        <Link to="/plans/monthly" className="font-semibold text-[#0A66F0] underline-offset-2 hover:underline">
          Build a monthly car wash plan
        </Link>{" "}
        or read the{" "}
        <Link to="/cancellation-policy" className="font-semibold text-[#0A66F0] underline-offset-2 hover:underline">
          cancellation policy
        </Link>
        .
      </p>
    </section>
  );
}
