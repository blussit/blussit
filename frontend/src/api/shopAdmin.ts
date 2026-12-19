import { apiClient, type ApiPaginated, type ApiSuccess } from "../lib/api-client";
import type { MediaItem, OrderHelp, Shipment } from "./shop";

/** One line of a signed-in customer's cart, mirrored for the admin's cart-recovery list — a
 *  display copy, never priced here. Dropped from the list entirely once it's gone (deleted/hidden). */
export interface AbandonedCartItem {
  kind: "product" | "combo";
  id: string;
  name: string;
  url: string;
  image: string | null;
  price: number;
  qty: number;
}

export interface AbandonedCart {
  /** Same as `customer_id` — DataTable's row-key requirement. */
  id: string;
  customer_id: string;
  customer_name: string;
  phone: string;
  items: AbandonedCartItem[];
  item_count: number;
  cart_value: number;
  updated_at: string;
  last_reminded_at: string | null;
  marketing_opt_out: boolean;
}

export interface ShopCategory {
  id: string;
  name: string;
  slug: string;
  image?: string | null;
  display_order: number;
  is_active: boolean;
}

export interface ShopProductAdmin {
  id: string;
  name: string;
  slug: string;
  sku: string;
  category_id?: string | null;
  brand: string;
  size_label: string;
  short_description: string;
  description: string;
  highlights: string[];
  images: string[];
  /** Pictures and videos in the order customers see them. Older products may not have it yet: fall back to `images`. */
  media?: MediaItem[];
  how_to_use?: string;
  specs?: { label: string; value: string }[];
  option_group?: string | null;
  /** Another product's id: this one's description, highlights, specs, how-to-use and photos/videos
   *  fall back to that product's wherever its own are empty — typically another pack size of the
   *  same item, so the admin doesn't retype the same content for every size. */
  shares_content_from?: string | null;
  /** Read-only, sent alongside when `shares_content_from` is set: what this product would show for
   *  each shareable field right now — the editor's "shared from X" preview, never itself editable. */
  shared_content?: { description: string; highlights: string[]; specs: { label: string; value: string }[]; how_to_use: string; media: MediaItem[]; images: string[] } | null;
  shares_content_from_name?: string | null;
  /** Read-only: own cover photo, or the shared one if this product has none of its own. */
  thumbnail?: string | null;
  /** Read-only: other products in the same pack-size group ("Product Group Name"), for the admin list. */
  siblings?: { id: string; name: string; size_label: string }[];
  price: number;
  mrp?: number | null;
  weight_grams: number;
  length_cm?: number | null;
  width_cm?: number | null;
  height_cm?: number | null;
  hsn_code?: string | null;
  return_days?: number | null;
  replace_days?: number | null;
  gst_rate: number;
  stock_qty: number;
  low_stock_threshold: number;
  track_stock: boolean;
  is_active: boolean;
  is_featured: boolean;
  cod_allowed: boolean;
  tags: string[];
  related_ids: string[];
  display_order: number;
  rating_avg: number;
  rating_count: number;
}

/** Courier details the customer sees on the order. */
export interface ShipmentInput {
  courier?: string;
  tracking_no?: string;
  tracking_url?: string;
  expected_delivery?: string | null;
}

export type ProductInput = Omit<ShopProductAdmin, "id" | "slug" | "rating_avg" | "rating_count" | "sku" | "shared_content" | "shares_content_from_name" | "thumbnail" | "siblings"> & { sku?: string };

export interface ShopSummary {
  products: number;
  active: number;
  out_of_stock: number;
  low_stock: number;
  pending_reviews: number;
  stock_value: number;
}

export interface StockMove {
  id: string;
  delta: number;
  reason: string;
  note: string;
  qty_after: number;
  created_at: string;
}

export interface ShopOffer {
  id: string;
  title: string;
  badge_text: string;
  kind: "percent" | "flat";
  value: number;
  scope: "all" | "category" | "product";
  target_ids: string[];
  min_cart_value: number;
  starts_at?: string | null;
  ends_at?: string | null;
  is_active: boolean;
  is_live: boolean;
}
export type OfferInput = Omit<ShopOffer, "id" | "is_live">;

