# 2.0 Snowflake Architecture (27 %): Part A: Data models, table types and data sharing (2.1 + 2.2)

> Documentation checked on docs.snowflake.com on 22 Dec 2026. Where the docs changed recently, the section carries a note **"before vs. today"**. Anything I could not confirm in the docs is marked *(unverified)*.
>
> Part B (2.3 to 2.5: environments, DevOps, object hierarchy, recovery) is in a separate file.

Contents:
- [2.1.1 Data models: Data Vault, star schema, lakehouse](#211-data-models-data-vault-star-schema-lakehouse)
- [2.1.2 Lakehouse on Snowflake: Iceberg in detail](#212-lakehouse-on-snowflake-iceberg-in-detail)
- [2.1.3 Medallion architecture with dynamic tables](#213-medallion-architecture-with-dynamic-tables)
- [2.1.4 Table types and when to use them](#214-table-types-and-when-to-use-them)
- [2.1.5 Structured types, VARIANT and user-defined types](#215-structured-types-variant-and-user-defined-types)
- [2.1.6 Semantic layer: semantic views](#216-semantic-layer-semantic-views)
- [2.2.1 Sharing methods: direct share, listings, Data Exchange, Marketplace, clean rooms](#221-sharing-methods)
- [2.2.2 Sharing use cases by topology](#222-sharing-use-cases-by-topology)
- [2.2.3 Configuring shares: privileges, parameters, objects](#223-configuring-shares-privileges-parameters-objects)
- [2.2.4 Security patterns for sharing](#224-security-patterns-for-sharing)
- [2.2.5 Special cases: semantic views, Iceberg/open formats, Native Apps, non-Snowflake consumers](#225-special-cases)
- [Checklist and common traps](#checklist-and-common-traps)
- [Sources](#sources)

---

## 2.1.1 Data models: Data Vault, star schema, lakehouse

The useful skill here is choosing the model that fits a scenario and knowing which Snowflake features support it.

### Comparison

| | Data Vault 2.0 | Star schema (Kimball) | Lakehouse (open table format) |
|---|---|---|---|
| Structure | Hubs (business keys), Links (relationships), Satellites (descriptive history) | Fact tables + denormalized dimension tables | Files in open format (Iceberg/Parquet) in object storage + catalog |
| Strength | Auditability, full history, many sources, parallel loading, absorbs source change | Simple, fast for BI, easy for business users and semantic layers | One copy of data for many engines (Spark, Trino, Snowflake), no lock-in |
| Weakness | Many joins, hard for end users, needs a presentation layer on top | Rework when sources change, history needs SCD logic | Governance and performance depend on catalog/engine; less Snowflake features on externally managed tables |
| Typical layer | Raw/silver ("raw vault", "business vault") | Gold / presentation | Storage foundation under bronze/silver/gold |
| Snowflake features that help | Insert-only loads, multi-table INSERT, streams + tasks or dynamic tables, hash keys (`MD5`, `SHA2`, `HASH`), high concurrency of independent loads | Constraints with `RELY` for join elimination, clustering on fact date, materialized views, semantic views | Iceberg tables, external volumes, catalog integrations, catalog-linked databases, Horizon Iceberg REST catalog |

### Data Vault on Snowflake: what to remember
- **Insert-only** design fits micro-partitions well: no updates, so no rewriting of partitions. Satellites hold history and are loaded in parallel because hubs, links and satellites do not depend on each other in one batch (hash keys are computed from business keys, not looked up via sequences).
- Typical tools: **multi-table INSERT** (`INSERT ALL INTO hub ... INTO sat ...`) from one staged source, **streams + tasks** or **dynamic tables** for downstream business vault and marts.
- End users should not query the vault directly. Put a star schema or **information marts** (views or dynamic tables) on top. Snowflake lab guide: "Building a Real-Time Data Vault in Snowflake".

### Star schema on Snowflake: what to remember
- On **standard tables**, `PRIMARY KEY`, `UNIQUE` and `FOREIGN KEY` are **not enforced** (informational only). `NOT NULL` is enforced.
- On **hybrid tables**, PK, UNIQUE, FK (and CHECK) **are enforced**.
- **Join elimination**: the optimizer can remove unnecessary joins only if the constraints have the **`RELY`** property. If the data actually breaks the constraint, results can be wrong, and that is your responsibility.

```sql
-- dimension: PK with RELY
ALTER TABLE dim_products ADD CONSTRAINT pk_prod PRIMARY KEY (product_id) RELY;
-- fact: FK with RELY
ALTER TABLE fact_sales ADD CONSTRAINT fk_prod
  FOREIGN KEY (product_id) REFERENCES dim_products (product_id) RELY;

-- the optimizer can now drop the join: only fact columns are used
SELECT f.* FROM fact_sales f LEFT JOIN dim_products p ON f.product_id = p.product_id;
```

Three join-elimination cases in the docs: unnecessary LEFT OUTER JOIN (only fact columns selected), unnecessary self-join on a unique key, unnecessary PK-FK INNER JOIN where only the key column of the dimension is used.

### Lakehouse
- Data stays in **customer-owned object storage** in **Apache Iceberg** format, and Snowflake is one of several engines.
- Pick it when: the requirement says "open format", "no vendor lock-in", "Spark/Trino/Databricks must read the same data", "data must be stored in our own S3 bucket".
- Do not pick it when the requirement is maximum Snowflake feature coverage with minimal effort and no external engines (standard tables win).

---

## 2.1.2 Lakehouse on Snowflake: Iceberg in detail

### Building blocks

| Object | Level | Purpose |
|---|---|---|
| **External volume** | account | Stores the cloud identity (IAM role, service principal) that Snowflake uses to read/write table data and metadata in your bucket. One volume serves many tables. `EXTERNAL_VOLUME = SNOWFLAKE_MANAGED` puts Snowflake-managed Iceberg tables on Snowflake storage instead. |
| **Catalog integration** | account | Points Snowflake at an external catalog: AWS Glue, an Iceberg REST catalog (Snowflake Open Catalog / Polaris, Unity, etc.), or metadata files in object storage (Iceberg, Delta, Parquet). |
| **Iceberg table (Snowflake as catalog)** | schema | `CATALOG = 'SNOWFLAKE'`. Snowflake manages metadata and lifecycle (compaction etc.). |
| **Iceberg table (externally managed)** | schema | Metadata owned by an external catalog. Snowflake reads it and can also write (commits go to the remote catalog first). |
| **Catalog-linked database** | account | A database linked to a remote Iceberg REST catalog or AWS Glue. Snowflake **auto-discovers** namespaces (schemas) and tables and keeps them in sync. |
| **Horizon Iceberg REST Catalog API** | account endpoint | Lets **external engines** read and write **Snowflake-managed** Iceberg tables. |

### Snowflake-managed vs externally managed Iceberg

| | Snowflake-managed (`CATALOG='SNOWFLAKE'`) | Externally managed (catalog integration) |
|---|---|---|
| Read / write from Snowflake | Read + write, full platform support | Read + write (writes committed to remote catalog; no multi-statement transactions) |
| Lifecycle (compaction, snapshot expiry) | Snowflake | External catalog / your tools |
| Writes by third-party engines | Through Horizon Iceberg REST catalog (with restrictions); third-party clients cannot append/delete/upsert directly via files | Through their own catalog |
| Clustering key | Supported | Not supported |
| Cloning, replication, standard streams | Supported | Not supported |
| Time Travel | Supported | Snapshots, if refreshed before they expire |
| Fail-safe | Only on Snowflake storage | Not for customer-managed volumes |
| Auto-refresh of metadata | n/a | Available |
| Storage billing | Your cloud provider (external volume) or Snowflake (if `SNOWFLAKE_MANAGED`) | Your cloud provider |

```sql
-- external volume on customer S3 (simplified)
CREATE EXTERNAL VOLUME ext_vol_lake
  STORAGE_LOCATIONS = ((
    NAME = 'eu-s3'
    STORAGE_PROVIDER = 'S3'
    STORAGE_BASE_URL = 's3://acme-lake/iceberg/'
    STORAGE_AWS_ROLE_ARN = 'arn:aws:iam::123456789012:role/snowflake-iceberg'
  ));

-- Snowflake-managed Iceberg table in customer storage
CREATE ICEBERG TABLE silver.orders (
  order_id NUMBER, customer_id NUMBER, amount NUMBER(12,2), order_ts TIMESTAMP_NTZ
)
  CATALOG = 'SNOWFLAKE'          -- Snowflake is the Iceberg catalog
  EXTERNAL_VOLUME = 'ext_vol_lake'
  BASE_LOCATION = 'silver/orders/';  -- folder under the volume's base URL
```

### Catalog-linked database

```sql
CREATE DATABASE lake_glue
  LINKED_CATALOG = (
    CATALOG = 'glue_catalog_int',          -- catalog integration name
    ALLOWED_NAMESPACES = ('sales', 'ops'), -- optional filter
    ALLOWED_WRITE_OPERATIONS = NONE        -- default ALL; NONE = read-only
  );
SELECT SYSTEM$CATALOG_LINK_STATUS('lake_glue');
```
- Polls the catalog every `SYNC_INTERVAL_SECONDS` (default 30). Remote namespaces become schemas.
- Remote users/roles are **not** synced, so you manage access in Snowflake.
- Only schemas, externally managed Iceberg tables and database roles can be created inside. No replication, no cloning, no `UNDROP ICEBERG TABLE`. Masking policies and tags work.
- Sharing: listings are supported for CLDs on **Iceberg REST** catalog integrations, and the docs also say direct sharing is supported. (Another section of the Iceberg page says externally managed tables cannot be shared. The docs contradict themselves; I treat CLD tables on Iceberg REST via listings is the safe answer.)

### External engines reading Snowflake data (Horizon Catalog)
- Endpoint: `https://<account_identifier>.snowflakecomputing.com/polaris/api/catalog` (Apache Polaris based).
- Only **Snowflake-managed Iceberg tables** are exposed. Standard tables and externally managed Iceberg tables are not.
- Auth: External OAuth, key-pair (JWT), programmatic access token (PAT), workload identity federation.
- Privileges are normal Snowflake RBAC: SELECT for read; SELECT + INSERT/UPDATE/DELETE/TRUNCATE for write; USAGE on db/schema. The table owner role needs USAGE on the external volume (vended credentials).
- Masking/row access policies: enforced only with the policy-enforced engine setup; the basic connection "doesn't enforce data protection policies".
- Cost: available in all editions; billed as cloud services, 0.5 credit per million calls (billing start announced for H2 2026, subject to change).

### When to choose which

| Requirement in the question | Answer |
|---|---|
| Data must sit in our S3/ADLS/GCS in an open format, Snowflake does most writes, Spark reads | Snowflake-managed Iceberg + external volume (+ Horizon REST for Spark) |
| Another platform (Glue, Databricks/Unity, Open Catalog) owns the tables; Snowflake only queries | Externally managed Iceberg table or **catalog-linked database** (many tables, auto-discovery) |
| Hundreds of tables in Glue, new ones appear daily, no per-table DDL | Catalog-linked database |
| Need replication/failover, cloning, clustering | Snowflake-managed (externally managed cannot replicate/clone) |
| Plain files (CSV/Parquet) to query in place, rarely, no table format | External table |

---

## 2.1.3 Medallion architecture with dynamic tables

| Layer | Content | Typical Snowflake implementation |
|---|---|---|
| **Bronze** (raw) | Data as received, often VARIANT, append-only, full history | Snowpipe / Snowpipe Streaming / COPY into standard or Iceberg tables; external tables for in-place |
| **Silver** (cleansed, conformed) | Typed, deduplicated, joined to reference data; Data Vault often lives here | Dynamic tables (`TARGET_LAG = DOWNSTREAM` for intermediate), streams + tasks for procedural logic |
| **Gold** (business-ready) | Star schema, aggregates, data products | Dynamic tables with a concrete lag (e.g. `'15 minutes'`), secure views for sharing, semantic views for AI/BI |

### Dynamic tables: declarative pipelines

```sql
CREATE OR REPLACE DYNAMIC TABLE silver.orders_clean
  TARGET_LAG = DOWNSTREAM          -- refresh only when a downstream DT needs it
  WAREHOUSE  = transform_wh        -- warehouse that runs refreshes
  REFRESH_MODE = AUTO              -- AUTO | INCREMENTAL | FULL (+ newer ADAPTIVE, CUSTOM_INCREMENTAL)
  INITIALIZE = ON_CREATE           -- ON_CREATE (default) | ON_SCHEDULE
AS
SELECT o.v:id::NUMBER AS order_id, o.v:amount::NUMBER(12,2) AS amount, p.category
FROM bronze.orders_raw o
JOIN silver.products p ON p.product_id = o.v:product_id::NUMBER
QUALIFY ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY o.v:ts DESC) = 1;

CREATE OR REPLACE DYNAMIC TABLE gold.daily_revenue
  TARGET_LAG = '15 minutes'        -- freshness goal; actual lag may exceed it
  WAREHOUSE  = transform_wh
AS
SELECT DATE_TRUNC('day', order_ts) d, category, SUM(amount) revenue
FROM silver.orders_clean GROUP BY 1, 2;
```

Key points:
- `TARGET_LAG` minimum is **60 seconds**. `DOWNSTREAM` on intermediate tables avoids refreshing more often than consumers need.
- Refresh modes: `INCREMENTAL` processes only changes; `FULL` recomputes; `AUTO` decides at creation. **Before vs. today**: newer docs add `ADAPTIVE` (recommended for incremental workloads, reinitializes on large upstream changes; `AUTO` now resolves to `ADAPTIVE` or `FULL`) and `CUSTOM_INCREMENTAL` (your own DML refresh logic). Older material lists only AUTO/INCREMENTAL/FULL.
- Not a fit when the definition needs **stored procedures or external functions**, or freshness below 60 s. Use streams + tasks (or Snowpipe Streaming + interactive tables for sub-second reads).
- **Dynamic Iceberg tables** exist (`CREATE DYNAMIC ICEBERG TABLE ... EXTERNAL_VOLUME ... CATALOG='SNOWFLAKE'`), which gives a medallion pipeline whose output stays in open format. A typical combination (Snowpipe Streaming into a Snowflake-managed Iceberg table + dynamic tables for join and dedup).
- Dynamic tables can be **shared**. Structured types (ARRAY/OBJECT/MAP) are **not** supported in dynamic tables.

---

## 2.1.4 Table types and when to use them

| Type | What it is | Pick it when | Limits / exceptions |
|---|---|---|---|
| **Standard (permanent)** | Default micro-partitioned table | Default for analytics | Time Travel 0 to 1 day (Standard Ed.), up to 90 days (Enterprise+); 7 days Fail-safe |
| **Transient** | Persistent, no Fail-safe | Large, reproducible staging/intermediate data; cut storage cost | Time Travel 0 or 1 day; no Fail-safe; not supported by Snowflake Backups; transient database/schema makes all children transient |
| **Temporary** | Session-scoped | Session scratch work, ETL intermediates | Disappears at session end; no Fail-safe; shadows a permanent table of the same name in the session |
| **Dynamic** | Result of a query kept fresh automatically | Declarative ELT, medallion layers | No procs/external functions in definition; min lag 60 s; no structured types |
| **Iceberg** (Snowflake-managed / externally managed) | Open format in external volume | Open lakehouse, multi-engine access | See 2.1.2. Externally managed: no replication, cloning, clustering |
| **Hybrid** | Row store + columnar copy, OLTP | Single-row lookups and updates with enforced keys, app state, high-concurrency point reads | See below |
| **External** | Read-only metadata over files in a stage | Query-in-place of files, rarely queried, data lake staging | Read-only, slower, needs refresh (`AUTO_REFRESH` via event notifications); you can build materialized views on them |
| **Interactive** | Table optimized for low-latency, high-concurrency reads, queried through an **interactive warehouse** | Real-time dashboards, data APIs, agentic workloads with sub-second response | See below |

Cloning between types: permanent can be cloned to any type; transient/temporary only to transient/temporary. Table type cannot be changed after creation.

### Hybrid tables (Unistore)
- **Primary key is mandatory.** PK, UNIQUE, FK and CHECK constraints are **enforced** (row level). FKs only between hybrid tables in the **same database**. CHECK only at creation.
- Secondary indexes: `INDEX idx (col) INCLUDE (col2)`.
- **Quotas**: 2 TB active hybrid data per database; about 16,000 operations/s per database (80/20 read/write); up to 200 databases with hybrid tables per account.
- **Not supported**: clustering keys, **data sharing**, dynamic tables, Fail-safe, materialized views, QAS, **replication**, search optimization, Snowpipe/Snowpipe Streaming, streams, UNDROP of the table. Time Travel only `AT(TIMESTAMP => ...)`. Cloning is supported (with a separate guide). Cannot be temporary or transient. Not in trial accounts, not in SnowGov regions.
- Indexed/PK columns cannot be semi-structured, geospatial or VECTOR. Structured types are not supported in hybrid tables.

```sql
CREATE HYBRID TABLE app.orders (
  order_id   NUMBER PRIMARY KEY,
  customer_id NUMBER NOT NULL,
  status     VARCHAR,
  CONSTRAINT fk_cust FOREIGN KEY (customer_id) REFERENCES app.customers (customer_id),
  INDEX idx_cust (customer_id) INCLUDE (status)
);
```

Exam signal words: "OLTP", "single-row lookups in milliseconds", "enforce referential integrity", "application backend". Anti-signals: "share with partner", "replicate for DR", "petabytes", "streams" (all unsupported).

### Interactive tables and interactive warehouses
- `CREATE INTERACTIVE TABLE ... CLUSTER BY (...) AS SELECT ...`: **CTAS only, `CLUSTER BY` required** (choose columns used in WHERE). Created with a standard warehouse, queried through an interactive warehouse.
- Optional auto-refresh: `TARGET_LAG = '<n> minutes'` (minimum 60 s) + `WAREHOUSE = <standard wh>` for refresh.
- No DML except `INSERT OVERWRITE`. Change the source and let TARGET_LAG refresh. No add/drop column. No streams, no dynamic tables on top, no Fail-safe (Time Travel yes). Standard materialized views cannot use them (use `CREATE INTERACTIVE MATERIALIZED VIEW`).
- **Interactive warehouse**: `CREATE INTERACTIVE WAREHOUSE`, query timeout fixed at **5 seconds** (longer queries go to `FALLBACK_WAREHOUSE`), `AUTO_SUSPEND` minimum 3600 s, resize only when suspended, attach up to 100 tables for cache warming (`ALTER WAREHOUSE ... ADD TABLES (...)`).
- Interactive warehouses can also query standard, dynamic, Iceberg and hybrid tables, but interactive tables give the most consistent latency.

```sql
CREATE INTERACTIVE TABLE gold.sessions_i
  CLUSTER BY (tenant_id, event_date)
  TARGET_LAG = '1 minute'
  WAREHOUSE = transform_wh
AS SELECT * FROM silver.sessions;

CREATE INTERACTIVE WAREHOUSE dash_iwh WAREHOUSE_SIZE = 'SMALL';
ALTER WAREHOUSE dash_iwh ADD TABLES (gold.sessions_i);
```

### External tables
```sql
CREATE EXTERNAL TABLE bronze.clicks_ext (
  event_date DATE AS TO_DATE(SPLIT_PART(METADATA$FILENAME, '/', 3)),  -- partition column from path
  user_id VARCHAR AS (VALUE:user_id::VARCHAR)
)
  PARTITION BY (event_date)
  LOCATION = @lake_stage/clicks/
  FILE_FORMAT = (TYPE = PARQUET)
  AUTO_REFRESH = TRUE;   -- metadata refresh via cloud event notifications
```
Read-only, data in `VALUE` VARIANT column plus `METADATA$FILENAME`. Use when data must stay as plain files and query volume is low. For performance or multi-engine use, prefer Iceberg.

---

## 2.1.5 Structured types, VARIANT and user-defined types

### Semi-structured vs structured

| | VARIANT / semi-structured ARRAY / OBJECT | Structured `ARRAY(t)`, `OBJECT(k t, ...)`, `MAP(kt, vt)` |
|---|---|---|
| Schema | Schema-on-read, any shape | Schema-on-write, typed elements |
| Use | Raw JSON landing (bronze), changing payloads | Stable nested data, Iceberg `list/struct/map`, typed APIs |
| Validation | None at load | Types checked at cast/insert |
| Where | All tables | Standard and Iceberg tables. **Not** dynamic, hybrid or external tables |

```sql
CREATE TABLE silver.customer (
  id NUMBER,
  tags ARRAY(VARCHAR),
  address OBJECT(street VARCHAR, city VARCHAR, zip VARCHAR NOT NULL),
  attrs MAP(VARCHAR, NUMBER)        -- MAP key: VARCHAR or NUMBER scale 0 only
);
INSERT INTO silver.customer
SELECT v:id, v:tags::ARRAY(VARCHAR), v:address::OBJECT(street VARCHAR, city VARCHAR, zip VARCHAR), v:attrs::MAP(VARCHAR, NUMBER)
FROM bronze.customer_raw;
```

Rules worth remembering:
- MAP keys: VARCHAR or NUMBER(…,0); no floats, no NULL keys.
- `TRY_CAST` is **not supported** for structured types. Cast fails if OBJECT keys do not match exactly.
- Structured values cannot be compared with semi-structured values; `PARSE_JSON` never returns structured types.
- Max 1000 sub-columns per structured column. Not supported in JavaScript UDFs.
- Iceberg tables: no VARIANT/DECFLOAT/semi-structured inside structured types.

### User-defined types
They exist (newer feature, schema-level object):
```sql
CREATE TYPE age AS NUMBER(3,0);                          -- needs CREATE TYPE on the schema
CREATE TYPE address AS OBJECT(street VARCHAR, city VARCHAR);
CREATE TABLE crm.customers (name VARCHAR, cust_age age, cust_address address);
```
- Base type cannot be another UDT; name cannot be a built-in type name.
- To change: drop and re-create (dependent functions/procedures then error). Schema evolution does not support UDTs.
- Sharing/replication behaviour of UDTs: *(unverified)*. GA/preview status: *(unverified)*.

---

## 2.1.6 Semantic layer: semantic views

- **Schema-level object** that stores business meaning: logical **tables**, **relationships**, **facts** (row-level), **dimensions** (group/filter), **metrics** (aggregations). Used by **Cortex Analyst**, **Cortex Agents**, BI tools and SQL.
- Replaces the older YAML semantic model file on a stage (YAML is still accepted as an import format in Snowsight).

```sql
CREATE SEMANTIC VIEW gold.sales_sv
  TABLES (
    orders AS gold.fact_orders PRIMARY KEY (order_id),
    branches AS gold.dim_branch PRIMARY KEY (branch_id) WITH SYNONYMS ('store', 'pobocka')
  )
  RELATIONSHIPS ( orders (branch_id) REFERENCES branches )
  FACTS ( orders.net_amount AS amount - discount )
  DIMENSIONS ( branches.branch_name AS branches.name,
               orders.order_month AS DATE_TRUNC('month', orders.order_ts) )
  METRICS ( orders.revenue AS SUM(orders.net_amount) )
  AI_SQL_GENERATION 'Fiscal year starts 1 April. Revenue is always net of discount.'
  AI_QUESTION_CATEGORIZATION 'Reject questions about employee salaries or HR topics.'
  COMMENT = 'Sales semantic layer';

-- query
SELECT * FROM SEMANTIC_VIEW(gold.sales_sv
  METRICS orders.revenue
  DIMENSIONS branches.branch_name, orders.order_month);
```

- Clause order matters (TABLES → RELATIONSHIPS → FACTS → DIMENSIONS → METRICS). Need at least one of TABLES/IMPORTS and one of DIMENSIONS/METRICS.
- `PRIVATE` facts/metrics are helpers that cannot be queried directly.
- `AI_SQL_GENERATION` = instructions for SQL generation; **`AI_QUESTION_CATEGORIZATION` = instructions for classifying/rejecting questions** (the place to say what the model must not answer); `AI_VERIFIED_QUERIES` = verified query repository inside the view.
- Privileges: `CREATE SEMANTIC VIEW` on schema; SELECT on base tables to create; **SELECT** on the semantic view to query it (also enough for Cortex Agents); **REFERENCES** to see its definition (`DESCRIBE`/`SHOW`) and to import it via `IMPORTS`.
- Architect value: one governed metric definition reused by BI, SQL and AI; it can be shared (see 2.2.5).

---

## 2.2.1 Sharing methods

Secure Data Sharing never copies data within a region: the consumer gets a read-only database that points to the provider's storage. The consumer pays for compute; the provider pays storage (and in reader accounts, also compute).

| Method | Audience | Cross-region / cloud | Metadata, monetization | Notes |
|---|---|---|---|---|
| **Direct share** | Specific accounts | **Same region only** | None | `CREATE SHARE` + `ALTER SHARE ... ADD ACCOUNTS`. Simplest. Can be converted to a listing. |
| **Private listing** | Specific accounts | Any region via **Cross-Cloud Auto-Fulfillment** | Title, description, sample queries, usage analytics, paid option | Wraps a share (or app package) |
| **Organizational listing** (Internal Marketplace) | Accounts in your org | Yes, auto-fulfillment | Discovery inside the org | Preferred way to publish data products inside a company (data mesh) |
| **Public listing (Snowflake Marketplace)** | Anyone | Yes | Free, limited trial (1 to 90 days, Marketplace only), paid | Needs provider profile and approval |
| **Data Exchange** | Private, invite-only group; an admin account manages members and roles (provider/consumer) | Listings inside exchange | Exchange-scoped listings | Enabled via Snowflake Support; older mechanism. Docs now point broader audiences to listings |
| **Data Clean Room** | Partners who must not see each other's raw data | Collaborators in other regions must enable auto-fulfillment | Templates (JinjaSQL), data offerings, policies | Data providers need **Enterprise**; owners/analysis runners can be Standard |
| **Reader account** | Consumers without Snowflake | Same region as provider | None | Provider pays all compute |
| **Open data sharing (external consumer)** | Non-Snowflake engines (Spark, Trino, DuckDB...) via Iceberg REST | Cross-region needs auto-fulfillment | External listing | Only Snowflake-managed Iceberg tables |

Decision shortcut:
1. Same region, few known accounts, no metadata → **direct share**.
2. Other region or cloud → **listing + auto-fulfillment** (or manual replication + share, see 2.2.2).
3. Many unknown consumers, monetization → **Marketplace**.
4. Internal data products across the organization's accounts → **organizational listing**.
5. Partners join on customer data but must not see raw rows → **Data Clean Room**.
6. Consumer has no Snowflake → **reader account** (SQL in Snowflake, provider pays) or **open data sharing** (consumer's own engine, Iceberg only).

---

## 2.2.2 Sharing use cases by topology

### Same account
Shares are **between accounts**: you do not share to yourself. Inside one account use RBAC: grant roles, **database roles** (`GRANT DATABASE ROLE db.dr TO ROLE r`), secure views and policies. Cross-database access is plain SQL with three-part names.

### Different accounts, same region (same or other organization)
Direct share (or private/organizational listing). Zero copy, live data.

```sql
-- provider
CREATE SHARE sales_s;
GRANT USAGE ON DATABASE sales_db TO SHARE sales_s;
GRANT USAGE ON SCHEMA sales_db.gold TO SHARE sales_s;
GRANT SELECT ON TABLE sales_db.gold.daily_revenue TO SHARE sales_s;
ALTER SHARE sales_s ADD ACCOUNTS = myorg.partner_acct;   -- org_name.account_name

-- consumer
CREATE DATABASE sales_from_hq FROM SHARE hqorg.hq_acct.sales_s;
GRANT IMPORTED PRIVILEGES ON DATABASE sales_from_hq TO ROLE analyst;
```

### Across regions or clouds

| | Listing + Cross-Cloud Auto-Fulfillment | Replication + share in a secondary account |
|---|---|---|
| Who replicates | Snowflake, into a secure share area (SSA) per remote region | You: replication group in your own account in the target region |
| Setup | ORGADMIN calls `SYSTEM$ENABLE_GLOBAL_DATA_SHARING_FOR_ACCOUNT`; role needs `MANAGE LISTING AUTO FULFILLMENT` (+ MODIFY on the listing) | ORGADMIN enables replication for source and target accounts; `CREATE REPLICATION GROUP ... OBJECT_TYPES = DATABASES, SHARES` |
| Refresh | Interval (1 minute to 8 days), schedule (cron), or trigger (`SYSTEM$TRIGGER_LISTING_REFRESH`) | `REPLICATION_SCHEDULE` or manual `REFRESH` |
| Granularity | Only objects in the share (SUB_DATABASE default) | Whole databases |
| Cost | Provider pays replication, storage, compute in remote regions | Provider pays replication + storage + the extra account |
| Limits | Not in trial accounts; default initial size limit 10 TB (`LISTING_AUTO_FULFILLMENT_INITIAL_REFRESH_SIZE_LIMIT_IN_TB`); account-level masking policies not applied during fulfillment | Views spanning databases need all referenced databases in the group |

Both approaches store **one copy per region**, not one per consumer.

```sql
-- replication route (source account)
CREATE REPLICATION GROUP share_rg
  OBJECT_TYPES = DATABASES, SHARES
  ALLOWED_DATABASES = sales_db
  ALLOWED_SHARES = sales_s
  ALLOWED_ACCOUNTS = myorg.acct_eu_west
  REPLICATION_SCHEDULE = '10 MINUTE';
-- target account
CREATE REPLICATION GROUP share_rg AS REPLICA OF myorg.acct_us_east.share_rg;
ALTER REPLICATION GROUP share_rg REFRESH;
ALTER SHARE sales_s ADD ACCOUNTS = partnerorg.partner_eu;
```

### Non-Snowflake consumer
- **Reader account** (`CREATE MANAGED ACCOUNT ... TYPE = READER`): provider owns and pays; consumer gets Snowflake UI/SQL access to that provider's shares only.
- **Open data sharing**: consumer uses its own Iceberg REST client; only Snowflake-managed Iceberg tables.

### Reader accounts in detail
```sql
CREATE MANAGED ACCOUNT partner_reader
  ADMIN_NAME = partner_admin, ADMIN_PASSWORD = 'Str0ng!Passw0rd',
  TYPE = READER;
-- then: ALTER SHARE sales_s ADD ACCOUNTS = <reader locator/name>;
```
- Default max **75** reader accounts per provider (dropped ones count for 7 days).
- Needs ACCOUNTADMIN or the global `CREATE ACCOUNT` privilege.
- Can create warehouses and query; can create e.g. materialized views on shared data.
- **Cannot**: INSERT/UPDATE/DELETE/MERGE, `COPY INTO <table>`, load data, `CREATE SHARE`, create stages, pipes, masking or row access policies, Streamlit, services.
- Warehouses there can burn unlimited credits → put **resource monitors** on them.
- Provider handles support for reader users.

---

## 2.2.3 Configuring shares: privileges, parameters, objects

### What can go into a share
Databases, schemas, tables, **dynamic tables**, **external tables**, **Iceberg tables** (Snowflake-managed, externally managed; Delta via CLD), **secure views**, **secure materialized views**, **semantic views**, regular views (only if the share has `SECURE_OBJECTS_ONLY = FALSE`), **UDFs** (secure; non-secure depends on the language and share setting), **Cortex Search services**, **models** (USER_MODEL, CORTEX_FINETUNED, DOC_AI), tags (READ), database roles.

Not shareable: **hybrid tables**, temporary tables (session-scoped), stages and most other objects. Consumer side limits: read-only, **one database per share**, no re-share, no cloning, no Time Travel on shared objects.

### Provider privileges

| Action | Privilege |
|---|---|
| Create a share | `CREATE SHARE` on account (ACCOUNTADMIN by default, can be granted) |
| Alter/maintain a share | `OWNERSHIP` on the share (+ `CREATE SHARE` for some operations) |
| Grant objects to the share | The grant must come from the object owner (or a role with the grant option) *(exact rule simplified)* |
| Share a secure view referencing other databases | `GRANT REFERENCE_USAGE ON DATABASE other_db TO SHARE s` (before granting the view) |
| Share Business Critical data to a lower edition | `SHARE_RESTRICTIONS = FALSE` on `ALTER SHARE ... ADD ACCOUNTS`, requires `OVERRIDE SHARE RESTRICTIONS` |
| Create listings | ACCOUNTADMIN or role with listing privileges (`CREATE LISTING`, see "Enable non-ACCOUNTADMIN roles to manage listings") |
| Auto-fulfillment | Org enabled by ORGADMIN; `MANAGE LISTING AUTO FULFILLMENT` on account |
| Reader account | `CREATE ACCOUNT` |

### Consumer privileges
- `IMPORT SHARE` + `CREATE DATABASE` (ACCOUNTADMIN has both) to create the database from the share.
- Then `GRANT IMPORTED PRIVILEGES ON DATABASE d TO ROLE r` (all-or-nothing), **or**, if the provider shared **database roles**, `GRANT DATABASE ROLE d.dr_finance TO ROLE r` (fine-grained per consumer role).

### Share parameters and session parameters
- `SECURE_OBJECTS_ONLY` (CREATE SHARE): default `TRUE`; `FALSE` allows non-secure views; **cannot be switched back** to TRUE.
- `SHARE_RESTRICTIONS` (ALTER SHARE ... ADD/REMOVE ACCOUNTS): default `TRUE`, blocks sharing from Business Critical to non-BC accounts. HIPAA accounts cannot share with non-HIPAA accounts.
- `SIMULATED_DATA_SHARING_CONSUMER` (session): provider tests secure views as if it were the consumer. Works for secure views and secure MVs, **not secure UDFs**.

```sql
ALTER SHARE sales_s ADD ACCOUNTS = myorg.std_acct SHARE_RESTRICTIONS = FALSE;  -- needs OVERRIDE SHARE RESTRICTIONS
ALTER SESSION SET SIMULATED_DATA_SHARING_CONSUMER = partner_acct;
SELECT * FROM sales_db.public.v_partner_sales;   -- shows what partner_acct would see
```

### Database roles in shares
```sql
CREATE DATABASE ROLE sales_db.dr_eu;
GRANT USAGE ON SCHEMA sales_db.gold TO DATABASE ROLE sales_db.dr_eu;
GRANT SELECT ON VIEW sales_db.gold.v_eu_sales TO DATABASE ROLE sales_db.dr_eu;
GRANT DATABASE ROLE sales_db.dr_eu TO SHARE sales_s;
```
- One share, several database roles, so the consumer can map different object subsets to different local roles.
- Shared database roles **do not support future grants**.
- `REFERENCE_USAGE` **cannot** be granted to a database role, so a multi-database secure view cannot be shared via a database role.

---

## 2.2.4 Security patterns for sharing

1. **Share secure views, not base tables.** Secure views hide the definition and prevent optimizer-based data leaks. Keep base tables in a private schema that is not granted to the share.
2. **Per-consumer row filtering with `CURRENT_ACCOUNT()` + entitlement mapping table** (one share, many consumers, each sees its own rows):

```sql
CREATE TABLE mydb.private.sharing_access (access_id STRING, snowflake_account STRING);
INSERT INTO mydb.private.sharing_access VALUES
  ('GROUP_1', CURRENT_ACCOUNT()),   -- provider itself
  ('GROUP_2', 'CONSUMER_ACCT');     -- uppercase, quoted

CREATE SECURE VIEW mydb.public.paid_data AS
SELECT d.name, d.trade_date, d.price
FROM mydb.private.sensitive_data d
JOIN mydb.private.sharing_access a
  ON d.access_id = a.access_id
 AND a.snowflake_account = CURRENT_ACCOUNT();
```
   Do **not** use `CURRENT_USER()` / `CURRENT_ROLE()` in shared secure objects: in the consumer account they return the consumer's values, which mean nothing to the provider. Row access policies on shared tables can use the same idea (`CURRENT_ACCOUNT()` inside the policy).
3. **Secure UDFs** to expose computed results without revealing logic or raw data (e.g. return a match count, not the records).
4. **Database roles** to give consumers different subsets inside one share.
5. **Masking / row access / aggregation / projection policies** on provider objects stay enforced for consumers. Clean rooms combine templates with such policies.
6. **Cluster large base tables** behind shared secure views (secure views limit some optimizations).
7. **Revoke** is immediate: `ALTER SHARE s REMOVE ACCOUNTS = ...` or `REVOKE ... FROM SHARE`.

---

## 2.2.5 Special cases

### Sharing semantic views
```sql
CREATE SHARE sv_share;
GRANT USAGE ON DATABASE sales_db TO SHARE sv_share;
GRANT USAGE ON SCHEMA sales_db.gold TO SHARE sv_share;
GRANT REFERENCES ON SEMANTIC VIEW sales_db.gold.sales_sv TO SHARE sv_share;
GRANT SELECT     ON SEMANTIC VIEW sales_db.gold.sales_sv TO SHARE sv_share;
-- the underlying tables must be shared too
GRANT SELECT ON TABLE sales_db.gold.fact_orders TO SHARE sv_share;
GRANT SELECT ON TABLE sales_db.gold.dim_branch  TO SHARE sv_share;
```
- Supported in private listings, Marketplace listings and organizational listings.
- Sharing a **Cortex Agent** requires sharing its semantic views (and other tools) too; linked objects must be in the same database as the agent; new tools added later must be granted manually.

### Sharing open table format (Iceberg) data
- Same region: Iceberg tables can be granted to shares like other tables (consumer engine reads via the provider's external volume).
- Cross-region: **listing + auto-fulfillment**. Snowflake reads the external volume and creates a **Snowflake-managed Iceberg copy** in each target region; provider pays egress, storage and compute. Works for Snowflake-managed and externally managed Iceberg, Delta, and CLD tables on Iceberg REST catalogs (share the tables, not the CLD; query each CLD table once before sharing). Catalog integrations/external volumes with private connectivity are not supported for this.
- Replication route: only **Snowflake-managed** Iceberg tables replicate; target needs a storage location in its region.
- Non-Snowflake consumers: open data sharing, Snowflake-managed Iceberg only.

### Declarative sharing for Native Apps
- In a Native App, the manifest can declare a **`shared_content`** section: the framework handles grants and versioning, **no proxy views**, no GRANT statements in the setup script. Supports tables, dynamic tables, secure views, **semantic views** and **Cortex Search services** (the latter two cannot be exposed through the old grant/proxy-view path).
- Use the manifest for provider-side content read at query time; use the setup script for logic that must run in the consumer account (SPCS, external access).
- `manifest_version: 2` enables automated granting of privileges in apps.
- **Before vs. today**: the standalone **Declarative Sharing** product (DATA application packages, workspaces/notebooks as data products) is now marked **deprecated** in the docs ("Don't use it for new listings"). The docs now recommend a **Secure Share listing** for data, semantic views, Cortex Agents or secure UDFs, and a **Native App** for data plus code. The exam objective still lists "Declarative sharing for Native Apps": know that it shares content through the manifest, runs in the consumer account (consumer pays compute), supports app roles, and is distributed via listings.

### Data Clean Rooms
- Collaboration defined in YAML: **owner**, **data providers**, **analysis runners**. **Templates** (JinjaSQL) define allowed queries; **data offerings** are live views of provider data with column exposure and policies; optional free-form SQL and **activation** (write results to a collaborator's account).
- Data providers need **Enterprise Edition**; owner and analysis runners can be Standard. No trial accounts. Cross-region collaborators must enable Cross-Cloud Auto-Fulfillment.
- Use when partners join on overlapping customers (advertiser + publisher) and neither may see the other's raw rows. Differential privacy is available as an additional protection.
- **Before vs. today**: older material describes DCR as a Native App with provider/consumer roles and a web app + developer API; the current docs use the Collaboration API with owner/provider/analysis-runner roles. The concept tested is the same.

---

## Checklist and common traps

- [ ] **Direct share = same region only.** Cross-region/cross-cloud → listing with Cross-Cloud Auto-Fulfillment, or replication group (`OBJECT_TYPES = DATABASES, SHARES`) + share in a secondary account.
- [ ] Auto-fulfillment is enabled by **ORGADMIN** (`SYSTEM$ENABLE_GLOBAL_DATA_SHARING_FOR_ACCOUNT`), managed with `MANAGE LISTING AUTO FULFILLMENT`; provider pays; not on trial accounts.
- [ ] **Hybrid tables cannot be shared or replicated**, have no streams, no dynamic tables, no Fail-safe. PK mandatory, constraints enforced, FKs only within the same database, 2 TB per database.
- [ ] Standard tables: PK/UK/FK are **informational**, only NOT NULL enforced. Use **RELY** for join elimination.
- [ ] **Interactive tables**: CTAS + mandatory `CLUSTER BY`, no DML except INSERT OVERWRITE, queried through interactive warehouses with a **5-second** limit and a fallback warehouse.
- [ ] **Externally managed Iceberg**: no replication, cloning or clustering. Snowflake-managed Iceberg: full features including replication.
- [ ] External engines via Horizon REST catalog: **only Snowflake-managed Iceberg** tables. Open data sharing to non-Snowflake consumers: also only Snowflake-managed Iceberg.
- [ ] Catalog-linked database = auto-discovery of many remote tables; remote RBAC not synced; no replication/cloning.
- [ ] Transient/temporary: no Fail-safe, Time Travel max 1 day. Transient database ⇒ all its tables transient. Table type cannot be changed later.
- [ ] Structured types: not in dynamic, hybrid or external tables; MAP key only VARCHAR or integer NUMBER; no TRY_CAST.
- [ ] Semantic view privileges: **SELECT** to query (and for Agents), **REFERENCES** to see definition / import. When sharing, grant both on the semantic view **and SELECT on the underlying tables**.
- [ ] `AI_QUESTION_CATEGORIZATION` (not filters, not `AI_SQL_GENERATION`) is where you tell Cortex Analyst which questions to reject.
- [ ] `SECURE_OBJECTS_ONLY = FALSE` is one-way. Without it, only secure objects can be granted.
- [ ] Multi-database secure view in a share → `GRANT REFERENCE_USAGE ON DATABASE` for each other database, before granting the view; **not possible via database role**.
- [ ] Shared database roles: no future grants. Consumer uses `GRANT DATABASE ROLE` instead of `IMPORTED PRIVILEGES` for fine-grained access.
- [ ] Business Critical → lower edition is blocked by default: `SHARE_RESTRICTIONS = FALSE` + `OVERRIDE SHARE RESTRICTIONS`.
- [ ] Per-consumer filtering: secure view (or row access policy) with **`CURRENT_ACCOUNT()`** and a mapping table. Never `CURRENT_USER`/`CURRENT_ROLE`. Test with `SIMULATED_DATA_SHARING_CONSUMER` (not for secure UDFs).
- [ ] Reader accounts: provider pays, max 75 by default, no DML/loading, cannot re-share; put resource monitors on them.
- [ ] Consumers: one database per share, read-only, no clone, no Time Travel on shared data, no re-share.
- [ ] Clean rooms: data provider needs Enterprise; use for privacy-preserving joins with partners, not for simple one-way distribution.
- [ ] Data Exchange = invite-only group with an admin account (enabled through Support). Marketplace = public. Organizational listing = inside your org.
- [ ] Dynamic tables: min lag 60 s, `DOWNSTREAM` for intermediate tables, no stored procedures/external functions in the definition. Dynamic Iceberg tables keep gold in open format.
- [ ] Declarative sharing in Native Apps: `shared_content` in the manifest, no proxy views, can share semantic views and Cortex Search services.

---

## Sources

Verified on 22 Dec 2026:
- https://docs.snowflake.com/en/user-guide/data-sharing-intro
- https://docs.snowflake.com/en/sql-reference/sql/create-share
- https://docs.snowflake.com/en/user-guide/data-sharing-provider
- https://docs.snowflake.com/en/user-guide/data-sharing-mutiple-db
- https://docs.snowflake.com/en/user-guide/data-sharing-secure-views
- https://docs.snowflake.com/en/user-guide/data-sharing-reader-create
- https://docs.snowflake.com/en/user-guide/secure-data-sharing-across-regions-platforms
- https://docs.snowflake.com/en/collaboration/provider-listings-auto-fulfillment
- https://docs.snowflake.com/en/collaboration/provider-listings-auto-fulfillment-manage-privileges
- https://docs.snowflake.com/en/collaboration/use-auto-fulfillment-with-open-table-formats
- https://docs.snowflake.com/en/collaboration/collaboration-listings-about
- https://docs.snowflake.com/en/user-guide/data-exchange
- https://docs.snowflake.com/en/user-guide/cleanrooms/introduction
- https://docs.snowflake.com/en/user-guide/open-data-sharing
- https://docs.snowflake.com/en/user-guide/views-semantic/overview
- https://docs.snowflake.com/en/user-guide/views-semantic/sharing-semantic-views
- https://docs.snowflake.com/en/sql-reference/sql/create-semantic-view
- https://docs.snowflake.com/en/developer-guide/declarative-sharing/about
- https://docs.snowflake.com/en/developer-guide/native-apps/sharing-manifest-about
- https://docs.snowflake.com/en/user-guide/tables-iceberg
- https://docs.snowflake.com/en/user-guide/tables-iceberg-catalog-linked-database
- https://docs.snowflake.com/en/user-guide/tables-iceberg-query-using-external-query-engine-snowflake-horizon
- https://docs.snowflake.com/en/user-guide/snowflake-horizon
- https://docs.snowflake.com/en/user-guide/dynamic-tables-about
- https://docs.snowflake.com/en/user-guide/tables-hybrid-limitations
- https://docs.snowflake.com/en/sql-reference/sql/create-hybrid-table
- https://docs.snowflake.com/en/user-guide/interactive
- https://docs.snowflake.com/en/user-guide/tables-temp-transient
- https://docs.snowflake.com/en/user-guide/join-elimination
- https://docs.snowflake.com/en/sql-reference/data-types-structured
- https://docs.snowflake.com/en/sql-reference/data-types-user-defined

From general knowledge, not re-fetched today: external table syntax (`AUTO_REFRESH`, `PARTITION BY`, `METADATA$FILENAME`), `INITIALIZE` on dynamic tables, `CREATE DYNAMIC ICEBERG TABLE`, consumer privileges `IMPORT SHARE`, consumer limits (no clone / Time Travel / re-share), multi-table INSERT for Data Vault.
