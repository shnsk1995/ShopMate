"""Generate the outdoor-gear seed catalog (50 products) and policy documents.
Copy this script and edit the tables to make your own theme."""
import json
from pathlib import Path

out = Path(__file__).resolve().parent.parent / "data" / "themes" / "outdoor"
(out / "policies").mkdir(parents=True, exist_ok=True)

SHOE_SIZES = ["7", "8", "9", "10", "11", "12"]
APPAREL = ["S", "M", "L", "XL"]

# (brand, name, category, price, waterproof, sizes, desc)
rows = [
    ("Merrell", "Moab 3 Waterproof Hiking Boot", "boots", 89.99, True, SHOE_SIZES, "Classic mid-height waterproof hiking boot with Vibram sole."),
    ("Merrell", "Moab Speed Mid GTX", "boots", 99.95, True, SHOE_SIZES, "Lightweight Gore-Tex mid boot for fast day hikes."),
    ("Merrell", "Moab 3 Low Hiking Shoe", "shoes", 79.99, False, SHOE_SIZES, "Breathable low-cut hiker for dry trails."),
    ("Salomon", "X Ultra 4 Mid GTX", "boots", 149.95, True, SHOE_SIZES, "Stable waterproof boot with Contagrip traction."),
    ("Salomon", "Speedcross 6", "shoes", 130.00, False, SHOE_SIZES, "Aggressive-lug trail running shoe."),
    ("Columbia", "Newton Ridge Plus II Waterproof", "boots", 74.99, True, SHOE_SIZES, "Budget waterproof leather-and-mesh hiker."),
    ("Columbia", "Redmond III Waterproof", "boots", 69.99, True, SHOE_SIZES, "Entry-level waterproof boot for casual hikes."),
    ("Keen", "Targhee III Waterproof Mid", "boots", 159.95, True, SHOE_SIZES, "Wide toe box, waterproof leather boot."),
    ("Keen", "Newport H2 Sandal", "shoes", 109.95, True, SHOE_SIZES, "Closed-toe water sandal."),
    ("Oboz", "Sawtooth X Low", "shoes", 134.95, False, SHOE_SIZES, "Cushioned low-cut trail shoe."),
    ("Oboz", "Bridger Mid Waterproof", "boots", 179.95, True, SHOE_SIZES, "Durable backpacking boot."),
    ("Hoka", "Anacapa 2 Mid GTX", "boots", 185.00, True, SHOE_SIZES, "Cushioned, lightweight waterproof hiker."),
    ("Teva", "Hurricane XLT2", "shoes", 59.95, True, SHOE_SIZES, "Classic river sandal."),
    ("Timberland", "White Ledge Mid Waterproof", "boots", 94.99, True, SHOE_SIZES, "Rugged all-day waterproof boot."),
    ("Danner", "Mountain 600", "boots", 239.95, True, SHOE_SIZES, "Heritage leather boot, resolable."),
    ("Patagonia", "Torrentshell 3L Jacket", "jackets", 179.00, True, APPAREL, "Recycled 3-layer waterproof rain jacket."),
    ("Patagonia", "Nano Puff Jacket", "jackets", 239.00, False, APPAREL, "Warm, packable synthetic insulation."),
    ("The North Face", "Venture 2 Jacket", "jackets", 99.00, True, APPAREL, "Packable waterproof shell."),
    ("The North Face", "ThermoBall Eco Jacket", "jackets", 220.00, False, APPAREL, "Lightweight insulated jacket."),
    ("Columbia", "Watertight II Jacket", "jackets", 84.99, True, APPAREL, "Fully seam-sealed rain jacket."),
    ("Arc'teryx", "Beta LT Jacket", "jackets", 450.00, True, APPAREL, "Premium Gore-Tex shell."),
    ("REI Co-op", "Rainier Rain Jacket", "jackets", 89.95, True, APPAREL, "Dependable everyday rain shell."),
    ("Smartwool", "Classic Hike Crew Socks", "socks", 24.00, False, APPAREL, "Merino hiking socks, medium cushion."),
    ("Darn Tough", "Hiker Boot Sock Full Cushion", "socks", 26.00, False, APPAREL, "Lifetime-guaranteed merino socks."),
    ("Icebreaker", "Merino 150 Base Layer", "base-layers", 90.00, False, APPAREL, "Lightweight merino base layer."),
    ("Osprey", "Talon 22 Daypack", "packs", 130.00, False, ["One size"], "22L daypack with ventilated back panel."),
    ("Osprey", "Atmos AG 65 Backpack", "packs", 300.00, False, ["One size"], "65L backpacking pack, Anti-Gravity suspension."),
    ("Deuter", "Futura 24", "packs", 140.00, False, ["One size"], "24L day hiking pack."),
    ("Gregory", "Baltoro 75", "packs", 360.00, False, ["One size"], "75L expedition-capable pack."),
    ("Osprey", "Daylite Plus Waterproof Pack", "packs", 75.00, True, ["One size"], "20L daypack with rain cover."),
    ("REI Co-op", "Half Dome 2 Plus Tent", "tents", 229.00, True, ["2-person"], "Roomy 3-season 2-person tent."),
    ("Big Agnes", "Copper Spur HV UL2", "tents", 449.95, True, ["2-person"], "Ultralight backpacking tent."),
    ("MSR", "Hubba Hubba NX 2", "tents", 449.95, True, ["2-person"], "Freestanding backpacking tent."),
    ("Coleman", "Sundome 4-Person Tent", "tents", 119.99, True, ["4-person"], "Easy-setup family tent."),
    ("Marmot", "Trestles 15 Sleeping Bag", "sleeping-bags", 129.00, False, ["Regular"], "Synthetic 3-season bag rated to 15F."),
    ("Nemo", "Disco 15 Down Bag", "sleeping-bags", 319.95, False, ["Regular"], "Spoon-shaped down bag."),
    ("Therm-a-Rest", "NeoAir XLite NXT", "sleeping-pads", 199.95, False, ["Regular"], "Ultralight inflatable pad."),
    ("Sea to Summit", "Comfort Light Insulated Mat", "sleeping-pads", 169.95, False, ["Regular"], "Comfortable insulated pad."),
    ("Black Diamond", "Spot 400 Headlamp", "lighting", 49.95, True, ["One size"], "400-lumen waterproof headlamp."),
    ("Petzl", "Actik Core Headlamp", "lighting", 79.95, False, ["One size"], "Rechargeable 600-lumen headlamp."),
    ("Jetboil", "Flash Cooking System", "stoves", 119.95, False, ["One size"], "Fast-boil integrated stove."),
    ("MSR", "PocketRocket 2", "stoves", 49.95, False, ["One size"], "Compact canister stove."),
    ("Katadyn", "BeFree 1.0L Water Filter", "water", 44.95, False, ["One size"], "Collapsible filter bottle."),
    ("Hydro Flask", "32 oz Wide Mouth Bottle", "water", 44.95, False, ["One size"], "Insulated stainless bottle."),
    ("Garmin", "Instinct 2 Solar Watch", "electronics", 349.99, True, ["One size"], "Rugged solar GPS watch."),
    ("Black Diamond", "Trail Trekking Poles", "poles", 109.95, False, ["One size"], "Folding aluminum trekking poles."),
    ("Leki", "Makalu Lite Poles", "poles", 99.95, False, ["One size"], "Lightweight adjustable poles."),
    ("Buff", "Original Multifunctional Headwear", "accessories", 24.99, False, ["One size"], "Versatile neck gaiter."),
    ("Outdoor Research", "Seattle Sombrero", "accessories", 54.00, True, ["One size"], "Waterproof wide-brim hat."),
    ("Sealskinz", "Waterproof Cold Weather Gloves", "accessories", 65.00, True, APPAREL, "Waterproof, insulated gloves."),
    ("Gerber", "Suspension-NXT Multi-Tool", "tools", 39.95, False, ["One size"], "Compact 15-in-1 multi-tool."),
]
products = []
for i, (brand, name, cat, price, wp, sizes, desc) in enumerate(rows, start=1001):
    products.append({
        "product_id": f"P-{i}", "brand": brand, "name": f"{brand} {name}", "category": cat,
        "price": price, "waterproof": wp, "description": desc,
        "inventory": {s: (0 if (i + k) % 11 == 0 else 5 + (i + k) % 7) for k, s in enumerate(sizes)},
    })
