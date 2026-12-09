import { apiClient, type ApiPaginated, type ApiSuccess } from "../lib/api-client";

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
  price: number;
  mrp?: number | null;
  weight_grams: number;
  length_cm?: number | null;
  width_cm?: number | null;
  height_cm?: number | null;
  hsn_code?: string | null;
  gst_rate: number;
  stock_qty: number;
  low_stock_threshold: number;
  track_stock: boolean;
  is_active: boolean;
  is_featured: boolean;
  tags: string[];
  related_ids: string[];
  display_order: number;
  rating_avg: number;
  rating_count: number;
}

export type ProductInput = Omit<ShopProductAdmin, "id" | "slug" | "rating_avg" | "rating_count" | "sku"> & { sku?: string };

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
  returns_note: string;
  default_low_stock_threshold: number;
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

  offers: () => get<ShopOffer[]>("/admin/shop/offers"),
  createOffer: (b: Partial<OfferInput>) => apiClient.post<ApiSuccess<ShopOffer>>("/admin/shop/offers", b).then((r) => r.data.data),
  updateOffer: (id: string, b: Partial<OfferInput>) => apiClient.put<ApiSuccess<ShopOffer>>(`/admin/shop/offers/${id}`, b).then((r) => r.data.data),
  deleteOffer: (id: string) => apiClient.delete(`/admin/shop/offers/${id}`),

  reviews: (params: { status?: string; page?: number; page_size?: number }) => apiClient.get<ApiPaginated<ShopReview>>("/admin/shop/reviews", { params }).then((r) => r.data),
  moderateReview: (id: string, b: { status?: string; admin_reply?: string }) => apiClient.put<ApiSuccess<ShopReview>>(`/admin/shop/reviews/${id}`, b).then((r) => r.data.data),
  deleteReview: (id: string) => apiClient.delete(`/admin/shop/reviews/${id}`),
  addReview: (productId: string, b: { reviewer_name: string; rating: number; title?: string; body?: string }) => apiClient.post<ApiSuccess<ShopReview>>(`/admin/shop/products/${productId}/reviews`, b).then((r) => r.data.data),

  settings: () => get<ShopSettings>("/admin/shop/settings"),
  saveSettings: (b: Partial<ShopSettings>) => apiClient.put<ApiSuccess<ShopSettings>>("/admin/shop/settings", b).then((r) => r.data.data),

  collections: () => get<ShopCollection[]>("/admin/shop/collections"),
  createCollection: (b: Partial<ShopCollection>) => apiClient.post<ApiSuccess<ShopCollection>>("/admin/shop/collections", b).then((r) => r.data.data),
  updateCollection: (id: string, b: Partial<ShopCollection>) => apiClient.put<ApiSuccess<ShopCollection>>(`/admin/shop/collections/${id}`, b).then((r) => r.data.data),
  deleteCollection: (id: string) => apiClient.delete(`/admin/shop/collections/${id}`),

  combos: () => get<ShopCombo[]>("/admin/shop/combos"),
  createCombo: (b: { title: string; description?: string; image?: string | null; items: ComboItemInput[]; price: number; display_order?: number; is_active?: boolean }) => apiClient.post<ApiSuccess<ShopCombo>>("/admin/shop/combos", b).then((r) => r.data.data),
  updateCombo: (id: string, b: Partial<{ title: string; description: string; image: string | null; items: ComboItemInput[]; price: number; display_order: number; is_active: boolean }>) => apiClient.put<ApiSuccess<ShopCombo>>(`/admin/shop/combos/${id}`, b).then((r) => r.data.data),
  deleteCombo: (id: string) => apiClient.delete(`/admin/shop/combos/${id}`),

  uploadImage: async (file: File): Promise<string> => {
    const form = new FormData();
    form.append("file", file);
    const { data } = await apiClient.post<ApiSuccess<{ url: string }>>("/admin/shop/image", form, { headers: { "Content-Type": undefined }, timeout: 120_000 });
    return data.data.url;
  },
};
