import { shopApi, type Checkout, type CustomerOrder } from "../api/shop";

declare global {
  interface Window {
    Razorpay?: new (options: Record<string, unknown>) => { open: () => void; on: (event: string, cb: (resp: unknown) => void) => void };
  }
}

export class ShopPaymentCancelled extends Error {
  constructor() {
    super("Payment cancelled. Your items are held for a few minutes - you can pay again from My Orders.");
    this.name = "ShopPaymentCancelled";
  }
}

let script: Promise<void> | null = null;
function load(): Promise<void> {
  if (window.Razorpay) return Promise.resolve();
  script ??= new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "https://checkout.razorpay.com/v1/checkout.js";
    s.async = true;
    s.onload = () => resolve();
    s.onerror = () => {
      script = null;
      reject(new Error("Couldn't load the payment window - check your connection and try again."));
    };
    document.body.appendChild(s);
  });
  return script;
}

/** Opens Razorpay for a Shop order and confirms the payment on our server. Resolves with the confirmed order;
 *  rejects with ShopPaymentCancelled when the window is closed without paying. */
export async function payForShopOrder(orderId: string, checkout: Checkout, prefill?: { name?: string; contact?: string }): Promise<CustomerOrder> {
  await load();
  return new Promise<CustomerOrder>((resolve, reject) => {
    let paid = false;
    const rzp = new window.Razorpay!({
      key: checkout.key_id,
      order_id: checkout.order_id,
      amount: checkout.amount,
      currency: checkout.currency,
      name: "Blussit",
      description: checkout.description,
      prefill,
      theme: { color: "#0E1A33" },
      handler: async (resp: { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }) => {
        paid = true;
        try {
          resolve(await shopApi.verifyPayment(orderId, resp));
        } catch (err) {
          reject(err);
        }
      },
      modal: { ondismiss: () => !paid && reject(new ShopPaymentCancelled()) },
    });
    rzp.open();
  });
}
