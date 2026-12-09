import { PRODUCTS, getProduct, type Product } from "../data/products";

/**
 * Where the shop reads products from. Today: the local catalogue in src/data/products.ts.
 * When the products backend lands, only these two functions change (GET /products, GET /products/{slug});
 * every page and the cart already go through them.
 */
export const productsApi = {
  list: async (): Promise<Product[]> => PRODUCTS,
  get: async (id: string): Promise<Product | null> => getProduct(id) ?? null,
};
