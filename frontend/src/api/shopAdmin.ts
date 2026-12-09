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

  uploadImage: async (file: File): Promise<string> => {
    const form = new FormData();
    form.append("file", file);
    const { data } = await apiClient.post<ApiSuccess<{ url: string }>>("/admin/shop/image", form, { headers: { "Content-Type": undefined }, timeout: 120_000 });
    return data.data.url;
  },
};
