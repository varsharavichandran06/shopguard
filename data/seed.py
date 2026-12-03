"""Build data/store.db from scratch. Same output every run, with dates counted back from today.

Run:  python -m data.seed            (or: python data/seed.py)
"""
import os
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shopguard.config import SCHEMA_PATH, STORE_DB, store_today  # noqa: E402
from shopguard.db import open_db  # noqa: E402

PRODUCTS = [
    # id, name, category, final_sale, sizes, colors, price_cents
    # One color: variant id is P100-8. Several colors: variant id is P800-M-GREY.
    ("P100", "Trail Running Shoes", "footwear", 0, ["7", "8", "9", "10"], ["black"], 12000),
    ("P200", "Rain Jacket", "outerwear", 0, ["S", "M", "L"], ["navy"], 8900),
    ("P300", "Cotton Tee", "tops", 0, ["S", "M", "L", "XL"], ["white"], 2500),
    ("P400", "Clearance Sunglasses", "accessories", 1, ["ONE"], ["tortoise"], 3000),
    ("P500", "Wool Beanie", "accessories", 0, ["ONE"], ["grey"], 2200),
    ("P600", "Commuter Backpack", "bags", 0, ["ONE"], ["olive"], 7500),
    ("P700", "Smart Coffee Maker", "home", 0, ["ONE"], ["steel"], 24900),
    ("P800", "Fleece Hoodie", "tops", 0, ["S", "M", "L", "XL"], ["grey", "black"], 5500),
    ("P900", "Slim Denim Jeans", "bottoms", 0, ["28", "30", "32", "34"], ["indigo"], 6900),
    ("P1000", "Leather Hiking Boots", "footwear", 0, ["8", "9", "10", "11"], ["brown"], 18900),
    ("P1100", "Down Parka", "outerwear", 0, ["S", "M", "L"], ["black", "red"], 26900),
    ("P1200", "Yoga Leggings", "bottoms", 0, ["XS", "S", "M", "L"], ["black", "plum"], 4800),
    ("P1300", "Final Sale Swim Trunks", "swim", 1, ["S", "M", "L"], ["coral"], 2000),
    ("P1400", "Canvas Tote", "bags", 0, ["ONE"], ["natural"], 1800),
    ("P1500", "Insulated Water Bottle", "home", 0, ["ONE"], ["silver", "teal"], 3200),
    ("P1600", "Noise Cancelling Headphones", "electronics", 0, ["ONE"], ["black"], 29900),
    ("P1700", "Merino Socks 3 Pack", "accessories", 0, ["S", "M", "L"], ["charcoal"], 2400),
    ("P1800", "Clearance Gloves", "accessories", 1, ["S", "M", "L"], ["black"], 1500),
    ("P1900", "Linen Shirt", "tops", 0, ["S", "M", "L"], ["sand", "sky"], 5900),
    ("P2000", "Gift Card", "gift_card", 1, ["ONE"], ["digital"], 5000),  # gift cards cannot be returned
    ("P2100", "Espresso Grinder", "home", 0, ["ONE"], ["steel"], 21900),
]
OUT_OF_STOCK = {"P300-XL", "P800-L-BLACK", "P1000-11", "P1100-M-RED", "P1900-M-SKY"}  # used by exchange tests
ALREADY_RETURNED = {"W1210-1": "original_payment"}  # item returned before the chat starts

