"""Request bodies for the shop (products) module. Kept apart from the bookings catalogue on purpose."""
import re
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


def _clean_list(values: Optional[list[str]], limit: int, each: int) -> Optional[list[str]]:
    if values is None:
        return None
    out = [v.strip()[:each] for v in values if isinstance(v, str) and v.strip()]
    return out[:limit]


_YT_ID = re.compile(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/))([A-Za-z0-9_-]{11})")


def youtube_id(url: str) -> Optional[str]:
    m = _YT_ID.search(url or "")
    return m.group(1) if m else None


class MediaItem(BaseModel):
    """One picture or video on a product page. The list's order is the order customers see; the first is the cover."""
    type: Literal["image", "video", "youtube"]
    url: str = Field(min_length=5, max_length=500)

    @field_validator("url")
    @classmethod
    def _url(cls, v: str, info):
        v = v.strip()
        kind = info.data.get("type")
        if kind == "youtube":
            vid = youtube_id(v)
            if not vid:
                raise ValueError("Paste a YouTube link, for example https://youtu.be/abcdefghijk")
            return f"https://www.youtube.com/watch?v={vid}"
        if kind == "video":
            from app.core.storage import is_own_upload_url

            if not is_own_upload_url(v):
                raise ValueError("Videos must be uploaded here, or added as a YouTube link")
            return v
        if not re.match(r"^https?://", v):
            raise ValueError("Pictures must be uploaded here")
        return v


class SpecRow(BaseModel):
    """A line in the "Details" table, for example Pack Size = 500 ml."""
    label: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=160)

    @field_validator("label", "value")
    @classmethod
    def _strip(cls, v: str):
        v = v.strip()
        if not v:
            raise ValueError("Leave no blank rows")
        return v


class ShopCategoryCreate(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    image: Optional[str] = Field(default=None, max_length=500)
    display_order: int = 0


class ShopCategoryUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=60)
    image: Optional[str] = Field(default=None, max_length=500)
    display_order: Optional[int] = None
    is_active: Optional[bool] = None


class ProductCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    category_id: Optional[str] = None
    brand: str = Field(default="Blussit", max_length=60)
    sku: Optional[str] = Field(default=None, max_length=40)
    size_label: str = Field(default="", max_length=40, description='Pack size shown to customers, e.g. "500 ml"')
    short_description: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=4000)
    highlights: list[str] = Field(default_factory=list)
    images: list[str] = Field(default_factory=list)
    media: Optional[list[MediaItem]] = Field(default=None, max_length=12, description="Pictures and videos in the order customers see them; replaces `images` when given")
    how_to_use: str = Field(default="", max_length=2000, description="One step per line")
    specs: list[SpecRow] = Field(default_factory=list, max_length=14)
    option_group: Optional[str] = Field(default=None, max_length=60, description="Products with the same group name show as pack-size choices on each other's page")
    shares_content_from: Optional[str] = Field(default=None, max_length=40, description="Another product's id: wherever this one's description, highlights, specs, how-to-use or photos/videos are left empty, that product's own are shown instead — typically another pack size of the same item")
    price: float = Field(gt=0, le=1_000_000, description="Selling price in rupees")
    mrp: Optional[float] = Field(default=None, gt=0, le=1_000_000, description="Struck-through price; display only")
    weight_grams: int = Field(gt=0, le=50_000, description="Packed weight of one unit, used to book the courier")
    length_cm: Optional[float] = Field(default=None, gt=0, le=200)
    width_cm: Optional[float] = Field(default=None, gt=0, le=200)
    height_cm: Optional[float] = Field(default=None, gt=0, le=200)
    hsn_code: Optional[str] = Field(default=None, max_length=12)
    return_days: Optional[int] = Field(default=None, ge=0, le=365, description="Return window in days; 0 = not returnable; empty = the shop's setting")
    replace_days: Optional[int] = Field(default=None, ge=0, le=365, description="Replacement window in days; 0 = no replacement; empty = the shop's setting")
    gst_rate: float = Field(default=0, ge=0, le=28, description="Percent included in the price; 0 until a GSTIN is registered")
    stock_qty: int = Field(default=0, ge=0, le=1_000_000)
    low_stock_threshold: int = Field(default=5, ge=0, le=100_000)
    track_stock: bool = True
    is_active: bool = True
    is_featured: bool = False
    cod_allowed: bool = Field(default=True, description="Off for products not yet trusted with cash on delivery; a cart with one blocks COD for the whole order")
    tags: list[str] = Field(default_factory=list)
    related_ids: list[str] = Field(default_factory=list)
    display_order: int = 0

    @field_validator("highlights")
    @classmethod
    def _h(cls, v):
        return _clean_list(v, 8, 80)

    @field_validator("images")
    @classmethod
    def _i(cls, v):
        return _clean_list(v, 8, 500)

    @field_validator("tags")
    @classmethod
    def _t(cls, v):
        return _clean_list(v, 12, 30)

    @field_validator("related_ids")
    @classmethod
    def _r(cls, v):
        return _clean_list(v, 8, 40)


class ProductUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    category_id: Optional[str] = None
    brand: Optional[str] = Field(default=None, max_length=60)
    sku: Optional[str] = Field(default=None, max_length=40)
    size_label: Optional[str] = Field(default=None, max_length=40)
    short_description: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    highlights: Optional[list[str]] = None
    images: Optional[list[str]] = None
    media: Optional[list[MediaItem]] = Field(default=None, max_length=12)
    how_to_use: Optional[str] = Field(default=None, max_length=2000)
    specs: Optional[list[SpecRow]] = Field(default=None, max_length=14)
    option_group: Optional[str] = Field(default=None, max_length=60)
    shares_content_from: Optional[str] = Field(default=None, max_length=40)
    price: Optional[float] = Field(default=None, gt=0, le=1_000_000)
    mrp: Optional[float] = Field(default=None, ge=0, le=1_000_000)
    weight_grams: Optional[int] = Field(default=None, gt=0, le=50_000)
    length_cm: Optional[float] = Field(default=None, gt=0, le=200)
    width_cm: Optional[float] = Field(default=None, gt=0, le=200)
    height_cm: Optional[float] = Field(default=None, gt=0, le=200)
    hsn_code: Optional[str] = Field(default=None, max_length=12)
    return_days: Optional[int] = Field(default=None, ge=0, le=365)
    replace_days: Optional[int] = Field(default=None, ge=0, le=365)
    gst_rate: Optional[float] = Field(default=None, ge=0, le=28)
    low_stock_threshold: Optional[int] = Field(default=None, ge=0, le=100_000)
    track_stock: Optional[bool] = None
    is_active: Optional[bool] = None
    is_featured: Optional[bool] = None
    cod_allowed: Optional[bool] = None
    tags: Optional[list[str]] = None
    related_ids: Optional[list[str]] = None
    display_order: Optional[int] = None

    @field_validator("highlights")
    @classmethod
    def _h(cls, v):
        return _clean_list(v, 8, 80)

    @field_validator("images")
    @classmethod
    def _i(cls, v):
        return _clean_list(v, 8, 500)

    @field_validator("tags")
    @classmethod
    def _t(cls, v):
        return _clean_list(v, 12, 30)

    @field_validator("related_ids")
    @classmethod
    def _r(cls, v):
        return _clean_list(v, 8, 40)


StockReason = Literal["restock", "adjustment", "damage", "return", "correction"]


class StockAdjust(BaseModel):
    """delta is signed: +20 for a delivery from the supplier, -2 for damaged units."""
    delta: int = Field(ge=-100_000, le=100_000)
    reason: StockReason = "adjustment"
    note: str = Field(default="", max_length=200)

    @field_validator("delta")
    @classmethod
    def _nz(cls, v):
        if v == 0:
            raise ValueError("Change must not be zero")
        return v


class OfferCreate(BaseModel):
    title: str = Field(min_length=2, max_length=60)
    badge_text: str = Field(default="", max_length=24)
    kind: Literal["percent", "flat"]
    value: float = Field(gt=0, le=100_000)
    scope: Literal["all", "category", "product"] = "all"
    target_ids: list[str] = Field(default_factory=list)
    min_cart_value: float = Field(default=0, ge=0)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    is_active: bool = True


class OfferUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=2, max_length=60)
    badge_text: Optional[str] = Field(default=None, max_length=24)
    kind: Optional[Literal["percent", "flat"]] = None
    value: Optional[float] = Field(default=None, gt=0, le=100_000)
    scope: Optional[Literal["all", "category", "product"]] = None
    target_ids: Optional[list[str]] = None
    min_cart_value: Optional[float] = Field(default=None, ge=0)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    is_active: Optional[bool] = None


class ReviewCreate(BaseModel):
    rating: int = Field(ge=1, le=5)
    title: str = Field(default="", max_length=80)
    body: str = Field(default="", max_length=1500)


class AdminReviewCreate(ReviewCreate):
    """The admin can add a review by hand (for example one received on WhatsApp)."""
    reviewer_name: str = Field(min_length=2, max_length=60)


