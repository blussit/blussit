import type { DeliveryAddress, SavedAddress } from "../api/shop";

export const BLANK_ADDRESS: DeliveryAddress = { name: "", phone: "", alt_phone: "", line1: "", line2: "", landmark: "", city: "", state: "Madhya Pradesh", pincode: "", address_type: "home" };

export const isPincode = (pin: string) => /^[1-9]\d{5}$/.test(pin);
const isMobile = (phone: string) => /^[6-9]\d{9}$/.test(phone);

/** The same rules the server applies, said in the customer's words. */
export function addressErrors(f: DeliveryAddress): Partial<Record<keyof DeliveryAddress, string>> {
  const errors: Partial<Record<keyof DeliveryAddress, string>> = {
    pincode: isPincode(f.pincode) ? undefined : "Enter a 6-digit pincode",
    city: f.city.trim().length < 2 ? "Enter your city" : undefined,
    line1: f.line1.trim() ? undefined : "Enter your house or flat number",
    line2: f.line2.trim().length < 3 ? "Enter your road, area or colony" : undefined,
    name: f.name.trim().length < 2 ? "Enter the receiver's full name" : undefined,
    phone: isMobile(f.phone) ? undefined : "Enter a valid 10-digit mobile number",
    alt_phone: f.alt_phone && !isMobile(f.alt_phone) ? "Enter a valid 10-digit number, or leave it empty" : undefined,
  };
  // The courier's label prints English letters only.
  for (const k of ["name", "line1", "line2", "landmark", "city"] as const) if (/[^\u0000-\u024F\u2018\u2019\u201C\u201D\u2013\u2014\u2026]/.test(f[k])) errors[k] = "Please type in English letters";
  return Object.fromEntries(Object.entries(errors).filter(([, v]) => v));
}

/** Only the address fields, trimmed (drops id and default flags from a saved one). */
export function addressFields(a: DeliveryAddress | SavedAddress): DeliveryAddress {
  return {
    name: a.name.trim(), phone: a.phone, alt_phone: a.alt_phone, line1: a.line1.trim(), line2: a.line2.trim(),
    landmark: a.landmark.trim(), city: a.city.trim(), state: a.state, pincode: a.pincode, address_type: a.address_type,
  };
}

/** "12, Palasia Main Road, Near the mall" (older orders have no second line). */
export const streetLine = (a: { line1: string; line2?: string; landmark?: string }) => [a.line1, a.line2, a.landmark].filter(Boolean).join(", ");
