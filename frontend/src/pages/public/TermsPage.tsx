import { useEffect, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  Ban,
  Box,
  CalendarCheck,
  CalendarX,
  Camera,
  CircleSlash,
  CreditCard,
  Droplets,
  FlaskConical,
  Lock,
  PackageCheck,
  Repeat,
  ShieldCheck,
  Tag,
  UserCheck,
  Undo2,
  Wallet,
} from "lucide-react";
import { shopApi } from "../../api/shop";
import { bookingPolicyApi } from "../../api/catalog";
import { freeCancelText } from "../../lib/cancelCopy";
import { BUSINESS } from "../../seo/content";
import { PolicyCard, PolicyPage, Points } from "./PolicyKit";

const policyLink = (to: string, label: string) => (
  <Link to={to} className="font-semibold text-[#0A66F0] underline underline-offset-2">
    {label}
  </Link>
);

const SECTIONS = [
  { id: "washing-services", label: "Washing Services" },
  { id: "shop-products", label: "Shop Products" },
  { id: "general", label: "General" },
  { id: "contact", label: "Contact" },
];

function Section({ id, title, intro, children }: { id: string; title: string; intro?: string; children: ReactNode }) {
  return (
    <section id={id} className="scroll-mt-28 space-y-4 pt-4">
      <div>
        <h2 className="font-display text-[24px] font-extrabold md:text-[28px]">{title}</h2>
        {intro && <p className="mt-1 text-[15px] text-[#5F6878]">{intro}</p>}
      </div>
      {children}
    </section>
  );
}

