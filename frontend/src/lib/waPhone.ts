/**
 * A WhatsApp number as people read it. Indian numbers are stored as 10 bare
 * digits; an overseas customer's number arrives with its own country code
 * (e.g. Nepal 977 98129 45305), so blindly prefixing "+91" showed it as a
 * broken Indian number.
 */
export function waPhoneLabel(phone?: string | null): string {
  const digits = (phone || "").replace(/\D/g, "");
  if (!digits) return "";
  let local = digits;
  if (local.length === 12 && local.startsWith("91")) local = local.slice(2);
  if (local.length === 10) return `+91 ${local.slice(0, 5)} ${local.slice(5)}`;
  return `+${digits}`;
}
