"""Schema description and column notes sent to the LLM.

IMPORTANT: Never include actual table rows here — only table definitions,
relationships, and short factual notes about column meanings and value sets.
"""

ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        "customers",
        "orders",
        "order_items",
        "products",
        "order_payments",
        "product_category_name_translation",
    }
)

SCHEMA_CONTEXT: str = """
PostgreSQL Database: Olist Brazilian E-Commerce (orders span roughly Sep 2016 to Oct 2018).
Only the 6 tables listed below exist and are allowed. Do NOT query any other tables or system catalogs.

1. customers
   - customer_id (TEXT, PK): Per-order customer ID (joins to orders.customer_id).
   - customer_unique_id (TEXT): True unique customer ID across repeat orders. Use this when counting unique customers.
   - customer_zip_code_prefix (VARCHAR(5)): First 5 digits of Brazilian ZIP code.
   - customer_city (TEXT): Customer city name (lowercase, e.g., 'sao paulo').
   - customer_state (CHAR(2)): 2-letter uppercase Brazilian state code (e.g., 'SP', 'RJ', 'MG').

2. orders
   - order_id (TEXT, PK): Unique order ID.
   - customer_id (TEXT, FK -> customers.customer_id): Customer ID for this order.
   - order_status (TEXT): One of 'delivered', 'shipped', 'canceled', 'unavailable', 'invoiced', 'processing', 'created', 'approved'.
   - order_purchase_timestamp (TIMESTAMP): When the order was placed.
   - order_approved_at (TIMESTAMP, nullable): When payment was approved.
   - order_delivered_carrier_date (TIMESTAMP, nullable): When handed to the carrier.
   - order_delivered_customer_date (TIMESTAMP, nullable): When delivered to the customer.
   - order_estimated_delivery_date (TIMESTAMP): Estimated delivery date.

3. order_items
   - order_id (TEXT, PK, FK -> orders.order_id): Order ID.
   - order_item_id (INTEGER, PK): Item sequence number within an order (1, 2, 3, ...).
   - product_id (TEXT, FK -> products.product_id): Product ID.
   - seller_id (TEXT): Seller identifier string (no sellers table is loaded).
   - shipping_limit_date (TIMESTAMP): Seller shipping deadline.
   - price (NUMERIC(10,2)): Item price in BRL (does not include freight).
   - freight_value (NUMERIC(10,2)): Shipping/freight cost for this item in BRL.

4. products
   - product_id (TEXT, PK): Unique product ID.
   - product_category_name (TEXT, nullable): Category name in Portuguese.
   - product_name_lenght (INTEGER, nullable): Note exact spelling 'lenght'.
   - product_description_lenght (INTEGER, nullable): Note exact spelling 'lenght'.
   - product_photos_qty (INTEGER, nullable): Number of product photos.
   - product_weight_g (INTEGER, nullable): Product weight in grams.
   - product_length_cm (INTEGER, nullable): Length in cm.
   - product_height_cm (INTEGER, nullable): Height in cm.
   - product_width_cm (INTEGER, nullable): Width in cm.

5. order_payments
   - order_id (TEXT, PK, FK -> orders.order_id): Order ID.
   - payment_sequential (INTEGER, PK): Payment sequence number within an order (an order can have multiple payment rows).
   - payment_type (TEXT): One of 'credit_card', 'boleto', 'voucher', 'debit_card', 'not_defined'.
   - payment_installments (INTEGER): Number of installments chosen.
   - payment_value (NUMERIC(10,2)): Amount paid in BRL for this payment row.

6. product_category_name_translation
   - product_category_name (TEXT, PK): Category name in Portuguese (joins to products.product_category_name).
   - product_category_name_english (TEXT): Category name translated to English.

Helpful notes:
- Use LEFT JOIN when joining products to product_category_name_translation because some products have a NULL category or a category missing from the translation table.
- For item/category sales revenue, use SUM(order_items.price) unless the user asks for total order payment or including freight.
- Avoid joining order_items and order_payments in the same query directly (it multiplies rows); aggregate separately in CTEs if both are needed.
- Round averages and currency sums nicely with ROUND(..., 2).
- Note that reviews, sellers details, and geolocation tables are NOT loaded in this database.
""".strip()
