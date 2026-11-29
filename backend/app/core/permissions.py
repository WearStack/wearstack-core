"""Permission catalogue and default role templates. Codes are `resource:action`."""

PERMISSIONS: dict[str, str] = {
    "store:read": "View stores",
    "store:write": "Create and edit stores",
    "user:read": "View users",
    "user:write": "Create and edit users",
    "role:read": "View roles",
    "role:write": "Create and edit roles",
    "audit:read": "View audit log",
    "product:read": "View products and variants",
    "product:write": "Create and edit products and variants",
    "inventory:read": "View stock and movements",
    "inventory:adjust": "Adjust stock manually",
    "purchase:read": "View purchases and suppliers",
    "purchase:write": "Record purchases and suppliers",
    "sale:create": "Create sales at the POS",
    "sale:read": "View sales and invoices",
    "sale:discount": "Apply discounts above the standard limit",
    "return:create": "Process returns and exchanges",
    "return:override": "Accept returns after the return window has passed",
    "customer:read": "View customers",
    "customer:write": "Create and edit customers",
    "loyalty:manage": "Adjust customers' loyalty points by hand",
    "report:read": "View reports",
    "campaign:read": "View marketing campaigns",
    "campaign:write": "Create marketing campaigns and mark messages as sent",
    "expense:read": "View expenses and the profit and loss report",
    "expense:write": "Record and void expenses",
    "register:manage": "Open and close the cash register",
    "sync:resolve": "Resolve offline sync conflicts and see all devices' sales",
}

_ALL = set(PERMISSIONS)

DEFAULT_ROLES: dict[str, set[str]] = {
    "Owner": _ALL,
    # Expenses (rent, salaries) are sensitive: an Owner grants them to a manager deliberately.
    "Manager": _ALL
    - {"user:write", "role:write", "store:write", "audit:read", "expense:read", "expense:write"},
    "Cashier": {
        "product:read",
        "inventory:read",
        "sale:create",
        "sale:read",
        "return:create",
        "customer:read",
        "customer:write",
        "register:manage",
    },
}

OWNER_ROLE = "Owner"