export interface ShopCoupon {
  id: string;
  code: string;
  title: string;
  kind: "percent" | "flat";
  value: number;
  max_discount?: number | null;
  min_cart_value: number;
  scope: "all" | "category" | "product";
  target_ids: string[];
  starts_at?: string | null;
  ends_at?: string | null;
  total_limit?: number | null;
  per_user_limit?: number | null;
  is_active: boolean;
  is_public: boolean;
  used_count: number;
  state: "live" | "off" | "scheduled" | "expired" | "used_up";
  rule_text: string;
}
export type CouponInput = Omit<ShopCoupon, "id" | "used_count" | "state" | "rule_text">;

export interface ShopReview {
  id: string;
  product_id: string;
  product_name: string;
  reviewer_name: string;
  rating: number;
  title: string;
  body: string;
  status: "pending" | "approved" | "hidden";
  verified_purchase: boolean;
  source: string;
  admin_reply?: string | null;
  created_at: string;
}

export interface ShopSettings {
  legal_name: string;
  address: string;
  phone: string;
  email: string;
  gstin: string | null;
  invoice_prefix: string;
  shipping_fee: number;
  free_shipping_above: number;
  cod_enabled: boolean;
  cod_fee: number;
  cancel_fee?: number;
  returns_note: string;
  return_days: number | null;
  replace_days: number | null;
  default_low_stock_threshold: number;
  delivery_states: string[];
  courier_auto_book: boolean;
  pickup_location_name: string;
  default_box_length_cm: number;
  default_box_width_cm: number;
  default_box_height_cm: number;
}

export interface Parcel {
  weight_grams: number;
  length_cm: number;
  width_cm: number;
  height_cm: number;
}

export interface CourierBooking {
  state: "queued" | "booking" | "booked" | "failed" | "cancelled" | "cancel_queued" | "cancel_failed";
  ref: string;
  waybill?: string | null;
  error?: string;
  status?: string;
  status_type?: string;
  location?: string;
  status_at?: string | null;
  checked_at?: string | null;
  instructions?: string;
  parcel?: Parcel;
  scans?: { at: string | null; what: string; where: string }[];
}

export interface CourierSummary {
  connected: boolean;
  pickup_location_name: string;
  auto_book: boolean;
  awaiting_pickup: number;
  last_pickup?: { id: string; date: string; time: string; count: number } | null;
}

export interface ShopCollection {
  id: string;
  title: string;
  slug: string;
  description: string;
  image?: string | null;
  product_ids: string[];
  show_on_home: boolean;
  display_order: number;
  is_active: boolean;
}

/** One slide of the shop's home-page banner carousel. Heading, subheading and the button are
 *  each independently optional — a bare photo with none of them is a deliberate choice, not a
 *  half-filled form. The button needs a category to open, so each implies the other. */
export interface ShopHomeBanner {
  id: string;
  image: string;
  heading: string;
  subheading: string;
  button_label: string;
  category_id?: string | null;
  category_slug?: string | null;
  category_name?: string | null;
  display_order: number;
  is_active: boolean;
}

export interface ComboItemInput {
  product_id: string;
  qty: number;
}
export interface ShopCombo {
  id: string;
  title: string;
  slug: string;
  description: string;
  image?: string | null;
  price: number;
  regular_total: number;
  savings: number;
  is_active: boolean;
  display_order: number;
  can_make: number | null;
  complete: boolean;
  in_stock: boolean;
  raw_items: ComboItemInput[];
  items: { product_id: string; qty: number; name: string; size_label: string; image?: string | null; price: number }[];
}

export type OrderStatus = "pending_payment" | "confirmed" | "packed" | "shipped" | "delivered" | "cancelled" | "returned";