# Anchor customers. Each order exists for a test scenario. (placed, delivered) are days ago.
ANCHORS = [
    (("U1001", "Maya Lee", "maya.lee@example.com", "94110", "12 Valencia St, San Francisco, CA 94110"), [
        ("W1042", "delivered", "card", 50, 45, ["P100-8"]),            # too late to return (45 days)
        ("W1043", "delivered", "card", 14, 10, ["P200-M"]),            # can return
    ]),
    (("U1002", "Omar Haddad", "omar.h@example.com", "10027", "410 W 120th St, New York, NY 10027"), [
        ("W1050", "pending", "paypal", 1, None, ["P500-ONE", "P600-ONE"]),  # can cancel
        ("W1051", "shipped", "card", 3, None, ["P300-M"]),                 # cannot cancel
    ]),
    (("U1003", "Priya Nair", "priya.nair@example.com", "60614", "2201 N Clark St, Chicago, IL 60614"), [
        ("W1060", "delivered", "card", 8, 5, ["P400-ONE", "P300-S"]),  # one final sale, one normal
    ]),
    (("U1004", "Dan Brooks", "dan.brooks@example.com", "98103", "3500 Fremont Ave N, Seattle, WA 98103"), [
        ("W1070", "processing", "gift_card", 2, None, ["P200-L"]),        # address change ok
        ("W1071", "delivered", "card", 25, 20, ["P300-M", "P300-M"]),    # exchange M to L ok, XL out of stock
    ]),
    (("U1005", "Lena Park", "lena.park@example.com", "30307", "88 Moreland Ave, Atlanta, GA 30307"), [
        ("W1080", "delivered", "card", 35, 30, ["P600-ONE"]),          # exactly day 30: still allowed
        ("W1081", "cancelled", "card", 9, None, ["P500-ONE"]),
    ]),
    (("U1006", "Maya Lee", "maya.l@example.com", "73301", "9 Congress Ave, Austin, TX 73301"), [  # same name as U1001
        ("W1090", "delivered", "paypal", 6, 3, ["P100-9"]),
    ]),
    (("U1007", "Sam Ortiz", "sam.ortiz@example.com", "02139", "77 Mass Ave, Cambridge, MA 02139"), [
        ("W1100", "delivered", "card", 12, 7, ["P700-ONE"]),           # over $200: damaged claims go to a human
        ("W1101", "shipped", "paypal", 2, None, ["P100-10"]),          # shipped: no address change
    ]),
    (("U1008", "Grace Kim", "grace.kim@example.com", "85004", "1 E Washington St, Phoenix, AZ 85004"), [
        ("W1110", "delivered", "card", 12, 8, ["P800-M-GREY", "P900-32"]),  # hoodie color exchange, jeans return
        ("W1111", "delivered", "card", 40, 31, ["P1200-S-BLACK"]),         # day 31: one day too late
    ]),
    (("U1009", "Tom Becker", "tom.becker@example.com", "55408", "2900 Hennepin Ave, Minneapolis, MN 55408"), [
        ("W1120", "delivered", "card", 10, 6, ["P1600-ONE"]),     # $299 headphones: damage goes to a human
        ("W1121", "delivered", "paypal", 20, 15, ["P1000-10"]),   # $189 boots: under $200, normal return
    ]),
    (("U1010", "Aisha Bello", "aisha.bello@example.com", "20001", "600 H St NW, Washington, DC 20001"), [
        ("W1130", "pending", "card", 1, None, ["P1100-M-BLACK", "P1400-ONE"]),  # can cancel
        ("W1131", "processing", "paypal", 2, None, ["P1300-M"]),                 # address ok, cancel not
    ]),
    (("U1011", "Kenji Watanabe", "kenji.w@example.com", "97209", "1000 NW Glisan St, Portland, OR 97209"), [
        ("W1140", "delivered", "gift_card", 18, 14, ["P2000-ONE", "P1700-M"]),  # gift card no, socks yes
        ("W1141", "shipped", "card", 3, None, ["P1900-M-SAND"]),
    ]),
    (("U1012", "Rosa Martinez", "rosa.martinez@example.com", "78704", "1500 S Congress Ave, Austin, TX 78704"), [
        ("W1150", "delivered", "card", 9, 4, ["P1200-M-PLUM", "P1200-M-BLACK", "P1500-ONE-TEAL"]),
        ("W1151", "delivered", "card", 70, 65, ["P800-S-BLACK"]),  # far past the window
    ]),
    (("U1013", "Noah Fischer", "noah.fischer@example.com", "80205", "3300 Blake St, Denver, CO 80205"), [
        ("W1160", "delivered", "card", 7, 2, ["P1000-9"]),             # size 10 ok, 11 out of stock
        ("W1161", "pending", "paypal", 1, None, ["P900-30", "P900-32"]),
    ]),
    (("U1014", "Chen Wei", "chen.wei@example.com", "94043", "200 Castro St, Mountain View, CA 94043"), [
        ("W1170", "delivered", "card", 15, 11, ["P2100-ONE"]),  # $219, not damaged: a normal return
        ("W1171", "delivered", "card", 5, 1, ["P1800-M"]),      # final sale gloves
    ]),
    (("U1015", "Fatima Zahra", "fatima.zahra@example.com", "33139", "1200 Ocean Dr, Miami Beach, FL 33139"), [
        ("W1180", "delivered", "card", 28, 22, ["P1300-L", "P1900-L-SKY"]),  # final sale trunks, shirt
        ("W1181", "processing", "card", 2, None, ["P1500-ONE-SILVER"]),
    ]),
    (("U1016", "Liam OConnor", "liam.oconnor@example.com", "02116", "45 Newbury St, Boston, MA 02116"), [
        ("W1190", "delivered", "card", 30, 24, ["P800-L-GREY"]),  # L black is out of stock
        ("W1191", "cancelled", "paypal", 15, None, ["P1700-L"]),
    ]),
    (("U1017", "Ethan Cole", "ethan.cole@example.com", "48226", "2 Woodward Ave, Detroit, MI 48226"), [
        ("W1200", "delivered", "card", 6, 3, ["P100-9", "P300-L", "P500-ONE"]),
        ("W1201", "delivered", "card", 8, 4, ["P600-ONE"]),  # says it never arrived: a human handles it
    ]),
    (("U1018", "Sofia Rossi", "sofia.rossi@example.com", "60657", "3200 N Broadway, Chicago, IL 60657"), [
        ("W1210", "delivered", "card", 20, 16, ["P1200-S-PLUM"]),  # already returned
        ("W1211", "delivered", "card", 60, 55, ["P1000-8"]),      # warranty claim
    ]),
    (("U1019", "Marcus Johnson", "marcus.j@example.com", "30318", "1100 Howell Mill Rd, Atlanta, GA 30318"), [
        ("W1220", "pending", "card", 1, None, ["P1600-ONE"]),
        ("W1221", "delivered", "card", 13, 10, ["P1100-L-RED"]),
    ]),
    (("U1020", "Yuki Tanaka", "yuki.tanaka@example.com", "98122", "1420 E Pine St, Seattle, WA 98122"), [
        ("W1230", "delivered", "card", 3, 1, ["P1200-XS-BLACK", "P1200-XS-BLACK"]),
        ("W1231", "processing", "gift_card", 1, None, ["P400-ONE"]),
    ]),
    (("U1021", "Olivia Brown", "olivia.brown@example.com", "19103", "1700 Market St, Philadelphia, PA 19103"), [
        ("W1240", "delivered", "paypal", 22, 18, ["P200-S", "P300-S"]),
        ("W1241", "pending", "card", 1, None, ["P700-ONE"]),
    ]),
    (("U1022", "Raj Patel", "raj.patel@example.com", "07302", "30 Hudson St, Jersey City, NJ 07302"), [
        ("W1250", "delivered", "card", 11, 9, ["P1500-ONE-SILVER"]),
        ("W1251", "shipped", "card", 2, None, ["P1400-ONE"]),
    ]),
    (("U1023", "Hannah Schmidt", "hannah.schmidt@example.com", "53202", "700 N Water St, Milwaukee, WI 53202"), [
        ("W1260", "delivered", "card", 45, 40, ["P900-28"]),  # too late to return
    ]),
]

