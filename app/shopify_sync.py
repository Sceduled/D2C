"""
One-time Shopify historical order sync.

Pulls all past orders via the Shopify Admin REST API and pre-populates
customer profiles so the Strategist has real context on day 1 instead of
treating every customer as a stranger for the first 3-6 months.

Usage (call once at brand onboarding):
    POST /api/{brand_id}/sync/shopify
    {"shop_domain": "brand.myshopify.com", "access_token": "shpat_..."}

Shopify API permissions required on the access token:
    read_orders, read_customers
"""

import httpx

from app.db import upsert_customer_profile, record_customer_purchase
from app.phone import normalise


def sync_shopify_history(shop_domain: str, access_token: str, brand_id: str) -> dict:
    """
    Paginate all Shopify orders and build customer profiles from them.
    Returns a summary dict: orders_processed, customers_touched, errors.
    """
    headers = {
        "X-Shopify-Access-Token": access_token,
        "Content-Type": "application/json",
    }
    # Only fetch fields we actually need — faster, smaller responses
    fields = "id,customer,billing_address,line_items,total_price,created_at"
    url = (
        f"https://{shop_domain}/admin/api/2024-01/orders.json"
        f"?status=any&limit=250&fields={fields}"
    )

    orders_processed = 0
    customers_touched: set[str] = set()
    errors: list[str] = []

    with httpx.Client(timeout=30.0, headers=headers) as client:
        while url:
            try:
                r = client.get(url)
                r.raise_for_status()
            except httpx.HTTPError as exc:
                errors.append(f"HTTP error fetching orders: {exc}")
                break

            for order in r.json().get("orders", []):
                try:
                    phone = _extract_phone(order)
                    if not phone:
                        continue
                    products = _extract_products(order)
                    if not products:
                        continue
                    value = _extract_value(order)

                    upsert_customer_profile(phone, brand_id)
                    record_customer_purchase(phone, brand_id, value, products)
                    customers_touched.add(phone)
                    orders_processed += 1
                except Exception as exc:
                    errors.append(f"Order {order.get('id')}: {exc}")

            url = _next_page_url(r.headers.get("Link", ""))

    return {
        "orders_processed": orders_processed,
        "customers_touched": len(customers_touched),
        "errors": len(errors),
        "error_samples": errors[:5],
    }


def _extract_phone(order: dict) -> str | None:
    customer = order.get("customer") or {}
    raw = (
        customer.get("phone")
        or order.get("billing_address", {}).get("phone")
    )
    return normalise(raw)


def _extract_products(order: dict) -> list[str]:
    return [
        item["title"]
        for item in order.get("line_items", [])
        if item.get("title")
    ]


def _extract_value(order: dict) -> float:
    try:
        return float(order.get("total_price", 0))
    except (ValueError, TypeError):
        return 0.0


def _next_page_url(link_header: str) -> str | None:
    """Parse Shopify's Link header to find the next-page URL."""
    for part in link_header.split(","):
        if 'rel="next"' in part:
            return part.split(";")[0].strip().strip("<>")
    return None
