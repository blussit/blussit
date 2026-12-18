import { apiClient, type ApiPaginated, type ApiSuccess } from "../lib/api-client";

/** One picture or video on a product page, already in the order the admin chose. "youtube" urls are watch links. */
export interface MediaItem {
  type: "image" | "video" | "youtube";
  url: string;
}

/** The YouTube video id inside a watch link (or null). */
export const youtubeId = (url: string) => /[?&]v=([A-Za-z0-9_-]{11})/.exec(url)?.[1] ?? /youtu\.be\/([A-Za-z0-9_-]{11})/.exec(url)?.[1] ?? null;

/** Another pack size of the same product, shown as a choice on the product page. */
export interface ProductOption {
  id: string;
  slug: string;
  label: string;
  price: number;
  mrp: number | null;
  in_stock: boolean;
  current: boolean;
}

/** A product as customers see it (the server never sends stock counts, SKUs or tax data). */
export interface ShopProduct {
  id: string;
  name: string;
  slug: string;
  brand: string;
  size_label: string;
  short_description: string;
  description: string;
  highlights: string[];
  images: string[];
  media: MediaItem[];
  how_to_use: string;
  specs: { label: string; value: string }[];
  /** Only on the product page itself: the other pack sizes (empty when there is just one). */
  options?: ProductOption[];
  price: number;
  mrp: number | null;
  offer_price: number | null;
  offer_label: string | null;
  in_stock: boolean;
  low_stock: number | null;
  is_featured: boolean;
  /** Off for products the shop doesn't trust with cash on delivery yet; a mixed cart with one such item pays online only. */
  cod_allowed: boolean;
  tags: string[];
  category: { id: string; name: string; slug: string } | null;
  rating_avg: number;
  rating_count: number;
  related?: ShopProduct[];
  /** Product page only: what can be used on this product, and its return and replacement windows (null = not stated). */
  offers_here?: { kind: "offer" | "coupon"; code: string | null; title: string; text: string }[];
  return_days?: number | null;
  replace_days?: number | null;
}

/** What the customer pays per unit: the offer price when there is one. */
export const unitPrice = (p: Pick<ShopProduct, "price" | "offer_price">) => p.offer_price ?? p.price;

export interface ShopCategoryPublic {
  id: string;
  name: string;
  slug: string;
  image?: string | null;
}

export interface ShopCollectionPublic {
  id: string;
  title: string;
  slug: string;
  description: string;
  image?: string | null;
  products: ShopProduct[];
}

/** One slide of the shop's home-page banner carousel, as the storefront sees it: text and the
 *  button are already only present when the admin actually set them (category_slug is the
 *  button's destination; no category_slug means no button at all). */
export interface ShopHomeBannerPublic {
  id: string;
  image: string;
  heading: string;
  subheading: string;
  button_label: string;
  category_slug?: string | null;
  category_name?: string | null;
}

export interface ShopComboPublic {
  id: string;
  title: string;
  slug: string;
  description: string;
  image?: string | null;
  price: number;
  regular_total: number;
  savings: number;
  in_stock: boolean;
  items: { product_id: string; qty: number; name: string; size_label: string; image?: string | null; price: number }[];
}

export interface ShopPublicSettings {
  shipping_fee: number;
  free_shipping_above: number;
  cod_enabled: boolean;
  cod_fee: number;
  return_days?: number | null;
  replace_days?: number | null;
  returns_note: string;
  /** Whole rupees kept when a customer cancels a prepaid order. */
  cancel_fee?: number;
  delivery_states: string[];
}

export interface CartLineInput {
  kind: "product" | "combo";
  id: string;
  qty: number;
}

export interface QuoteLine {
  kind: "product" | "combo";
  id: string;
  name: string;
  size_label: string;
  image?: string | null;
  qty: number;
  unit_price: number;
  mrp: number | null;
  /** Set for products (a combo has no page of its own). */
  slug?: string;
  /** The original (struck-through) price of one unit. */
  list_price: number;
  line_total: number;
}

/** A public coupon seen against this cart: what it saves, or why it can't be used yet. */
export interface CartCoupon {
  code: string;
  title: string;
  rule_text: string;
  discount: number;
  reason: string | null;
  /** This customer has already used it. */
  used: boolean;
}

