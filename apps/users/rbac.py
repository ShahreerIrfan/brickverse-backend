"""
Central RBAC Permission Catalog for Kawaii Subete.
Single source of truth used by both backend permission checks and the
admin Role Management / Invite Permission Matrix UI.
"""

PERMISSION_CATALOG = [
    {
        "group": "Dashboard",
        "key": "dashboard",
        "items": [
            {
                "key": "dashboard_overview",
                "label": "Dashboard Overview",
                "actions": [
                    {"code": "dashboard.view", "label": "View"},
                    {"code": "dashboard.view_financials", "label": "View Financials"},
                    {"code": "dashboard.export", "label": "Export"},
                ],
            },
        ],
    },
    {
        "group": "Products & Catalog",
        "key": "products",
        "items": [
            {
                "key": "products_catalog",
                "label": "Products",
                "actions": [
                    {"code": "products.view", "label": "View"},
                    {"code": "products.create", "label": "Create"},
                    {"code": "products.edit", "label": "Edit"},
                    {"code": "products.delete", "label": "Delete"},
                    {"code": "products.bulk_delete", "label": "Bulk Delete"},
                    {"code": "products.toggle_active", "label": "Toggle Active"},
                    {"code": "products.view_trade_price", "label": "View Trade Price"},
                ],
            },
            {
                "key": "product_lots",
                "label": "Product Lots / Batches",
                "actions": [
                    {"code": "product_lots.view", "label": "View"},
                    {"code": "product_lots.create", "label": "Create"},
                    {"code": "product_lots.edit", "label": "Edit"},
                    {"code": "product_lots.delete", "label": "Delete"},
                ],
            },
            {
                "key": "categories",
                "label": "Categories & Taxonomy",
                "actions": [
                    {"code": "categories.view", "label": "View"},
                    {"code": "categories.create", "label": "Create"},
                    {"code": "categories.edit", "label": "Edit"},
                    {"code": "categories.delete", "label": "Delete"},
                ],
            },
        ],
    },
    {
        "group": "Orders",
        "key": "orders",
        "items": [
            {
                "key": "online_orders",
                "label": "Online Orders",
                "actions": [
                    {"code": "orders.view", "label": "View"},
                    {"code": "orders.edit", "label": "Edit"},
                    {"code": "orders.update_status", "label": "Update Status"},
                    {"code": "orders.delete", "label": "Delete"},
                    {"code": "orders.print_invoice", "label": "Print Invoice"},
                ],
            },
            {
                "key": "custom_orders",
                "label": "Custom Orders",
                "actions": [
                    {"code": "orders.create_custom", "label": "Create"},
                ],
            },
        ],
    },
    {
        "group": "Appearance",
        "key": "appearance",
        "items": [
            {
                "key": "mega_menu",
                "label": "Mega Menu",
                "actions": [
                    {"code": "appearance.mega_menu.view", "label": "View"},
                    {"code": "appearance.mega_menu.edit", "label": "Edit"},
                ],
            },
            {
                "key": "homepage_sections",
                "label": "Homepage Sections",
                "actions": [
                    {"code": "appearance.sections.view", "label": "View"},
                    {"code": "appearance.sections.edit", "label": "Edit"},
                ],
            },
            {
                "key": "hero_slides",
                "label": "Hero Slides",
                "actions": [
                    {"code": "appearance.hero_slides.view", "label": "View"},
                    {"code": "appearance.hero_slides.create", "label": "Create"},
                    {"code": "appearance.hero_slides.edit", "label": "Edit"},
                    {"code": "appearance.hero_slides.delete", "label": "Delete"},
                ],
            },
            {
                "key": "promo_banners",
                "label": "Promo Banners",
                "actions": [
                    {"code": "appearance.promo_banners.view", "label": "View"},
                    {"code": "appearance.promo_banners.create", "label": "Create"},
                    {"code": "appearance.promo_banners.edit", "label": "Edit"},
                    {"code": "appearance.promo_banners.delete", "label": "Delete"},
                ],
            },
        ],
    },
    {
        "group": "Blog",
        "key": "blog",
        "items": [
            {
                "key": "blog_posts",
                "label": "Blog Posts",
                "actions": [
                    {"code": "blog.view", "label": "View"},
                    {"code": "blog.create", "label": "Create"},
                    {"code": "blog.edit", "label": "Edit"},
                    {"code": "blog.delete", "label": "Delete"},
                    {"code": "blog.upload_media", "label": "Upload Media"},
                ],
            },
            {
                "key": "blog_taxonomy",
                "label": "Blog Categories & Tags",
                "actions": [
                    {"code": "blog_taxonomy.view", "label": "View"},
                    {"code": "blog_taxonomy.create", "label": "Create"},
                    {"code": "blog_taxonomy.edit", "label": "Edit"},
                    {"code": "blog_taxonomy.delete", "label": "Delete"},
                ],
            },
        ],
    },
    {
        "group": "Marketing",
        "key": "marketing",
        "items": [
            {
                "key": "coupons",
                "label": "Coupons & Discounts",
                "actions": [
                    {"code": "coupons.view", "label": "View"},
                    {"code": "coupons.create", "label": "Create"},
                    {"code": "coupons.edit", "label": "Edit"},
                    {"code": "coupons.delete", "label": "Delete"},
                    {"code": "coupons.toggle_active", "label": "Toggle Active"},
                ],
            },
        ],
    },
    {
        "group": "Users & Roles",
        "key": "users_roles",
        "items": [
            {
                "key": "users",
                "label": "Users",
                "actions": [
                    {"code": "users.view", "label": "View"},
                    {"code": "users.create", "label": "Create"},
                    {"code": "users.edit", "label": "Edit"},
                    {"code": "users.delete", "label": "Delete"},
                ],
            },
            {
                "key": "roles",
                "label": "Role Management",
                "actions": [
                    {"code": "roles.view", "label": "View"},
                    {"code": "roles.create", "label": "Create"},
                    {"code": "roles.edit", "label": "Edit"},
                    {"code": "roles.delete", "label": "Delete"},
                    {"code": "roles.invite", "label": "Create Invite Link"},
                ],
            },
        ],
    },
    {
        "group": "Partner Stores",
        "key": "stores",
        "items": [
            {
                "key": "partner_stores",
                "label": "Partner Stores",
                "actions": [
                    {"code": "stores.view", "label": "View"},
                    {"code": "stores.create", "label": "Create"},
                    {"code": "stores.edit", "label": "Edit"},
                    {"code": "stores.delete", "label": "Delete"},
                ],
            },
            {
                "key": "store_operations",
                "label": "Store Stock & Settlements",
                "actions": [
                    {"code": "stores.add_product", "label": "Add Product"},
                    {"code": "stores.record_sale", "label": "Record Sale"},
                    {"code": "stores.record_return", "label": "Record Return"},
                    {"code": "stores.payments", "label": "Payments"},
                    {"code": "stores.settlement", "label": "Settlement"},
                ],
            },
        ],
    },
    {
        "group": "Expenses",
        "key": "expenses",
        "items": [
            {
                "key": "store_expenses",
                "label": "Store Expenses",
                "actions": [
                    {"code": "expenses.view", "label": "View"},
                    {"code": "expenses.create", "label": "Create"},
                    {"code": "expenses.edit", "label": "Edit"},
                    {"code": "expenses.delete", "label": "Delete"},
                ],
            },
        ],
    },
    {
        "group": "Events",
        "key": "events",
        "items": [
            {
                "key": "event_list",
                "label": "Event List & Overview",
                "actions": [
                    {"code": "events.view", "label": "View"},
                    {"code": "events.create", "label": "Create"},
                ],
            },
            {
                "key": "event_operations",
                "label": "Event Products, Orders & Expenses",
                "actions": [
                    {"code": "events.manage_products", "label": "Manage Products"},
                    {"code": "events.return_stock", "label": "Return Stock"},
                    {"code": "events.view_orders", "label": "View Orders"},
                    {"code": "events.create_order", "label": "Create Order"},
                    {"code": "events.cancel_order", "label": "Cancel Order"},
                    {"code": "events.view_expenses", "label": "View Expenses"},
                    {"code": "events.manage_expenses", "label": "Manage Expenses"},
                ],
            },
        ],
    },
    {
        "group": "System",
        "key": "system",
        "items": [
            {
                "key": "logs",
                "label": "System Logs",
                "actions": [
                    {"code": "logs.view", "label": "View"},
                    {"code": "logs.manage", "label": "Clear / Manage"},
                ],
            },
        ],
    },
]


ALL_PERMISSION_CODES = {
    action["code"]
    for group in PERMISSION_CATALOG
    for item in group["items"]
    for action in item["actions"]
}


def sanitize_permissions(perms) -> list[str]:
    """Filter permission codes against ALL_PERMISSION_CODES while preserving order."""
    if not isinstance(perms, (list, tuple, set)):
        return []
    seen = set()
    cleaned = []
    for p in perms:
        code = str(p).strip()
        if code in ALL_PERMISSION_CODES and code not in seen:
            seen.add(code)
            cleaned.append(code)
    return cleaned
