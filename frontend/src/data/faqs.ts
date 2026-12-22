/**
 * Landing page FAQ. Edit the text here — it ships with the website, so a
 * change goes live on the next deploy (no database step). Keep answers short,
 * plain and true to how bookings, plans and payments actually work.
 */
import { cancelAnswer } from "../lib/cancelCopy";

export interface Faq {
  id: string;
  question: string;
  answer: string;
}

/** The one cancellation sentence, worded like /cancellation-policy. The numbers come from the live booking policy
 *  (lib/cancelCopy.ts); the launch rule (free up to 4 hours, then ₹50–100) shows only until the policy has loaded. */
export const CANCEL_ANSWER = cancelAnswer();

/** FAQs edited in the admin (or seeded long ago) can carry an older cancellation rule; the policy page is the
 *  source of truth, so any cancellation question always shows the policy's wording — in the visible answer
 *  and in the FAQPage JSON-LD, which read the same list. Pass the live policy so the numbers are today's. */
export function withPolicyAnswers<T extends { question: string; answer: string }>(faqs: T[], policy?: Parameters<typeof cancelAnswer>[0]): T[] {
  const answer = cancelAnswer(policy);
  return faqs.map((f) => (/cancel/i.test(f.question) ? { ...f, answer } : f));
}

export const FAQS: Faq[] = [
  {
    id: "what-is-blussit",
    question: "What Is Blussit?",
    answer:
      "Blussit is a doorstep car and bike wash service in Indore and Delhi NCR. A trained, ID-verified captain comes to your home, office or society parking with everything needed and washes your vehicle where it is parked. Book online or on WhatsApp.",
  },
  {
    id: "how-it-works",
    question: "How Does Blussit Work?",
    answer:
      "Book online or on WhatsApp in about a minute: choose your car type and wash, then pick a date and time. A trained Blussit captain comes to your home, office or society parking and washes the car right where it is parked. You don't drive anywhere or wait in a queue.",
  },
  {
    id: "areas",
    question: "Which Areas Do You Serve?",
    answer:
      "Indore, Delhi, Noida, Greater Noida, Gurugram, Ghaziabad and Faridabad. Choose your city and drop a pin while booking, and a captain comes to that spot. If a distance charge applies to your address, you see it before you confirm.",
  },
  {
    id: "keep-ready",
    question: "What Do I Need To Keep Ready?",
    answer:
      "Park the car where it can be washed safely. For Jet Wash, Foam Wash, Star Wash, Deep Cleaning and Bike Wash, please keep water and electricity available. A Waterless Wash needs no water connection — just a shaded or covered spot.",
  },
  {
    id: "payment",
    question: "How Do I Pay?",
    answer:
      "Pay in cash to the captain after the wash, or online by UPI, card or net banking. A few offer prices must be paid online when you book — the booking page tells you when. Monthly plans are paid online.",
  },
  {
    id: "cancel",
    question: "Can I Cancel Or Change My Booking?",
    answer: CANCEL_ANSWER,
  },
  {
    id: "monthly-pass",
    question: "How Does A Monthly Plan Work?",
    answer:
      "You build it: pick your car type, the washes you want and how many of each. Prices follow the service prices in your area, and the more washes you add, the bigger your discount. Book each wash from your account whenever it suits you. Extras like polish are paid separately, and unused washes don't carry over to the next month.",
  },
  {
    id: "society",
    question: "Do You Have Plans For Housing Societies?",
    answer:
      "Yes. With a Society Plan, a dedicated captain washes members' cars every morning, and each car also gets premium washes every month. Tap \"Request For Your Society\" in the plans section, share your society details, and our team will call you.",
  },
  {
    id: "safety",
    question: "Is My Car Safe With Your Captains?",
    answer:
      "Every captain is ID-verified by our team before their first job. The captain takes photos before and after every wash, and these are saved on your booking. If anything isn't right, raise a request from your booking and our team will check it with those photos.",
  },
  {
    id: "custom",
    question: "I Have Many Cars Or A Fleet. Can You Help?",
    answer:
      "Yes. Build a plan with as many washes as you need, one car at a time. For a housing society, request a Society Plan and we'll call you back with a price that fits.",
  },
];