export default function TermsPage() {
  const { hash } = useLocation();
  // Shop terms are linked from checkout as /terms#shop-products — the browser can't scroll to it until the page has rendered.
  useEffect(() => {
    if (!hash) return;
    const t = window.setTimeout(() => document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView({ block: "start" }), 80);
    return () => window.clearTimeout(t);
  }, [hash]);
  const { data: shop } = useQuery({ queryKey: ["shop-settings"], queryFn: shopApi.settings, staleTime: 5 * 60_000 });
  const { data: bookingPolicy } = useQuery({ queryKey: ["booking-policy"], queryFn: bookingPolicyApi.get, staleTime: 5 * 60_000 });
  const fee = typeof shop?.cancel_fee === "number" && shop.cancel_fee >= 0 ? Math.round(shop.cancel_fee) : 100;

  return (
    <PolicyPage
      path="/terms"
      title="Terms And Conditions"
      intro="The simple rules for Blussit washes and Blussit shop products. By booking or ordering, you agree to them."
      updated="18 December 2026"
    >
      <nav aria-label="Terms sections" className="flex flex-wrap gap-2">
        {SECTIONS.map((s) => (
          <a key={s.id} href={`#${s.id}`} className="inline-flex h-10 items-center rounded-full border border-[#D6DEEA] bg-white px-4 text-[14px] font-semibold hover:border-[#0E1A33]">
            {s.label}
          </a>
        ))}
      </nav>

      <Section id="washing-services" title="Washing Services" intro="For doorstep car and bike washes, add-ons and wash plans.">
        <PolicyCard as="h3" icon={CalendarCheck} title="Booking">
          <Points
            items={[
              `We work ${BUSINESS.hours.replace(", All 7 Days", ", all 7 days")}.`,
              "You choose the service, the address and a time slot. The captain arrives within that slot.",
              "The price shown before you confirm is the price you pay. Any distance charge or add-on is shown before you confirm.",
              "Prices and services can differ by city and service center. You always see the ones for your address.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={CreditCard} title="Payment">
          <Points
            items={[
              "Pay online while booking, or pay the captain after the wash where the booking page allows it.",
              "Some offer prices, and wash plans bought on the website, are paid online.",
              "Online payments are handled by Razorpay. We never see or store your card, UPI or bank details.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={UserCheck} title="What We Need From You">
          <Points
            items={[
              "The right address and phone number.",
              "Your vehicle parked where it can be washed, with water and power nearby for water-based washes.",
              "Valuables removed from the vehicle before the wash.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={Droplets} title="Waterless Wash And Mud">
          <p>
            A Waterless Wash does not remove mud — mud can't be removed without water. If you ask for it, our captain uses up to 10 litres of water to
            clean the mud. Only on request.
          </p>
        </PolicyCard>

        <PolicyCard as="h3" icon={CalendarX} title="Cancellation">
          <p>Free up to {freeCancelText(bookingPolicy)} before your slot. Later than that, a small amount is deducted — see our {policyLink("/cancellation-policy", "Cancellation Policy")}.</p>
        </PolicyCard>

        <PolicyCard as="h3" icon={Repeat} title="Wash Plans">
          <Points
            items={[
              "A plan covers one vehicle. Its price is fixed when you buy it.",
              "A plan can be used only in the city it was bought for.",
              "Unused washes don't carry over to the next month.",
              "Add-ons are paid separately.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={Camera} title="If Something Is Wrong">
          <p>
            Our captain takes before and after photos of every wash. Raise a concern from your booking or on WhatsApp and our team will check it with
            you. Scratches or damage that were already on the vehicle aren't covered — see our {policyLink("/service-policy", "Service Policy")}.
          </p>
        </PolicyCard>
      </Section>

      <Section id="shop-products" title="Shop Products" intro="For car care products ordered from the Blussit shop and delivered to you.">
        <PolicyCard as="h3" icon={PackageCheck} title="Orders And Delivery">
          <Points
            items={[
              "Give a correct address and a phone number we can reach. A wrong address or an unreachable phone can delay or stop delivery.",
              "Delivery times are estimates. Our courier partner (Delhivery) delivers the order, and delays can happen.",
              "Check the parcel when it arrives. If it looks opened or damaged, tell us straight away from your order or on WhatsApp.",
              "Cash on delivery is not available for every product or pincode. You'll see what's available at checkout.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={Ban} title="Cancelling An Order">
          <Points
            items={[
              "You can cancel an order before it is packed, from My Orders.",
              `If you had already paid online, ₹${fee} is deducted as a cancellation fee and the rest is refunded. If the order is ₹${fee} or less, nothing is refunded.`,
              "Cash on delivery orders and orders you haven't paid for can be cancelled free before they are packed.",
              "Once an order is packed or shipped, you can't cancel it yourself — contact us and our team will handle it.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={Undo2} title="Returns And Replacements">
          <Points
            items={[
              "No returns and no replacements once you have received your order. We don't allow them.",
              "The only exception is a product whose page clearly says it can be returned or replaced. For those products, the return policy on that page applies.",
              "Defective products and empty bottles are not accepted for return.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={FlaskConical} title="Product Quality">
          <p>
            Our products are well maintained, quality-checked and tested before they are dispatched. Once you have received your order, Blussit has no
            further obligation about the quality of the product.
          </p>
        </PolicyCard>

        <PolicyCard as="h3" icon={ShieldCheck} title="Using Products Safely">
          <Points
            items={[
              "Use each product as directed on its label. Test on a small, hidden area first.",
              "Keep products away from children and pets.",
              "We aren't responsible for harm or damage from using a product in a way the label doesn't describe.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={Tag} title="Prices, Offers And Mistakes">
          <Points
            items={[
              "Prices include the taxes that apply, and delivery charges are shown before you pay.",
              "Coupons and offers have their own conditions, shown with the offer. They can end or change at any time.",
              "Product photos and colours can look a little different from the real product.",
              "If a price or stock level is shown wrongly, we may correct it. If we can't supply your order at the right price, we cancel it and refund you in full.",
              "We may refuse or cancel orders that look like fraud or abuse.",
            ]}
          />
        </PolicyCard>

        <PolicyCard as="h3" icon={Wallet} title="Refunds">
          <p>Refunds go back to the original payment method. Banks usually take a few working days to show them.</p>
        </PolicyCard>
      </Section>

      <Section id="general" title="General">
        <PolicyCard as="h3" icon={Lock} title="Your Data">
          <p>
            We collect and use your details only as described in our {policyLink("/privacy-policy", "Privacy Policy")}. We never sell them.
          </p>
        </PolicyCard>
        <PolicyCard as="h3" icon={CircleSlash} title="Changes And Law">
          <Points
            items={[
              "We may update these terms. The version on this page is always the current one.",
              "These terms follow Indian law. Nothing here takes away a right you have under the law.",
            ]}
          />
        </PolicyCard>
      </Section>

      <Section id="contact" title="Contact">
        <PolicyCard as="h3" icon={Box} title="Reach Us">
          <Points
            items={[
              <>Phone: <a href={BUSINESS.phoneHref} className="font-semibold text-[#0A66F0]">{BUSINESS.phoneDisplay}</a></>,
              <>Email: <a href={`mailto:${BUSINESS.email}`} className="font-semibold text-[#0A66F0]">{BUSINESS.email}</a></>,
              `Address: ${BUSINESS.address}`,
            ]}
          />
        </PolicyCard>
      </Section>
    </PolicyPage>
  );
}