class ReviewModerate(BaseModel):
    status: Optional[Literal["approved", "hidden", "pending"]] = None
    admin_reply: Optional[str] = Field(default=None, max_length=600)


class ShopLiveSwitch(BaseModel):
    """The shop's Live / Offline switch — customers see the shop only while live."""
    live: bool


class ShopSettingsUpdate(BaseModel):
    """Business details printed on bills, plus the shipping and COD rules the checkout reads."""
    legal_name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    address: Optional[str] = Field(default=None, max_length=300)
    phone: Optional[str] = Field(default=None, max_length=20)
    email: Optional[str] = Field(default=None, max_length=120)
    gstin: Optional[str] = Field(default=None, max_length=15, description="Leave empty until registered; bills switch to tax invoices when set")
    invoice_prefix: Optional[str] = Field(default=None, min_length=2, max_length=8)
    shipping_fee: Optional[float] = Field(default=None, ge=0, le=5000)
    free_shipping_above: Optional[float] = Field(default=None, ge=0, le=1_000_000)
    cod_enabled: Optional[bool] = None
    cod_fee: Optional[float] = Field(default=None, ge=0, le=1000)
    returns_note: Optional[str] = Field(default=None, max_length=600)
    return_days: Optional[int] = Field(default=None, ge=0, le=365, description="Shop-wide return window; empty = say nothing about returns")
    replace_days: Optional[int] = Field(default=None, ge=0, le=365, description="Shop-wide replacement window")
    cancel_fee: Optional[int] = Field(default=None, ge=0, le=5000, description="Whole rupees kept when a customer cancels a prepaid order before it is packed")
    default_low_stock_threshold: Optional[int] = Field(default=None, ge=0, le=100_000)
    courier_auto_book: Optional[bool] = Field(default=None, description="Book every confirmed order with Delhivery without a click")
    pickup_location_name: Optional[str] = Field(default=None, max_length=100, description="The pickup location exactly as registered in Delhivery (case matters)")
    default_box_length_cm: Optional[float] = Field(default=None, gt=0, le=200)
    default_box_width_cm: Optional[float] = Field(default=None, gt=0, le=200)
    default_box_height_cm: Optional[float] = Field(default=None, gt=0, le=200)
    delivery_states: Optional[list[str]] = Field(default=None, max_length=40, description="States we deliver to; empty = all of India")


class HomeBannerCreate(BaseModel):
    """One slide of the shop home page's banner carousel: a photo the admin uploads and crops to
    the exact shape it is shown at, with optional text over it and an optional button to one
    category. Heading, subheading and the button are each independently optional — a banner
    with none of them is a deliberate, valid choice: a pure offer picture with nothing written
    on it. The button needs a category to go to; a category with no button is pointless, so
    each implies the other."""
    image: str = Field(min_length=1, max_length=500)
    heading: str = Field(default="", max_length=80)
    subheading: str = Field(default="", max_length=140)
    button_label: str = Field(default="", max_length=24)
    category_id: Optional[str] = Field(default=None, max_length=40)
    display_order: int = 0
    is_active: bool = True

    @model_validator(mode="after")
    def _button_needs_category(self):
        if bool(self.button_label.strip()) != bool(self.category_id):
            raise ValueError("A button needs both its label and the category it opens — set both, or neither.")
        return self


class HomeBannerUpdate(BaseModel):
    image: Optional[str] = Field(default=None, min_length=1, max_length=500)
    heading: Optional[str] = Field(default=None, max_length=80)
    subheading: Optional[str] = Field(default=None, max_length=140)
    button_label: Optional[str] = Field(default=None, max_length=24)
    category_id: Optional[str] = Field(default=None, max_length=40)
    clear_category: bool = False
    display_order: Optional[int] = None
    is_active: Optional[bool] = None


class CollectionCreate(BaseModel):
    """A hand-picked group of products (for example "Wash Day Essentials") shown as its own section in the shop."""
    title: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=400)
    image: Optional[str] = Field(default=None, max_length=500)
    product_ids: list[str] = Field(default_factory=list, max_length=40)
    show_on_home: bool = False
    display_order: int = 0
    is_active: bool = True


class CollectionUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=2, max_length=80)
    description: Optional[str] = Field(default=None, max_length=400)
    image: Optional[str] = Field(default=None, max_length=500)
    product_ids: Optional[list[str]] = Field(default=None, max_length=40)
    show_on_home: Optional[bool] = None
    display_order: Optional[int] = None
    is_active: Optional[bool] = None


