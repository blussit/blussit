# Plan: city pricing, image picker, admin booking, WhatsApp city question

Status: proposed, not built. Written 2026-12-14.

## What changes for people

| Who | What they get |
|---|---|
| Admin | Sets prices for each city on a service, add-on or combo, or marks it "not offered here". Picks a photo already uploaded or uploads a new one. Books a job for any service center. |
| Website and app customer | Sees their city's prices. No city, or a city we don't serve: sees the primary prices. |
| WhatsApp customer | Chooses a city first, then books as today, at that city's prices. |

## The core idea (why this stays small)

Today one function prices a booking (`BookingService._price_services`, using `_resolve_price`). We don't change that maths.

- The prices already on a service **are the primary prices**.
- A service or combo gets one new optional field, `city_pricing`: the price fields that differ in a city, plus `available`.
- One new helper, `localized(item, city)`, returns a copy of the service with that city's prices. Every existing calculation then works on it unchanged.
- A service center already has a city, so centers in the same city share prices.
- No `city_pricing` means exactly today's behaviour. No data migration.

## Rules

1. The price is decided by the city of the **service center doing the job**. Before an address is known, the chosen city is used for display.
2. If the address turns out to be in another city, the new price is shown before confirming.
3. Saved bookings are never repriced. A service added later uses the booking's center city.
4. Unchanged: travel charge, captain fee, coupons, payroll, franchise share (the share follows the booking amount).

## Steps

| # | Step | Reuses | Main files |
|---|---|---|---|
| 1 | `city_pricing` field, `localized()` helper, `?city=` on service and combo lists | `/service-centers/cities`, `_resolve_price` | `catalog_schema`, `catalog_service`, new `city_pricing.py` |
| 2 | Booking, quote, add-ons and edits price by center city | `_price_services`, `_resolve_service_center` | `booking_service`, `booking_admin_edit_service` |
| 3 | Admin price tabs: Primary, then one per served city | existing price grid | `AdminServicesPage`, `AdminComboOffersPage` |
| 4 | "Choose from uploaded" beside upload | `upload_catalogue_image`, `uploaded_photos`, `ImageUploader` | `catalog_routes`, `AdminServicesPage` |
| 5 | Admin "New Booking": center first, then the manager's booking screen | `QuickBookFlow` manager mode, `manager-quick` | `booking_schema`, `booking_controller`, `QuickBookFlow`, `App.tsx` |
| 6 | Website and app show city prices; header location chip becomes a city choice | `CityPicker`, `preferred_city`, `priceForType` | catalog API calls, landing and booking components |
| 7 | WhatsApp: city question, then today's flow | list messages, coverage requests, `preferred_city` | `whatsapp_bot_service` |

Order matters: 1 and 2 first (prices correct on the server), then the screens, WhatsApp last.

## Things to get right

- **Image picker:** the upload records also hold captain job photos. The picker must list catalogue pictures only (tag new uploads `catalogue`; include pictures already used on services, categories and tiles).
- **Admin booking:** the chosen center overrides the address match. Warn if the address is outside it. Managers stay locked to their own center.
- **Not offered in a city:** hidden there, and the server refuses it, including on WhatsApp and "book again".
- **WhatsApp "Book Again":** the city comes from the previous booking; don't ask.
- **SEO pages** are built ahead of time, so they keep primary prices until the live price loads.
- **City spelling:** cities are matched ignoring case and spaces, and chosen from a list, never typed by the admin.

## Tests

- Existing tests must pass untouched after steps 1 and 2: this proves nothing changed for services without city prices.
- New `test_city_pricing.py`: city price, fallback to primary, not offered, add-on added later, saved booking unchanged, pass and coupon on a city price.
- Extend the manager booking tests (chosen center; manager can't pick another) and the WhatsApp bot tests (city question, unlisted city).
- Run the whole suite before and after.

## Branch

Build on a new branch from `landing-hero-v3`, since this touches core booking. `blussit-v2` holds other unpushed booking work, so expect to merge the two later.

## Decisions needed

| # | Question | Suggested |
|---|---|---|
| 1 | Should monthly, society and custom **plans** also have city prices? | Not in this round: one plan price everywhere |
| 2 | With only one served city (today: Indore), should WhatsApp still ask the city? | No, ask once a second city exists |
| 3 | Can a city **not offer** a service? | Yes |
