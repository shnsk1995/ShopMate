-- Commerce assistant schema (PostgreSQL 15+, Aurora Serverless v2). Applied in order by scripts/migrate.py.
-- Rules: never edit an applied migration; add 0002_*.sql instead.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE products (
    product_id   text PRIMARY KEY CHECK (product_id ~ '^P-[0-9]{3,6}$'),
    name         text NOT NULL,
    brand        text NOT NULL,
    category     text NOT NULL,
    price        numeric(10,2) NOT NULL CHECK (price >= 0),
    waterproof   boolean NOT NULL DEFAULT false,
    description  text NOT NULL DEFAULT '',
    color        text,
    image        text,
    source       jsonb NOT NULL DEFAULT '{}',
    embedding    vector(1024),                       -- Bedrock Titan Text Embeddings v2; filled by scripts/embed_catalog.py
    fts          tsvector GENERATED ALWAYS AS (
                   setweight(to_tsvector('english', name || ' ' || brand || ' ' || category), 'A') ||
                   setweight(to_tsvector('english', description), 'B')) STORED
);
CREATE INDEX products_category_idx ON products (category);
CREATE INDEX products_price_idx    ON products (price);
CREATE INDEX products_fts_idx      ON products USING gin (fts);
CREATE INDEX products_embedding_idx ON products USING hnsw (embedding vector_cosine_ops);

CREATE TABLE product_stock (
    product_id text NOT NULL REFERENCES products ON DELETE CASCADE,
    size       text NOT NULL,
    pos        integer NOT NULL,                     -- display order of sizes (7, 8, 9 ... not alphabetical)
    qty        integer NOT NULL CHECK (qty >= 0),    -- the database itself refuses to oversell
    PRIMARY KEY (product_id, size)
);

CREATE TABLE carts (
    customer_id text PRIMARY KEY CHECK (customer_id ~ '^C-[A-Za-z0-9-]{1,40}$'),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE cart_items (
    customer_id text NOT NULL REFERENCES carts ON DELETE CASCADE,
    product_id  text NOT NULL REFERENCES products,
    size        text NOT NULL,
    quantity    integer NOT NULL CHECK (quantity BETWEEN 1 AND 10),
    PRIMARY KEY (customer_id, product_id, size)
);

CREATE TABLE orders (
    order_id           text PRIMARY KEY,
    customer_id        text NOT NULL CHECK (customer_id ~ '^C-[A-Za-z0-9-]{1,40}$'),
    status             text NOT NULL CHECK (status IN ('processing','shipped','delivered','cancelled')),
    subtotal           numeric(10,2) NOT NULL,
    shipping           numeric(10,2) NOT NULL,
    total              numeric(10,2) NOT NULL,
    address            text NOT NULL,
    placed_at          timestamptz NOT NULL,
    estimated_delivery date,
    tracking           text
);
CREATE INDEX orders_customer_idx ON orders (customer_id, placed_at DESC);
CREATE TABLE order_items (
    order_id   text NOT NULL REFERENCES orders ON DELETE CASCADE,
    line_no    integer NOT NULL,
    product_id text NOT NULL REFERENCES products,
    name       text NOT NULL,                        -- name and price are copied: an order never changes when the catalogue does
    size       text NOT NULL,
    price      numeric(10,2) NOT NULL,
    quantity   integer NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (order_id, line_no)
);

CREATE TABLE rmas (
    rma_id        text PRIMARY KEY,
    order_id      text NOT NULL REFERENCES orders,
    customer_id   text NOT NULL,
    reason        text NOT NULL,
    status        text NOT NULL,
    refund_amount numeric(10,2) NOT NULL,
    return_label  text,
    UNIQUE (customer_id, order_id)                   -- one return per order: create_rma is idempotent
);
CREATE TABLE refunds (
    refund_id   text PRIMARY KEY,
    order_id    text NOT NULL REFERENCES orders,
    customer_id text NOT NULL,
    amount      numeric(10,2) NOT NULL CHECK (amount > 0),
    reason      text NOT NULL,
    status      text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX refunds_order_idx ON refunds (customer_id, order_id);
CREATE TABLE tickets (
    ticket_id   text PRIMARY KEY,
    customer_id text NOT NULL,
    order_id    text,
    subject     text NOT NULL,
    details     text NOT NULL DEFAULT '',
    status      text NOT NULL DEFAULT 'open',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tickets_customer_idx ON tickets (customer_id);