class ComboItem(BaseModel):
    product_id: str = Field(min_length=1, max_length=40)
    qty: int = Field(default=1, ge=1, le=20)


class ComboCreate(BaseModel):
    """A bundle of products sold together at one price."""
    title: str = Field(min_length=2, max_length=80)
    description: str = Field(default="", max_length=600)
    image: Optional[str] = Field(default=None, max_length=500)
    items: list[ComboItem] = Field(min_length=2, max_length=12)
    price: float = Field(gt=0, le=1_000_000, description="The bundle price; must not be above the items' regular total")
    display_order: int = 0
    is_active: bool = True


class ComboUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=2, max_length=80)
    description: Optional[str] = Field(default=None, max_length=600)
    image: Optional[str] = Field(default=None, max_length=500)
    items: Optional[list[ComboItem]] = Field(default=None, min_length=2, max_length=12)
    price: Optional[float] = Field(default=None, gt=0, le=1_000_000)
    display_order: Optional[int] = None
    is_active: Optional[bool] = None


class CartLine(BaseModel):
    kind: Literal["product", "combo"] = "product"
    id: str = Field(min_length=1, max_length=40)
    qty: int = Field(ge=1, le=10)


class CartSync(BaseModel):
    """Pushed up by a signed-in customer's browser whenever their cart changes, purely so the
    admin's cart-recovery list has something to show — never read back to price anything."""
    items: list[CartLine] = Field(default_factory=list, max_length=30)


_PLAIN = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": "'", "\u201d": "'", "\u2013": "-", "\u2014": "-", "\u2026": "..."})


def courier_text(value: str) -> str:
    """Address text as the courier accepts it. Delhivery rejects & # % ; and backslash, so the usual ones are spelt out
    ("#12" -> "No. 12") rather than refusing what the customer typed. < and > are dropped (they would break the bill)."""
    value = value.translate(_PLAIN)  # a phone keyboard's curly quotes and long dashes
    value = value.replace('"', "'")  # a double quote travels as a backslash, which the courier rejects
    value = re.sub(r"(?i)\bno\.?\s*#", "No. ", value)
    value = value.replace("&", " and ").replace("#", " No. ")
    value = re.sub(r"[%;\\<>]", " ", value)
    return re.sub(r"\s+", " ", value).strip(" ,")


class DeliveryAddress(BaseModel):
    """A shop delivery address in the courier's shape. Separate from the addresses used for wash bookings."""
    name: str = Field(min_length=2, max_length=80)
    phone: str = Field(pattern=r"^[6-9]\d{9}$")
    alt_phone: str = Field(default="", pattern=r"^([6-9]\d{9})?$")
    line1: str = Field(min_length=1, max_length=100, description="House or flat number and building")
    line2: str = Field(min_length=3, max_length=150, description="Road, area or colony")
    landmark: str = Field(default="", max_length=100)
    city: str = Field(min_length=2, max_length=60)
    state: str = Field(min_length=2, max_length=60)
    pincode: str = Field(pattern=r"^[1-9]\d{5}$")
    address_type: Literal["home", "office"] = "home"

    @field_validator("name", "line1", "line2", "landmark", "city", mode="before")
    @classmethod
    def _clean(cls, v):
        return courier_text(v) if isinstance(v, str) else v

    @field_validator("name", "line1", "line2", "landmark", "city")
    @classmethod
    def _english(cls, v: str):
        if any(ord(ch) > 0x24F for ch in v):  # beyond Latin letters: it would print as blank boxes on the label
            raise ValueError("Please type the address in English letters")
        return v


class SavedAddressWrite(DeliveryAddress):
    is_default: bool = False


class QuoteRequest(BaseModel):
    items: list[CartLine] = Field(min_length=1, max_length=30)
    with_coupons: bool = Field(default=False, description="Also list the public coupons with what each would save on this cart")
    state: Optional[str] = None
    pincode: Optional[str] = None
    payment_method: Literal["online", "cod"] = "online"
    coupon_code: Optional[str] = Field(default=None, max_length=30)


class OrderCreate(BaseModel):
    items: list[CartLine] = Field(min_length=1, max_length=30)
    address: DeliveryAddress
    payment_method: Literal["online", "cod"] = "online"
    coupon_code: Optional[str] = Field(default=None, max_length=30)