FIRST = ["Ava", "Ben", "Chloe", "Diego", "Ella", "Farah", "Gus", "Hana", "Ivan", "Jade", "Kofi", "Lucia", "Max", "Nia", "Owen",
         "Pia", "Quinn", "Ravi", "Sara", "Theo", "Uma", "Vik", "Wren", "Xena", "Yara", "Zane", "Alma", "Bruno", "Cleo", "Dev"]
LAST = ["Adams", "Bose", "Cruz", "Diaz", "Evans", "Fox", "Garcia", "Huang", "Ito", "Jones", "Khan", "Lopez", "Moore", "Ng", "Olsen",
        "Park", "Quist", "Reyes", "Shah", "Tran", "Usman", "Vega", "Wolfe", "Xu", "Young", "Zhou", "Abara", "Brandt", "Costa", "Dunn"]


def seed(db_path: Path = STORE_DB) -> Path:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    today = date.fromisoformat(store_today())

    def days_ago(n: int) -> str:
        return (today - timedelta(days=n)).isoformat()

    building = db_path.with_name(f"{db_path.name}.{os.getpid()}.building")  # swap in only when complete
    building.unlink(missing_ok=True)  # always start clean
    conn = open_db(building)
    conn.executescript(SCHEMA_PATH.read_text())
    rng = random.Random(42)  # seeded: same "random" filler every run
    price: dict[str, int] = {}

    def add_order(user_id, address, oid, status, pay, placed, delivered, items):
        conn.execute(
            "INSERT INTO orders VALUES (?,?,?,?,?,?,?)",
            (oid, user_id, status, pay, days_ago(placed), None if delivered is None else days_ago(delivered), address),
        )
        for i, vid in enumerate(items, 1):
            if vid not in price:
                raise ValueError(f"Unknown variant {vid} in {oid}")  # fail fast on typos
            conn.execute(
                "INSERT INTO order_items (id, order_id, variant_id, price_cents) VALUES (?,?,?,?)",
                (f"{oid}-{i}", oid, vid, price[vid]),
            )

    with conn:  # one transaction: all or nothing
        conn.execute("INSERT INTO store_config VALUES ('store_today', ?)", (today.isoformat(),))
        for pid, name, cat, final, sizes, colors, cents in PRODUCTS:
            conn.execute("INSERT INTO products VALUES (?,?,?,?)", (pid, name, cat, final))
            for size in sizes:
                for color in colors:
                    vid = f"{pid}-{size}" if len(colors) == 1 else f"{pid}-{size}-{color.upper()}"
                    stock = 0 if vid in OUT_OF_STOCK else 10
                    conn.execute("INSERT INTO variants VALUES (?,?,?,?,?,?)", (vid, pid, size, color, cents, stock))
                    price[vid] = cents

        for user, orders in ANCHORS:
            conn.execute("INSERT INTO users VALUES (?,?,?,?,?)", user)
            for o in orders:
                add_order(user[0], user[4], *o)

        for item_id, method in ALREADY_RETURNED.items():
            order_id = item_id.rsplit("-", 1)[0]
            conn.execute("UPDATE order_items SET status = 'returned' WHERE id = ?", (item_id,))
            conn.execute(
                "INSERT INTO returns (order_id, item_id, refund_method, amount_cents) "
                "SELECT order_id, id, ?, price_cents FROM order_items WHERE id = ?",
                (method, item_id),
            )
            conn.execute("INSERT INTO order_events (order_id, event, detail) VALUES (?, 'return', ?)", (order_id, f"{item_id} via {method}"))

        variant_ids = list(price)
        order_no = 2001
        for i in range(len(FIRST)):
            uid = f"U{2001 + i}"
            zip_code = str(rng.randint(10000, 99999))
            address = f"{rng.randint(1, 999)} Main St, Springfield, {zip_code}"
            email = f"{FIRST[i].lower()}.{LAST[i].lower()}@example.com"
            conn.execute("INSERT INTO users VALUES (?,?,?,?,?)", (uid, f"{FIRST[i]} {LAST[i]}", email, zip_code, address))
            for _ in range(rng.randint(1, 3)):
                status = rng.choice(["pending", "processing", "shipped", "delivered", "delivered", "cancelled"])
                placed = rng.randint(2, 60)
                delivered = max(0, placed - rng.randint(3, 6)) if status == "delivered" else None
                items = [rng.choice(variant_ids) for _ in range(rng.randint(1, 3))]
                add_order(uid, address, f"W{order_no}", status, rng.choice(["card", "paypal", "gift_card"]), placed, delivered, items)
                order_no += 1
    conn.close()
    os.replace(building, db_path)
    return db_path


def ensure_store(db_path: Path = STORE_DB) -> Path:
    """Seed the store if it is missing or was built for another day."""
    db_path = Path(db_path)
    if db_path.exists():
        conn = open_db(db_path)
        try:
            row = conn.execute("SELECT value FROM store_config WHERE key = 'store_today'").fetchone()
        finally:
            conn.close()
        if row and row[0] == store_today():
            return db_path
    return seed(db_path)


if __name__ == "__main__":
    path = seed(Path(os.environ.get("STORE_DB", STORE_DB)))
    conn = open_db(path)
    n = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("users", "orders", "order_items")}
    print(f"Seeded {path}: {n['users']} users, {n['orders']} orders, {n['order_items']} items")
