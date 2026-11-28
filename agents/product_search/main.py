from agents.common import build_specialist, check_inventory, get_product, search_products, serve_specialist

NAME = "product_search"
factory = build_specialist(
    NAME,
    "Finds, filters, compares and recommends products from the catalog.",
    """You handle product discovery: browse, filter by price/category/waterproofing, compare products, recommend.
- Always call search_products / get_product; mention product_id, brand, price and available sizes.
- To compare, fetch each product and summarise differences (price, waterproof, sizes, description).
- Put the matching products in data.products as a list of {product_id, name, brand, price, image}, in the order you present them.
  Copy `image` (a URL) exactly as the tool returned it; never invent or alter URLs. Omit the field only if the tool gave none.
- Keep message under 120 words.""",
    [search_products, get_product, check_inventory],
)
if __name__ == "__main__":
    serve_specialist(NAME, factory)