export interface Quote {
  lines: QuoteLine[];
  mrp_total: number;
  coupons: CartCoupon[];
  subtotal: number;
  discount: number;
  discount_label: string | null;
  shipping_fee: number;
  cod_fee: number;
  coupon: { code: string; title: string; discount: number } | null;
  coupon_discount: number;
  coupon_error: string | null;
  total: number;
  free_shipping_above: number;
  allowed_states: string[];
  delivery_error: string | null;
  cod_available: boolean;
  /** Why COD isn't on offer for this cart/address right now (null when it is, or when COD is off shop-wide). */
  cod_unavailable_reason: string | null;
  issues: { id: string; message: string }[];
  can_order: boolean;
}

/** A public coupon or automatic offer, with its rule in plain words. */
export interface PublicCoupon {
  id: string;
  code: string;
  title: string;
  kind: "percent" | "flat";
  value: number;
  min_cart_value: number;
  ends_at?: string | null;
  rule_text: string;
}
export interface PublicOffer {
  id: string;
  title: string;
  badge_text: string;
  rule_text: string;
  ends_at?: string | null;
}

export interface DeliveryAddress {
  name: string;
  phone: string;
  alt_phone: string;
  line1: string;
  line2: string;
  landmark: string;
  city: string;
  state: string;
  pincode: string;
  address_type: "home" | "office";
}

/** A delivery address saved for shop orders (not a wash-booking address). */
export interface SavedAddress extends DeliveryAddress {
  id: string;
  is_default: boolean;
}

export interface PincodeInfo {
  pincode: string;
  checked: boolean; // false when the courier couldn't be asked
  deliverable: boolean;
  cod: boolean;
  city: string;
  state: string | null;
  message: string;
}

export interface Shipment {
  courier: string;
  tracking_no: string;
  tracking_url: string;
  expected_delivery: string | null;
  shipped_at?: string;
}

export type HelpTopic = "where_is_my_order" | "damaged_or_wrong" | "return_or_replace" | "payment_or_refund" | "other";

export interface OrderHelp {
  id: string;
  topic: HelpTopic;
  topic_label: string;
  message: string;
  status: "open" | "resolved";
  at: string;
  reply?: string | null;
  replied_at?: string | null;
}

export interface CustomerOrder {
  id: string;
  order_no: string;
  status: string;
  status_label: string;
  items: (QuoteLine & { slug?: string })[];
  mrp_total?: number;
  subtotal: number;
  discount: number;
  discount_label?: string | null;
  shipping_fee: number;
  cod_fee: number;
  coupon_code?: string | null;
  coupon_discount?: number;
  total: number;
  address: DeliveryAddress;
  payment: { method: "online" | "cod"; status: string; paid_at?: string; refund_status?: string };
  cancellation_fee?: number;
  refund_amount?: number;
  timeline: { status: string; label: string; at: string }[];
  shipment: Shipment | null;
  help: OrderHelp[];
  cancel_reason?: string;
  has_invoice: boolean;
  invoice: { number: string; issued_at: string } | null;
  created_at: string;
}

export interface Checkout {
  order_id: string;
  amount: number;
  currency: string;
  key_id: string;
  mode: string;
  description: string;
}

export interface PublicReview {
  id: string;
  name: string;
  rating: number;
  title: string;
  body: string;
  verified: boolean;
  reply?: string | null;
  created_at: string;
}

const get = <T>(url: string, params?: object) => apiClient.get<ApiSuccess<T>>(url, { params }).then((r) => r.data.data);

