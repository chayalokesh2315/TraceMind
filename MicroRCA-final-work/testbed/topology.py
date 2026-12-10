"""Demo topologies: service -> services it calls. Select with the TESTBED_TOPOLOGY environment variable (shop | mesh)."""
import os

TOPOLOGIES = {
    "shop": {  # 9 services, a tree
        "frontend": ["catalog", "cart", "checkout"],
        "catalog": ["catalogdb"], "cart": ["cartdb"], "checkout": ["payment", "shipping", "email"],
        "payment": [], "shipping": [], "email": [], "cartdb": [], "catalogdb": [],
    },
    "mesh": {  # 14 services, depth 4, shared dependencies (cache, userdb), not a tree
        "gateway": ["auth", "search", "orders", "recs"],
        "auth": ["userdb"], "search": ["index", "cache"], "orders": ["inventory", "payments", "notify"],
        "recs": ["profile", "cache"], "payments": ["fraud", "ledger"], "profile": ["userdb"],
        "userdb": [], "index": [], "cache": [], "inventory": [], "notify": [], "fraud": [], "ledger": [],
    },
}
NAME = os.environ.get("TESTBED_TOPOLOGY", "shop")
if NAME not in TOPOLOGIES:
    raise SystemExit(f"TESTBED_TOPOLOGY must be one of {list(TOPOLOGIES)}")
TOPOLOGY = TOPOLOGIES[NAME]
NAMES = list(TOPOLOGY)
ENTRY = NAMES[0]  # the service that receives the load
BASE_PORT = 18080
PORTS = {n: BASE_PORT + i for i, n in enumerate(NAMES)}
