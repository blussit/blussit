import { BarChart3, Baby, Clock, Database, FileEdit, Lock, Mail, MapPin, Share2, Target, UserCog } from "lucide-react";
import { BUSINESS } from "../../seo/content";
import { PolicyCard, PolicyPage, Points } from "./PolicyKit";

/**
 * The published privacy policy — also a hard requirement for taking the
 * Meta WhatsApp app live. Plain and honest: it must match what the product
 * actually collects and who it actually shares it with. Written to the
 * Digital Personal Data Protection Act, 2023.
 */
export default function PrivacyPolicyPage() {
  return (
    <PolicyPage
      path="/privacy-policy"
      title="Privacy Policy"
      intro="We use your details only to run your washes and orders, keep you updated and support you. We never sell your personal data."
      updated="18 December 2026"
    >
      <PolicyCard icon={Database} title="What We Collect">
        <Points
          items={[
            "Your name, phone number and email.",
            "Your addresses and map locations, and your vehicles and vehicle numbers.",
            "Your bookings, shop orders, plans, reviews, support requests and payment status (paid, refunded).",
            "Your WhatsApp conversations with Blussit.",
            "Before and after photos of your vehicle, taken by our captain.",
            "Basic device and usage details when you use our website and app.",
            "Payment details are handled by Razorpay. We never see or store your card, UPI or bank details.",
          ]}
        />
      </PolicyCard>

      <PolicyCard icon={Target} title="Why We Use It">
        <Points
          items={[
            "To deliver your wash or your shop order, and send the captain or courier to the right place.",
            "To take payments, issue refunds and keep our accounts.",
            "To send login codes (OTP), booking and order updates, and payment links on WhatsApp or SMS.",
            "To send reminders and offers you have agreed to. You can stop them any time.",
            "To keep our captains and your vehicle safe, and to sort out complaints.",
            "To improve our service.",
          ]}
        />
      </PolicyCard>

      <PolicyCard icon={Share2} title="Who We Share It With">
        <p className="mb-2">Only people and services we need to run Blussit:</p>
        <Points
          items={[
            "The captain and service center doing your job — your name, phone, address, location and vehicle.",
            "Razorpay — to take online payments.",
            "Delhivery — to deliver shop orders (your name, phone and delivery address).",
            "WhatsApp (Meta) and our SMS and OTP provider — to deliver our messages.",
            "Google — for maps and address lookup, and for sign-in if you choose Sign In With Google.",
            "Our hosting and storage providers — to keep the app, data and photos running.",
            "Authorities, when the law requires it.",
          ]}
        />
        <p className="mt-2">We never sell your data.</p>
      </PolicyCard>

      <PolicyCard icon={MapPin} title="Location">
        <p>
          We use the address and map location you give us to send our captain to you. For captains, location is recorded only while a job is active
          and is deleted after 30 days.
        </p>
      </PolicyCard>

      <PolicyCard icon={BarChart3} title="Website Analytics And Cookies">
        <p>
          Our website uses Google Analytics and the Meta Pixel to count visits and see which ads bring customers. They use cookies; you can block or
          clear them in your browser settings.
        </p>
      </PolicyCard>

      <PolicyCard icon={Clock} title="How Long We Keep It">
        <p>
          We keep your details while your account is active. Booking, order and payment records are kept as long as needed for accounts, tax and
          legal reasons, and then deleted or made anonymous.
        </p>
      </PolicyCard>

      <PolicyCard icon={UserCog} title="Your Rights">
        <Points
          items={[
            "See the details we hold about you.",
            "Correct them — edit your profile, vehicles and addresses in your account any time.",
            "Ask us to delete your account and data.",
            "Withdraw your consent, and stop WhatsApp messages and offers.",
            `Email ${BUSINESS.email} or message us on WhatsApp and we'll act on it as soon as we can.`,
            "Some completed booking, order and payment records may be kept where the law requires it.",
          ]}
        />
      </PolicyCard>

      <PolicyCard icon={Lock} title="How We Keep It Safe">
        <Points
          items={[
            "Everything travels over a secure connection.",
            "Only our team members who need your details to help you can see them.",
            "Login is by one-time code, and online payments go through Razorpay.",
            "No system is perfectly safe, but we work to protect your data and fix problems fast.",
          ]}
        />
      </PolicyCard>

      <PolicyCard icon={Baby} title="Children">
        <p>Blussit is for adults. We don't knowingly collect details of children under 18.</p>
      </PolicyCard>

      <PolicyCard icon={FileEdit} title="Changes To This Policy">
        <p>If we change this policy, the new version appears on this page with a new date.</p>
      </PolicyCard>

      <PolicyCard icon={Mail} title="Questions Or Complaints">
        <Points
          items={[
            <>Email: <a href={`mailto:${BUSINESS.email}`} className="font-semibold text-[#0A66F0]">{BUSINESS.email}</a></>,
            <>Phone: <a href={BUSINESS.phoneHref} className="font-semibold text-[#0A66F0]">{BUSINESS.phoneDisplay}</a></>,
            `Address: ${BUSINESS.address}`,
          ]}
        />
      </PolicyCard>
    </PolicyPage>
  );
}