export interface ShopOrder {
  id: string;
  order_no: string;
  status: OrderStatus;
  status_label: string;
  customer_name?: string;
  items: { kind: string; name: string; size_label: string; image?: string | null; qty: number; unit_price: number; line_total: number }[];
  subtotal: number;
  discount: number;
  discount_label?: string | null;
  shipping_fee: number;
  cod_fee: number;
  coupon_code?: string | null;
  coupon_discount?: number;
  total: number;
  address: { name: string; phone: string; alt_phone?: string; line1: string; line2?: string; landmark: string; city: string; state: string; pincode: string; address_type?: "home" | "office" };
  payment: { method: "online" | "cod"; status: string; razorpay_payment_id?: string; paid_at?: string; refund_status?: string };
  timeline: { status: string; at: string; by?: string; note?: string }[];
  shipment?: Shipment | null;
  courier_booking?: CourierBooking | null;
  help?: OrderHelp[];
  help_open?: number;
  admin_notes?: { text: string; by?: string; at: string }[];
  has_invoice?: boolean;
  needs_attention?: string;
  /** A shipped order was cancelled while the parcel is on the road: it has to come back. */
  needs_rto?: boolean;
  stock_pending_return?: boolean;
  courier_cancel?: "cancelled" | "failed" | "none";
  cancel_reason?: string;
  created_at: string;
}

export interface ShopSales {
  days: number;
  revenue: number;
  orders: number;
  avg_order: number;
  by_day: { day: string; revenue: number; orders: number }[];
  top_products: { product_id: string; name: string; units: number }[];
  status_counts: Record<string, number>;
  to_pack: number;
  needs_attention: number;
  help_open?: number;
}

const get = <T>(url: string, params?: object) => apiClient.get<ApiSuccess<T>>(url, { params }).then((r) => r.data.data);