class CouponCreate(BaseModel):
    """A promo code. Code is case-insensitive and unique; the discount is always worked out on the server."""
    code: str = Field(min_length=3, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    title: str = Field(min_length=2, max_length=60)
    kind: Literal["percent", "flat"]
    value: float = Field(gt=0, le=100_000)
    max_discount: Optional[float] = Field(default=None, gt=0, le=100_000, description="Cap in rupees for a percentage code")
    min_cart_value: float = Field(default=0, ge=0, le=1_000_000)
    scope: Literal["all", "category", "product"] = "all"
    target_ids: list[str] = Field(default_factory=list, max_length=60)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    total_limit: Optional[int] = Field(default=None, ge=1, le=10_000_000, description="How many times the code can be used in all; empty = unlimited")
    per_user_limit: Optional[int] = Field(default=None, ge=1, le=1000, description="How many times one customer can use it; empty = unlimited")
    is_active: bool = True
    is_public: bool = False


class CouponUpdate(BaseModel):
    code: Optional[str] = Field(default=None, min_length=3, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    title: Optional[str] = Field(default=None, min_length=2, max_length=60)
    kind: Optional[Literal["percent", "flat"]] = None
    value: Optional[float] = Field(default=None, gt=0, le=100_000)
    max_discount: Optional[float] = Field(default=None, ge=0, le=100_000)
    min_cart_value: Optional[float] = Field(default=None, ge=0, le=1_000_000)
    scope: Optional[Literal["all", "category", "product"]] = None
    target_ids: Optional[list[str]] = Field(default=None, max_length=60)
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    total_limit: Optional[int] = Field(default=None, ge=0, le=10_000_000, description="0 or empty = unlimited")
    per_user_limit: Optional[int] = Field(default=None, ge=0, le=1000, description="0 or empty = unlimited")
    is_active: Optional[bool] = None
    is_public: Optional[bool] = None


class VerifyShopPayment(BaseModel):
    razorpay_order_id: str = Field(min_length=3, max_length=60)
    razorpay_payment_id: str = Field(min_length=3, max_length=60)
    razorpay_signature: str = Field(min_length=10, max_length=200)


OrderStatus = Literal["packed", "shipped", "delivered", "returned"]


class ShipmentInfo(BaseModel):
    """Who is carrying the parcel and how the customer can follow it. All optional: a hand delivery in Indore has no tracking number."""
    courier: str = Field(default="", max_length=60)
    tracking_no: str = Field(default="", max_length=60)
    tracking_url: str = Field(default="", max_length=300)
    expected_delivery: Optional[date] = None

    @field_validator("courier", "tracking_no", "tracking_url")
    @classmethod
    def _t(cls, v: str):
        return (v or "").strip()

    @field_validator("tracking_url")
    @classmethod
    def _u(cls, v: str):
        if v and not re.match(r"^https?://[^\s]+$", v):
            raise ValueError("The tracking link must start with https://")
        return v


class OrderStatusChange(ShipmentInfo):
    status: OrderStatus
    note: str = Field(default="", max_length=300)
    restock: bool = Field(default=False, description="For a return: put the units back into stock")


class CourierParcel(BaseModel):
    """The box actually being sent; anything left out is worked out from the products."""
    weight_grams: Optional[int] = Field(default=None, gt=0, le=100_000)
    length_cm: Optional[float] = Field(default=None, gt=0, le=300)
    width_cm: Optional[float] = Field(default=None, gt=0, le=300)
    height_cm: Optional[float] = Field(default=None, gt=0, le=300)


class PickupRequest(BaseModel):
    pickup_date: date
    pickup_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    package_count: int = Field(ge=1, le=500)


class OrderHelpCreate(BaseModel):
    topic: Literal["where_is_my_order", "damaged_or_wrong", "return_or_replace", "payment_or_refund", "other"]
    message: str = Field(min_length=5, max_length=600)

    @field_validator("message")
    @classmethod
    def _m(cls, v: str):
        v = v.strip()
        if len(v) < 5:
            raise ValueError("Tell us a little more so we can help")
        return v


class OrderHelpReply(BaseModel):
    message: str = Field(default="", max_length=600)
    resolve: bool = True


class OrderNote(BaseModel):
    """An internal note on an order (courier, tracking number, what the customer said on the phone). Customers never see it."""
    note: str = Field(min_length=1, max_length=500)


class ProductBulk(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=100)
    action: Literal["show", "hide", "delete"]


class OrderCancel(BaseModel):
    reason: str = Field(default="", max_length=300)
    # Admin only, prepaid (online, paid) orders only: whole rupees Blussit keeps; the rest is refunded.
    cancellation_fee: Optional[int] = Field(default=None, ge=0, le=10_000_000)
