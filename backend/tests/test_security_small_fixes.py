"""Small security hardening: password rehash policy, sort-field validation, escaped payment page, CORS allow-list."""
import pytest

from app.core.security import hash_password, needs_rehash, pwd_context


def test_current_hash_is_not_rehashed_but_a_weaker_one_is():
    current = hash_password("S3cret-pass!")
    assert not needs_rehash(current)
    weak = pwd_context.using(bcrypt__rounds=6).hash("S3cret-pass!")
    assert needs_rehash(weak)
    assert not needs_rehash(None) and not needs_rehash("not-a-hash")


def test_sort_field_must_be_a_plain_field_name():
    from app.core.dependencies import PaginationParams
    from app.core.exceptions import ValidationException

    PaginationParams(page=1, page_size=20, search=None, sort_by="created_at", sort_order=-1)
    PaginationParams(page=1, page_size=20, search=None, sort_by="location.city", sort_order=1)
    for bad in ("$where", "a.$[x]", "", "a b", "x" * 80):
        with pytest.raises(ValidationException):
            PaginationParams(page=1, page_size=20, search=None, sort_by=bad, sort_order=1)


def test_pagination_refuses_a_scan_deep_skip():
    from app.core.dependencies import PaginationParams
    from app.core.exceptions import ValidationException

    PaginationParams(page=2000, page_size=100, search=None, sort_by="created_at", sort_order=-1)  # 200,000 rows: allowed
    with pytest.raises(ValidationException):
        PaginationParams(page=2001, page_size=100, search=None, sort_by="created_at", sort_order=-1)


def test_payment_result_page_escapes_text_but_keeps_the_pixel():
    from app.routes.v1.payment_routes import _render_result

    html = _render_result(pixel="<script>fbq('x')</script>", icon="⚠️", title="<b>t</b>", detail='"><img src=x onerror=alert(1)>')
    assert "<script>fbq('x')</script>" in html
    assert "<img src=x" not in html and "&lt;img src=x" in html and "&lt;b&gt;t&lt;/b&gt;" in html


def test_cors_lists_are_explicit():
    from app.main import app

    cors = next(m for m in app.user_middleware if m.cls.__name__ == "CORSMiddleware")
    assert "*" not in cors.kwargs["allow_methods"] and "*" not in cors.kwargs["allow_headers"]
    assert {"Authorization", "Content-Type", "X-Device-Id", "Idempotency-Key"} <= set(cors.kwargs["allow_headers"])
