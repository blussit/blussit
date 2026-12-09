# Shop admin plan (e-commerce side of Blussit)

One admin login, two separate workspaces: **Bookings** and **Shop** (toggle at the top of the sidebar). The Shop has its own
sidebar, routes (`/admin/shop/*`), API (`/admin/shop/*`) and collections (`shop_*`). Checkout waits for GoKwik access; our own
cart + Razorpay is the fallback. Courier: Delhivery. Font: Outfit (free).

| Step | What | Status |
|---|---|---|
| 1 | Catalogue backend: products, categories, stock ledger, offers, reviews, settings | done |
| 2 | Admin: workspace switch, dashboard, products (full editor, photos), stock + history, categories | done |
| 3 | Admin: offers, reviews moderation, settings (business details, shipping, COD, GSTIN) | done |
| 4 | Groups (collections) and combos/bundles: backend + admin | done |
| 4b | Admin: product bulk import/export (CSV) and variants (pack sizes under one product) | optional, later |
| 5 | Orders backend: quote, create (stock held), Razorpay, COD, cancel/return (stock back), Madhya-Pradesh-only rule until a GSTIN is saved | done |
| 6 | Admin: orders (status flow, notes, cancel, refund), sales dashboard (revenue, orders, top products, by day) | done |
| 7 | Invoices: PDF bill in Blussit's name (plain invoice until a GSTIN is saved, then tax invoice) | done |
| 8 | Shipping: Delhivery shipment, label, tracking, delivered/returned (needs API token + pickup warehouse) | |
| 9 | Storefront on the real API (products, detail, reviews, cart, checkout, my orders, wishlist, bill download) | done |
| 10 | Purchasing: suppliers + purchase orders that feed stock; reports and CSV export; shop coupons | |
| 11 | GoKwik checkout swap-in (needs merchant credentials and docs) | |