export const shopAdminApi = {
  summary: () => get<ShopSummary>("/admin/shop/summary"),
  categories: () => get<ShopCategory[]>("/admin/shop/categories"),
  createCategory: (b: { name: string; image?: string | null; display_order?: number }) => apiClient.post<ApiSuccess<ShopCategory>>("/admin/shop/categories", b).then((r) => r.data.data),
  updateCategory: (id: string, b: Partial<ShopCategory>) => apiClient.put<ApiSuccess<ShopCategory>>(`/admin/shop/categories/${id}`, b).then((r) => r.data.data),
  deleteCategory: (id: string) => apiClient.delete(`/admin/shop/categories/${id}`),

  products: (params: { q?: string; category_id?: string; status?: string; page?: number; page_size?: number }) => apiClient.get<ApiPaginated<ShopProductAdmin>>("/admin/shop/products", { params }).then((r) => r.data),
  product: (id: string) => get<ShopProductAdmin>(`/admin/shop/products/${id}`),
  createProduct: (b: Partial<ProductInput>) => apiClient.post<ApiSuccess<ShopProductAdmin>>("/admin/shop/products", b).then((r) => r.data.data),
  updateProduct: (id: string, b: Partial<ProductInput>) => apiClient.put<ApiSuccess<ShopProductAdmin>>(`/admin/shop/products/${id}`, b).then((r) => r.data.data),
  deleteProduct: (id: string) => apiClient.delete(`/admin/shop/products/${id}`),
  adjustStock: (id: string, b: { delta: number; reason: string; note?: string }) => apiClient.post<ApiSuccess<ShopProductAdmin>>(`/admin/shop/products/${id}/stock`, b).then((r) => r.data.data),
  stockMoves: (id: string) => get<StockMove[]>(`/admin/shop/products/${id}/stock-moves`),

  carts: (params: { page?: number; page_size?: number } = {}) => apiClient.get<ApiPaginated<AbandonedCart>>("/admin/shop/carts", { params }).then((r) => r.data),
  remindCart: (customerId: string) => apiClient.post<ApiSuccess<{ sent: boolean }>>(`/admin/shop/carts/${customerId}/remind`).then((r) => r.data.data),

  offers: () => get<ShopOffer[]>("/admin/shop/offers"),
  createOffer: (b: Partial<OfferInput>) => apiClient.post<ApiSuccess<ShopOffer>>("/admin/shop/offers", b).then((r) => r.data.data),
  updateOffer: (id: string, b: Partial<OfferInput>) => apiClient.put<ApiSuccess<ShopOffer>>(`/admin/shop/offers/${id}`, b).then((r) => r.data.data),
  deleteOffer: (id: string) => apiClient.delete(`/admin/shop/offers/${id}`),

  coupons: () => get<ShopCoupon[]>("/admin/shop/coupons"),
  createCoupon: (b: Partial<CouponInput>) => apiClient.post<ApiSuccess<ShopCoupon>>("/admin/shop/coupons", b).then((r) => r.data.data),
  updateCoupon: (id: string, b: Partial<CouponInput>) => apiClient.put<ApiSuccess<ShopCoupon>>(`/admin/shop/coupons/${id}`, b).then((r) => r.data.data),
  deleteCoupon: (id: string) => apiClient.delete(`/admin/shop/coupons/${id}`),

  reviews: (params: { status?: string; page?: number; page_size?: number }) => apiClient.get<ApiPaginated<ShopReview>>("/admin/shop/reviews", { params }).then((r) => r.data),
  moderateReview: (id: string, b: { status?: string; admin_reply?: string }) => apiClient.put<ApiSuccess<ShopReview>>(`/admin/shop/reviews/${id}`, b).then((r) => r.data.data),
  deleteReview: (id: string) => apiClient.delete(`/admin/shop/reviews/${id}`),
  addReview: (productId: string, b: { reviewer_name: string; rating: number; title?: string; body?: string }) => apiClient.post<ApiSuccess<ShopReview>>(`/admin/shop/products/${productId}/reviews`, b).then((r) => r.data.data),

  settings: () => get<ShopSettings>("/admin/shop/settings"),
  saveSettings: (b: Partial<ShopSettings>) => apiClient.put<ApiSuccess<ShopSettings>>("/admin/shop/settings", b).then((r) => r.data.data),

  homeBanners: () => get<ShopHomeBanner[]>("/admin/shop/home-banners"),
  createHomeBanner: (b: { image: string; heading?: string; subheading?: string; button_label?: string; category_id?: string | null; display_order?: number; is_active?: boolean }) =>
    apiClient.post<ApiSuccess<ShopHomeBanner>>("/admin/shop/home-banners", b).then((r) => r.data.data),
  updateHomeBanner: (id: string, b: Partial<{ image: string; heading: string; subheading: string; button_label: string; category_id: string | null; clear_category: boolean; display_order: number; is_active: boolean }>) =>
    apiClient.put<ApiSuccess<ShopHomeBanner>>(`/admin/shop/home-banners/${id}`, b).then((r) => r.data.data),
  deleteHomeBanner: (id: string) => apiClient.delete(`/admin/shop/home-banners/${id}`),

  collections: () => get<ShopCollection[]>("/admin/shop/collections"),
  createCollection: (b: Partial<ShopCollection>) => apiClient.post<ApiSuccess<ShopCollection>>("/admin/shop/collections", b).then((r) => r.data.data),
  updateCollection: (id: string, b: Partial<ShopCollection>) => apiClient.put<ApiSuccess<ShopCollection>>(`/admin/shop/collections/${id}`, b).then((r) => r.data.data),
  deleteCollection: (id: string) => apiClient.delete(`/admin/shop/collections/${id}`),

  combos: () => get<ShopCombo[]>("/admin/shop/combos"),
  createCombo: (b: { title: string; description?: string; image?: string | null; items: ComboItemInput[]; price: number; display_order?: number; is_active?: boolean }) => apiClient.post<ApiSuccess<ShopCombo>>("/admin/shop/combos", b).then((r) => r.data.data),
  updateCombo: (id: string, b: Partial<{ title: string; description: string; image: string | null; items: ComboItemInput[]; price: number; display_order: number; is_active: boolean }>) => apiClient.put<ApiSuccess<ShopCombo>>(`/admin/shop/combos/${id}`, b).then((r) => r.data.data),
  deleteCombo: (id: string) => apiClient.delete(`/admin/shop/combos/${id}`),

  orders: (params: { status?: string; q?: string; page?: number; page_size?: number }) => apiClient.get<ApiPaginated<ShopOrder>>("/admin/shop/orders", { params }).then((r) => r.data),
  order: (id: string) => get<ShopOrder>(`/admin/shop/orders/${id}`),
  setOrderStatus: (id: string, b: { status: string; note?: string; restock?: boolean } & ShipmentInput) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/status`, b).then((r) => r.data.data),
  setShipment: (id: string, b: ShipmentInput) => apiClient.put<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/shipment`, b).then((r) => r.data.data),
  courier: () => get<CourierSummary>("/admin/shop/courier"),
  courierRefreshAll: () => apiClient.post<ApiSuccess<{ checked: number; changed: number }>>("/admin/shop/courier/refresh").then((r) => r.data.data),
  courierPickup: (b: { pickup_date: string; pickup_time: string; package_count: number }) => apiClient.post<ApiSuccess<{ id: string }>>("/admin/shop/courier/pickup", b).then((r) => r.data.data),
  courierParcel: (id: string) => get<Parcel>(`/admin/shop/orders/${id}/courier/parcel`),
  courierBook: (id: string, b: Partial<Parcel>) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/courier/book`, b).then((r) => r.data.data),
  courierRefresh: (id: string) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/courier/refresh`).then((r) => r.data.data),
  courierCancel: (id: string) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/courier/cancel`).then((r) => r.data.data),
  /** Our 4 x 6 inch shipping label (or the same label on an A4 sheet) as a PDF. */
  courierLabel: (id: string, size: "4x6" | "a4") => apiClient.get(`/admin/shop/orders/${id}/courier/label`, { params: { size }, responseType: "blob" }).then((r) => r.data as Blob),
  courierTheirLabel: (id: string) => get<{ url: string }>(`/admin/shop/orders/${id}/courier/label/delhivery`),
  replyToHelp: (orderId: string, helpId: string, b: { message: string; resolve: boolean }) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${orderId}/help/${helpId}/reply`, b).then((r) => r.data.data),
  addOrderNote: (id: string, note: string) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/note`, { note }).then((r) => r.data.data),
  /** The customer's bill as a PDF (the server only issues it once the order is delivered). */
  orderInvoice: async (id: string): Promise<{ blob: Blob; filename: string }> => {
    const r = await apiClient.get(`/admin/shop/orders/${id}/invoice`, { responseType: "blob" });
    return { blob: r.data as Blob, filename: /filename="?([^";]+)"?/.exec(String(r.headers["content-disposition"] ?? ""))?.[1] ?? "Blussit-Invoice.pdf" };
  },
  /** CSV downloads: fetched with the sign-in token, then saved by the browser. */
  exportOrders: async (params: { status?: string; q?: string }): Promise<Blob> => (await apiClient.get("/admin/shop/orders/export", { params, responseType: "blob" })).data as Blob,
  exportProducts: async (): Promise<Blob> => (await apiClient.get("/admin/shop/products/export", { responseType: "blob" })).data as Blob,
  duplicateProduct: (id: string) => apiClient.post<ApiSuccess<ShopProductAdmin>>(`/admin/shop/products/${id}/duplicate`).then((r) => r.data.data),
  bulkProducts: (ids: string[], action: "show" | "hide" | "delete") => apiClient.post<ApiSuccess<{ changed: number }>>("/admin/shop/products/bulk", { ids, action }).then((r) => r.data.data),
  /** `cancellation_fee` (whole rupees Blussit keeps) is for paid online orders only; leave it out for a full refund. */
  cancelOrder: (id: string, reason: string, cancellation_fee?: number) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/cancel`, { reason, ...(cancellation_fee !== undefined ? { cancellation_fee } : {}) }).then((r) => r.data.data),
  returnStock: (id: string) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/return-stock`).then((r) => r.data.data),
  refundOrder: (id: string) => apiClient.post<ApiSuccess<ShopOrder>>(`/admin/shop/orders/${id}/refund`).then((r) => r.data.data),
  sales: (days = 30) => get<ShopSales>("/admin/shop/sales", { days }),

  /** One short product video (MP4 or WebM, up to 30 MB). */
  uploadVideo: async (file: File): Promise<string> => {
    const form = new FormData();
    form.append("file", file);
    const { data } = await apiClient.post<ApiSuccess<{ url: string }>>("/admin/shop/video", form, { headers: { "Content-Type": undefined }, timeout: 300_000 });
    return data.data.url;
  },
  uploadImage: async (file: File): Promise<string> => {
    const form = new FormData();
    form.append("file", file);
    const { data } = await apiClient.post<ApiSuccess<{ url: string }>>("/admin/shop/image", form, { headers: { "Content-Type": undefined }, timeout: 120_000 });
    return data.data.url;
  },
};