(out / "products.json").write_text(json.dumps(products, indent=2))

policies = {
    "returns.md": """# Return Policy
Most items can be returned within 30 days of delivery for a full refund to the original payment method.
**Footwear:** shoes and boots may be returned within 60 days if worn indoors only and not used on trails. Fit issues are always accepted within 60 days. Include original packaging when possible.
**Apparel:** 30 days, unworn with tags attached. **Tents and sleeping bags:** 30 days, unused. Used or damaged gear is covered under warranty instead.
Return shipping is free for defects and fit exchanges; otherwise a $6.95 return label fee is deducted from the refund. Refunds are issued within 5-7 business days of receiving the item.
Refunds above $200 require manual review by a human agent.
""",
    "warranty.md": """# Warranty
All products carry the manufacturer's warranty against defects in materials and workmanship. Footwear is covered for 12 months, packs and tents for 24 months, and technical shells for the life of the product (Patagonia, Arc'teryx). Normal wear, misuse and accidental damage are not covered. To claim, contact support with your order number and photos of the defect.
""",
    "shipping.md": """# Shipping Policy
Standard shipping (3-5 business days) is free on orders over $75, otherwise $5.95. Express (2 business days) is $14.95. Overnight is $29.95 for orders placed before 2pm. We ship to all 50 US states; no PO boxes for express or overnight. Addresses can be changed until the order ships. Orders ship within 1 business day.
""",
    "privacy.md": """# Privacy Policy
We collect only what is needed to fulfill your orders: name, address, email and order history. We never sell personal data. Chat conversations are stored for up to 30 days to improve support and are then deleted. You may request a copy or deletion of your data by contacting support.
""",
}
for fn, body in policies.items():
    (out / "policies" / fn).write_text(body)
print(f"wrote {len(products)} products and {len(policies)} policies to {out}")