export const shopApi = {
  categories: () => get<ShopCategoryPublic[]>("/shop/categories"),
  products: (params?: { q?: string; category?: string; sort?: string; page_size?: number }) => apiClient.get<ApiPaginated<ShopProduct>>("/shop/products", { params: { page_size: 60, ...params } }).then((r) => r.data.data),
  /** Every product (the server pages at 60): the shop page filters and counts them in the browser. */
  allProducts: async () => {
    const first = await apiClient.get<ApiPaginated<ShopProduct>>("/shop/products", { params: { page_size: 60 } }).then((r) => r.data);
    const rows = [...first.data];
    for (let page = 2; page <= Math.min(first.meta.total_pages, 10); page++) {
      rows.push(...(await apiClient.get<ApiPaginated<ShopProduct>>("/shop/products", { params: { page_size: 60, page } }).then((r) => r.data.data)));
    }
    return rows;
  },
  product: (slug: string) => get<ShopProduct>(`/shop/products/${slug}`),
  reviews: (slug: string) => get<PublicReview[]>(`/shop/products/${slug}/reviews`),
  reviewStatus: (slug: string) => get<{ can_review: boolean; reason: "not_delivered" | "already_reviewed" | "not_customer" | null }>(`/shop/products/${slug}/review-status`),
  addReview: (slug: string, b: { rating: number; title?: string; body?: string }) => apiClient.post<ApiSuccess<null>>(`/shop/products/${slug}/reviews`, b).then((r) => r.data),
  homeBanners: () => get<ShopHomeBannerPublic[]>("/shop/home-banners"),
  collections: (homeOnly = false) => get<ShopCollectionPublic[]>("/shop/collections", { home_only: homeOnly }),
  combos: () => get<ShopComboPublic[]>("/shop/combos"),
  settings: () => get<ShopPublicSettings>("/shop/settings"),
  publicCoupons: () => get<PublicCoupon[]>("/shop/coupons/public"),
  publicOffers: () => get<PublicOffer[]>("/shop/offers/public"),

  quote: (b: { items: CartLineInput[]; state?: string; pincode?: string; payment_method?: "online" | "cod"; coupon_code?: string; with_coupons?: boolean }) => apiClient.post<ApiSuccess<Quote>>("/shop/cart/quote", b).then((r) => r.data.data),
  /** Mirrors a signed-in customer's cart server-side (admin cart-recovery only — never priced from here). */
  syncCart: (items: CartLineInput[]) => apiClient.put("/shop/cart", { items }),
  createOrder: (b: { items: CartLineInput[]; address: DeliveryAddress; payment_method: "online" | "cod"; coupon_code?: string }) => apiClient.post<ApiSuccess<{ order: CustomerOrder; checkout: Checkout | null }>>("/shop/orders", b).then((r) => r.data.data),
  verifyPayment: (orderId: string, b: { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }) => apiClient.post<ApiSuccess<CustomerOrder>>(`/shop/orders/${orderId}/verify-payment`, b).then((r) => r.data.data),
  orders: () => get<CustomerOrder[]>("/shop/orders"),
  order: (id: string) => get<CustomerOrder>(`/shop/orders/${id}`),
  askForHelp: (id: string, b: { topic: HelpTopic; message: string }) => apiClient.post<ApiSuccess<CustomerOrder>>(`/shop/orders/${id}/help`, b).then((r) => r.data.data),
  cancelOrder: (id: string, reason = "") => apiClient.post<ApiSuccess<CustomerOrder>>(`/shop/orders/${id}/cancel`, { reason }).then((r) => r.data.data),
  lastAddress: () => get<DeliveryAddress | null>("/shop/orders/last-address/me"),
  pincode: (pin: string) => get<PincodeInfo>(`/shop/pincode/${pin}`),
  addresses: () => get<SavedAddress[]>("/shop/addresses"),
  addAddress: (b: DeliveryAddress & { is_default: boolean }) => apiClient.post<ApiSuccess<SavedAddress>>("/shop/addresses", b).then((r) => r.data.data),
  updateAddress: (id: string, b: DeliveryAddress & { is_default: boolean }) => apiClient.put<ApiSuccess<SavedAddress>>(`/shop/addresses/${id}`, b).then((r) => r.data.data),
  defaultAddress: (id: string) => apiClient.post<ApiSuccess<SavedAddress[]>>(`/shop/addresses/${id}/default`).then((r) => r.data.data),
  deleteAddress: (id: string) => apiClient.delete<ApiSuccess<SavedAddress[]>>(`/shop/addresses/${id}`).then((r) => r.data.data),
  /** The bill as a PDF; fetched with the sign-in token, then saved by the browser. */
  invoice: async (id: string): Promise<{ blob: Blob; filename: string }> => {
    const r = await apiClient.get(`/shop/orders/${id}/invoice`, { responseType: "blob" });
    const name = /filename="?([^";]+)"?/.exec(String(r.headers["content-disposition"] ?? ""))?.[1] ?? "Blussit-Invoice.pdf";
    return { blob: r.data as Blob, filename: name };
  },

  wishlist: () => get<{ ids: string[]; products: ShopProduct[] }>("/shop/wishlist"),
  wishlistIds: () => get<string[]>("/shop/wishlist/ids"),
  wishlistAdd: (id: string) => apiClient.put<ApiSuccess<string[]>>(`/shop/wishlist/${id}`).then((r) => r.data.data),
  wishlistRemove: (id: string) => apiClient.delete<ApiSuccess<string[]>>(`/shop/wishlist/${id}`).then((r) => r.data.data),
};

/** Save a Blob under a file name (the bill download). */
export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}
