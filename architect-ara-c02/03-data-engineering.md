# 3.0 Data Engineering (ARA-C02, 20 %)

> Objectives **3.1 Determine data loading or unloading solutions**, **3.2 Outline key tools in the Snowflake ecosystem**, **3.3 Determine data transformation solutions**.
> Verified against docs.snowflake.com on 22 Dec 2026. Anything that could not be verified is marked **(unverified)**.
> Quiz: `data/d3.json` (36 questions, 38 flashcards).

---

## Contents

1. [3.1 Loading and unloading](#31-loading-and-unloading)
   - 1.1 Data sources map
   - 1.2 Ingestion decision table
   - 1.3 Batch COPY INTO
   - 1.4 Snowpipe
   - 1.5 Snowpipe Streaming (classic vs high-performance)
   - 1.6 External tables
   - 1.7 Iceberg tables (managed vs externally managed)
   - 1.8 Dynamic tables (as an ingestion/processing layer)
   - 1.9 Hybrid tables
   - 1.10 Interactive tables
   - 1.11 Openflow
   - 1.12 Snowpark Connect for Spark
   - 1.13 Preprocessing, backfill, incremental vs full
   - 1.14 Data quality enforcement
   - 1.15 Architecture changes: schema detection, schema evolution, source changes, storage lifecycle policies
   - 1.16 Unloading
2. [3.2 Tools in the ecosystem](#32-tools-in-the-ecosystem)
3. [3.3 Transformation](#33-transformation)
4. [Checklist and common traps](#checklist-and-common-traps)
5. [Sources](#sources)

---

# 3.1 Loading and unloading

## 1.1 Data sources map

| Source type | Typical shape | First-choice Snowflake path | Alternatives |
|---|---|---|---|
| **Data at rest** – files landing in S3/GCS/Azure | CSV, JSON, Parquet, Avro, ORC, XML | Snowpipe auto-ingest (continuous) or scheduled `COPY INTO` (batch) | External table / Iceberg if data must stay in the lake |
| **Data in motion** – events, IoT, clickstream | Rows/messages, no files | Snowpipe Streaming (SDK) or Kafka connector v4 | Openflow Kafka/Kinesis connector |
| **External formats in a lake** | Parquet/Iceberg/Delta | Iceberg tables (managed or catalog-linked), external tables | Delta Direct (externally managed Iceberg over Delta) |
| **OLTP/RDBMS** (Oracle, SQL Server, PostgreSQL, MySQL) | CDC | Openflow database CDC connectors (Oracle GA 27 Feb 2026) | Partner ELT tools (Fivetran, Qlik…), files + Snowpipe |
| **SaaS / APIs** | REST/JSON | Openflow SaaS connectors, Native App connectors (ServiceNow, Google Analytics), zero-copy (Salesforce, SAP BDC) | Python stored procedure + external access integration, scheduled with a task |
| **Operational serving inside Snowflake** | Single-row lookups/writes | Hybrid tables (Unistore) | Snowflake Postgres (out of scope of this guide) |

**Data at rest vs in motion:** files = batch semantics (load metadata, file-level dedup); streams of rows = row-level semantics (channels, offset tokens). An exam scenario that says "data must be queryable within seconds" rules out file-based paths (Snowpipe latency is typically about a minute, not guaranteed).

## 1.2 Ingestion decision table

| Requirement | Batch `COPY INTO` | Snowpipe | Snowpipe Streaming (HP) | Openflow | External / Iceberg table |
|---|---|---|---|---|---|
| Input | Staged files | Staged files | Rows via SDK / Kafka connector | Connectors to DBs, SaaS, files, streams | Files stay in the lake |
| Latency | Schedule (minutes–hours) | ~1 min, not guaranteed | As low as ~5 s | Near real-time (CDC) or scheduled | Query-time (no load) |
| Compute | User warehouse | Serverless | Serverless (pipe) | SPCS runtime (Snowflake deployment) or your cloud (BYOC) | Warehouse at query time |
| Billing | Warehouse credits | **Fixed credits per GB** loaded | **Credits per uncompressed GB** ingested | Deployment uptime + compute (SPCS) / your infra (BYOC) | Warehouse; storage billed by cloud provider |
| Dedup | Load metadata 64 days | Pipe load metadata 14 days | Named channels: offset tokens (exactly-once per channel) | Connector state | n/a |
| Best for | Initial/historical loads, large backfills, predictable windows | Continuous micro-batches of files | Kafka/IoT/app events, seconds latency | OLTP CDC, unstructured docs, SaaS without custom code | Data that must remain open format / shared with other engines |

Rule of thumb: **files → Snowpipe/COPY; rows → Snowpipe Streaming; source systems (CDC/SaaS) → Openflow; keep in lake → Iceberg.**

## 1.3 Batch COPY INTO

What: bulk load from an internal (user `@~`, table `@%t`, named) or external stage with a user warehouse.

```sql
CREATE FILE FORMAT ff_parquet TYPE = PARQUET;

CREATE STAGE raw_stage
  URL = 's3://acme-raw/orders/'
  STORAGE_INTEGRATION = s3_int          -- no keys in SQL
  FILE_FORMAT = ff_parquet;

COPY INTO raw.orders
  FROM @raw_stage
  PATTERN = '.*2026-12-.*[.]parquet'
  MATCH_BY_COLUMN_NAME = CASE_INSENSITIVE  -- map by column name, not position
  ON_ERROR = ABORT_STATEMENT                -- default for COPY; Snowpipe default is SKIP_FILE
  PURGE = FALSE;

-- dry run: return errors without loading
COPY INTO raw.orders FROM @raw_stage VALIDATION_MODE = RETURN_ERRORS;
```

Key points:
- **Load metadata** on the table for **64 days** → files already loaded are skipped. `FORCE = TRUE` reloads (duplicates!). `LOAD_UNCERTAIN_FILES = TRUE` for files older than 64 days whose status is unknown.
- **File sizing:** aim for **~100–250 MB compressed**; many tiny files waste overhead, one huge file cannot be parallelised.
- **Transformations during load** (`COPY INTO t FROM (SELECT $1:id, ... FROM @stage)`): column reordering, casting, omission, `METADATA$FILENAME` etc.; no joins/aggregations (do those after load).
- `PUT` uploads local files to an internal stage (SnowSQL / Snowflake CLI / drivers – not Snowsight worksheets). Snowsight "Load data" UI is for small ad-hoc files.
- Warehouse sizing: one warehouse thread per file – more files of the right size parallelise better than a bigger warehouse with few files.

## 1.4 Snowpipe

What: serverless, continuous COPY defined in a `PIPE`.

```sql
CREATE PIPE raw.orders_pipe
  AUTO_INGEST = TRUE                         -- event notifications trigger loads
  ERROR_INTEGRATION = sn_err_int             -- error notifications (SNS / Pub/Sub / Event Grid)
AS
COPY INTO raw.orders FROM @raw_stage
  MATCH_BY_COLUMN_NAME = CASE_INSENSITIVE;

SHOW PIPES;                         -- notification_channel = SQS ARN for S3
SELECT SYSTEM$PIPE_STATUS('raw.orders_pipe');
ALTER PIPE raw.orders_pipe REFRESH; -- queue files already in the stage (recent ones only)
```

| Aspect | Detail |
|---|---|
| Triggering | **Auto-ingest**: cloud event notifications (S3 → SQS queue owned by Snowflake; GCS → Pub/Sub via notification integration; Azure → Event Grid via notification integration). **REST API** (`AUTO_INGEST = FALSE`, default): your app calls `insertFiles` with file names (key-pair auth). |
| Load metadata | **14 days** on the pipe (vs 64 days for COPY on the table). A re-staged file with the same name is ignored even if changed; after expiry it can load again → duplicates. |
| Ordering | **Not guaranteed** – "generally loads older files first". Don't design logic that relies on file order. |
| ON_ERROR | Default **SKIP_FILE**. Error notifications: one per failed file; with `CONTINUE` only for files with zero rows loaded. |
| Cost | **Fixed credits per GB** loaded (text files by uncompressed size, Parquet/Avro/ORC by stored size), no warehouse, no per-file fee (current docs). |
| Monitoring | `SYSTEM$PIPE_STATUS`, `COPY_HISTORY`, `PIPE_USAGE_HISTORY`, event table events ("Monitor events for Snowpipe"). |
| Privileges | Pipe owner role needs USAGE on stage/integration, INSERT+SELECT on target table; with schema evolution, EVOLVE SCHEMA or OWNERSHIP on the table. To pause: `ALTER PIPE ... SET PIPE_EXECUTION_PAUSED = TRUE`. |

Use cases: files arrive continuously from an app/export; latency "minutes" acceptable; no warehouse management wanted.
Not for: sub-10-second latency (→ Streaming), hybrid tables (not supported), heavy transformations (→ dynamic tables downstream).

## 1.5 Snowpipe Streaming

What: row-level ingestion via SDK – no files, no stage. Two architectures:

| | **Classic** | **High-performance (HP)** – recommended for new work |
|---|---|---|
| SDK | Java Ingest SDK (`snowflake-ingest-java`) | New SDKs: Java, Python, C++, Node.js (Rust core) |
| Server object | Writes directly to table via channels | **PIPE object** (named or **default pipe**) – server-side transformations, validation, pre-clustering |
| Channels | Client opens channels, offset tokens | **Elastic channels** (at-least-once, no ordering, no coordination) or **Named channels** (ordered, **exactly-once per channel** via offset tokens – Kafka partitions, CDC) |
| Billing | Serverless compute + **active client connections** | **Flat credits per uncompressed GB** ingested |
| Throughput / latency | Lower | Up to **20 GB/s per table**, ingest-to-query **as low as ~5 s** (~30 s for external engines reading managed Iceberg) |
| Iceberg | Snowflake-managed Iceberg **v2 only**, SDK ≥ 3.0.0, `ENABLE_ICEBERG_STREAMING=true` in profile.json, default `MAX_CLIENT_LAG` 30 s for Iceberg (1 s standard) | Snowflake-managed Iceberg **v2 and v3**, both channel types |
| Schema evolution | Limited | Supported for standard and managed Iceberg (new top-level columns) |

Exactly-once pattern (named channel): the client writes rows with an **offset token** (e.g., Kafka offset). After a restart, it asks the channel for the latest committed offset token and resumes from there → no gaps, no duplicates.

Use cases: Kafka (connector v4), IoT, app telemetry, CDC streams, "queryable within seconds", 50k events/s (→ Snowpipe Streaming into a **Snowflake-managed Iceberg** table + dynamic tables for joins/dedup).

## 1.6 External tables

What: read-only table over files in an external stage; data stays in the lake.

```sql
CREATE EXTERNAL TABLE ext.clicks (
  event_date DATE AS TO_DATE(SPLIT_PART(METADATA$FILENAME, '/', 3)),  -- partition column from path
  payload VARIANT AS (VALUE)
)
PARTITION BY (event_date)
LOCATION = @lake_stage/clicks/
AUTO_REFRESH = TRUE            -- metadata refresh via cloud event notifications
FILE_FORMAT = (TYPE = PARQUET);
```

- Columns are expressions over `VALUE` (VARIANT) and `METADATA$FILENAME`. Partition columns are critical for pruning.
- Read-only; only **insert-only streams**; materialized views on external tables are allowed (to speed up queries).
- Today prefer **Iceberg tables** for lake data (better performance, writes, Time Travel for managed). External tables remain for raw file formats (CSV/JSON) or legacy designs.

## 1.7 Iceberg tables – managed vs externally managed

| | **Snowflake-managed** (`CATALOG = 'SNOWFLAKE'`) | **Externally managed** (catalog integration: Glue, REST/Open Catalog/Polaris, object store, Delta) |
|---|---|---|
| Writes | Snowflake read/write; third-party engines **cannot write** | Snowflake writes only for REST and Glue catalogs (otherwise read-only) |
| Maintenance | Snowflake does compaction, snapshot expiry | None – external owner |
| Clustering | Yes | No |
| Replication | Yes | No |
| Streams | Standard + append-only | **Insert-only** only (standard for externally managed v3) |
| Fail-safe | Only on Snowflake storage | No Fail-safe on customer storage |
| Storage billing | Your cloud provider bills storage on your external volume (Snowflake bills if Snowflake storage is used) | Your cloud provider |
| External engine read via Horizon Catalog | **Yes** (Iceberg REST) | No |

```sql
CREATE EXTERNAL VOLUME ev_lake
  STORAGE_LOCATIONS = ((NAME = 'eu' STORAGE_PROVIDER = 'S3'
    STORAGE_BASE_URL = 's3://acme-lake/' STORAGE_AWS_ROLE_ARN = 'arn:aws:iam::123:role/sf'));

CREATE ICEBERG TABLE lake.events (id NUMBER, ts TIMESTAMP_NTZ, payload VARIANT)
  CATALOG = 'SNOWFLAKE'
  EXTERNAL_VOLUME = 'ev_lake'
  BASE_LOCATION = 'events/';
```

- **Catalog-linked database**: auto-discovers namespaces/tables from a REST or Glue catalog (externally managed tables).
- Requirement "Iceberg in customer-managed S3, Spark must read it, Snowflake must write and maintain" → **Snowflake-managed Iceberg on an external volume**, external engines read through **Horizon Catalog**.
- Requirement "Spark/EMR writes, Snowflake reads" → **externally managed** via catalog integration (auto-refresh).

## 1.8 Dynamic tables (ingestion/processing angle)

Declarative pipeline step: define the result with `SELECT`, Snowflake keeps it fresh within `TARGET_LAG`.

```sql
CREATE OR REPLACE DYNAMIC TABLE silver.orders_enriched
  TARGET_LAG = '5 minutes'          -- or DOWNSTREAM; minimum 60 seconds
  WAREHOUSE = transform_wh          -- required
  INITIALIZATION_WAREHOUSE = big_wh -- optional, for (re)initialisation
  REFRESH_MODE = INCREMENTAL        -- AUTO | FULL | INCREMENTAL | ADAPTIVE | CUSTOM_INCREMENTAL
  INITIALIZE = ON_CREATE            -- or ON_SCHEDULE
AS
SELECT o.order_id, o.amount, p.category
FROM bronze.orders o JOIN dim.products p ON o.product_id = p.product_id
QUALIFY ROW_NUMBER() OVER (PARTITION BY o.order_id ORDER BY o.ingested_at DESC) = 1;
```

| Parameter | Meaning / trap |
|---|---|
| `TARGET_LAG` | Max staleness vs base tables. `DOWNSTREAM` = refresh only when a dependent DT needs it. Downstream lag must be ≥ upstream. Min 60 s. |
| `REFRESH_MODE` | **AUTO** (default) resolves **once at creation** to ADAPTIVE or FULL (CUSTOM_INCREMENTAL if `REFRESH USING`). **INCREMENTAL** fails at creation if unsupported constructs. **ADAPTIVE** = incremental, reinitialises when cheaper (recommended for incrementalizable workloads). **FULL** = recompute every time. **Cannot be changed by ALTER** – use CREATE OR REPLACE / CREATE OR ALTER. Check `refresh_mode_reason` in SHOW DYNAMIC TABLES. |
| Incremental blockers | EXCEPT/INTERSECT, exact percentiles/median (PERCENTILE_CONT, MEDIAN) and others → FULL. UDFs, external functions and Cortex AI functions are expensive to re-execute. |
| `FROZEN WHERE (expr)` (legacy `IMMUTABLE WHERE`) | Marks a region of the result that will never be recomputed (e.g., data older than 1 day) – saves cost, protects history. |
| `BACKFILL FROM <table>` | Seed frozen region / initial population from an existing table (migration from a legacy table without recomputing history). |
| `SCHEDULER = DISABLE` | No background refresh; refresh manually `ALTER DYNAMIC TABLE … REFRESH` (no TARGET_LAG then). |

**Custom incremental** (`REFRESH_MODE = CUSTOM_INCREMENTAL`): you write the incremental DML yourself, typically reading `CHANGES()` from sources (change tracking required).

```sql
CREATE DYNAMIC TABLE gold.balance (account_id NUMBER, balance NUMBER)   -- explicit column list required
  TARGET_LAG = '10 minutes'
  WAREHOUSE = transform_wh
  REFRESH_MODE = CUSTOM_INCREMENTAL
  REFRESH USING (
    MERGE INTO SELF t
    USING ( ... SELECT ... FROM silver.tx CHANGES(INFORMATION => DEFAULT) ... ) s  -- body sketch (unverified exact form)
    ON t.account_id = s.account_id
    WHEN MATCHED THEN UPDATE SET balance = t.balance + s.delta
    WHEN NOT MATCHED THEN INSERT VALUES (s.account_id, s.delta)
  );
```
Allowed forms: `MERGE INTO SELF`, `INSERT INTO SELF`, `INSERT OVERWRITE INTO SELF … DELETING WHERE`; one DML statement; `START AT (...)` only with CUSTOM_INCREMENTAL + BACKFILL FROM.

**Dynamic Iceberg tables**: `CREATE DYNAMIC ICEBERG TABLE … EXTERNAL_VOLUME = '…' CATALOG = 'SNOWFLAKE' BASE_LOCATION = '…'` – output is always Snowflake-managed Iceberg; external volume/catalog can't be changed by CREATE OR ALTER.

Monitoring: `DYNAMIC_TABLE_REFRESH_HISTORY`, `DYNAMIC_TABLE_GRAPH_HISTORY`, Snowsight graph. Privileges: CREATE DYNAMIC TABLE on schema, SELECT on sources, USAGE on warehouse; OPERATE to refresh/suspend.

## 1.9 Hybrid tables

Row store + columnar copy for **OLTP-style point reads/writes** with enforced **PRIMARY KEY** (required), UNIQUE, FOREIGN KEY, secondary indexes, row-level locking.

```sql
CREATE HYBRID TABLE app.orders (
  order_id NUMBER PRIMARY KEY,
  customer_id NUMBER NOT NULL,
  status VARCHAR,
  INDEX idx_cust (customer_id)
);
```

Limits to remember: **2 TB per database**, ~**16,000 ops/s** per database (80/20 read/write), max 200 DBs with hybrid tables per account; **not supported**: clustering keys, data sharing, **dynamic tables, materialized views, streams, Snowpipe, Snowpipe Streaming**, replication, QAS, SOS, Fail-safe, UNDROP; COPY supports only `ON_ERROR = ABORT_STATEMENT`; Time Travel AT only by TIMESTAMP; not transient/temporary; not in SnowGov regions/trials.
Use cases: application state, lookups by key, orchestration metadata, low-latency serving within Snowflake. Not for: high-volume analytic ingestion.

## 1.10 Interactive tables (sub-second analytics)

Specialised tables queried through **interactive warehouses** for low-latency, high-concurrency dashboards/APIs.

```sql
CREATE INTERACTIVE TABLE serving.orders
  CLUSTER BY (customer_id)          -- required
  TARGET_LAG = '5 minutes'          -- optional auto-refresh (min 60 s), needs WAREHOUSE
  WAREHOUSE = std_wh
AS SELECT * FROM silver.orders;     -- create on a standard warehouse

CREATE INTERACTIVE WAREHOUSE dash_wh;  -- attach up to 100 tables for cache warming
```

- No UPDATE/DELETE (only INSERT OVERWRITE) → change the source and let refresh propagate; no column add/drop; no streams or dynamic tables on top; no Fail-safe.
- Interactive warehouse: query timeout **5 s** (longer queries retry on a fallback standard warehouse); auto-suspend min **1 hour**; billing min 1 hour per resume; resize only when suspended.
- GA status and edition: (unverified).

## 1.11 Openflow

Managed integration service built on **Apache NiFi**; batch and streaming; structured + unstructured.

| Deployment | Where data plane runs | Cost |
|---|---|---|
| **Snowflake deployment** | Snowpark Container Services | Deployment uptime + compute |
| **BYOC** | Your cloud VPC (Snowflake runs control plane) | Your infra + Snowflake ingestion |

Connectors: DB CDC (**Oracle – GA 27 Feb 2026, CDC via XStream, bring-your-own Oracle license with XStream entitlement**, SQL Server CT/CDC, PostgreSQL, MySQL, MongoDB); streaming (Kafka, Kinesis); unstructured (SharePoint, Google Drive, Box – feeding Cortex Search/AI); SaaS (Salesforce Bulk API, Workday, Jira, HubSpot, Google Ads, Meta Ads, LinkedIn Ads…). Runtimes isolate teams/environments. Auth: Snowflake Managed Token (default), key-pair for BYOC.
Choose Openflow when: "replicate Oracle/SQL Server changes in near real time without third-party tool", "ingest SharePoint documents for an AI assistant", "minimize custom code". Choose BYOC when data must not leave the customer's network before landing.

## 1.12 Snowpark Connect for Spark

Runs existing **PySpark / Spark SQL / Scala / Java DataFrame** code on Snowflake warehouses via the **Spark Connect** protocol (Spark 3.4+ client-server). No Spark cluster to manage; submit batch jobs with **Snowpark Submit**. Known differences from Apache Spark exist (RDD API is not supported – check "known differences"). Versus **Spark Connector**: the Spark Connector moves data between a *Spark cluster you run* and Snowflake (with pushdown); Snowpark Connect *replaces the cluster*. GA status (unverified).

## 1.13 Preprocessing, backfill, incremental vs full

| Pattern | Design |
|---|---|
| **Medallion / staging layers** | Bronze (raw VARIANT/landing, transient) → Silver (typed, deduped) → Gold (marts). |
| **Preprocessing before load** | Compress, split to 100–250 MB, convert to Parquet; for streaming use pipe transformations (HP). |
| **Backfill historical + continuous new data** | One-off `COPY INTO` (big warehouse, then suspend) for history + Snowpipe/Streaming for new data into the same table. Snowpipe load metadata (14 d) and COPY (64 d) prevent double loads only within their windows – use `PATTERN`/folders to separate history from live. For DTs: `BACKFILL FROM` + `FROZEN WHERE`. |
| **Incremental** | Streams + tasks MERGE, dynamic tables INCREMENTAL/ADAPTIVE, dbt incremental models; cost ∝ change volume. |
| **Full** | `INSERT OVERWRITE`, CTAS swap (`ALTER TABLE … SWAP WITH`), DT FULL; simpler, right when most rows change or logic isn't incrementalizable. |
| **Idempotency** | MERGE on business key; dedup with `QUALIFY ROW_NUMBER()`; avoid `FORCE = TRUE`. |

## 1.14 Data quality enforcement

| Layer | Mechanism |
|---|---|
| Load time | `ON_ERROR`, `VALIDATION_MODE`, NOT NULL (only enforced constraint on standard tables; PK/UK/FK are informational), file format options, HP Snowpipe Streaming server-side validation + error tables |
| Continuous monitoring | **Data metric functions (DMFs)** – system DMFs (NULL_COUNT, DUPLICATE_COUNT, ROW_COUNT, FRESHNESS…) and custom DMFs + **expectations**; schedule (default hourly, or trigger on changes); **Enterprise Edition**; serverless billing ("Data Quality Monitoring"); 50,000 associations per account; not on hybrid tables/streams/shared objects |
| Pipeline | Quarantine table pattern, dbt tests, DT with `WHERE` filters, task finalizer sending alert |
| Hybrid tables | Enforced PK/UK/FK |

```sql
ALTER TABLE silver.orders SET DATA_METRIC_SCHEDULE = 'TRIGGER_ON_CHANGES';
ALTER TABLE silver.orders ADD DATA METRIC FUNCTION SNOWFLAKE.CORE.NULL_COUNT ON (customer_id);
```

## 1.15 Architecture changes

### Schema detection
```sql
SELECT * FROM TABLE(INFER_SCHEMA(LOCATION => '@raw_stage', FILE_FORMAT => 'ff_parquet'));

CREATE TABLE raw.orders USING TEMPLATE (
  SELECT ARRAY_AGG(OBJECT_CONSTRUCT(*))
  FROM TABLE(INFER_SCHEMA(LOCATION => '@raw_stage', FILE_FORMAT => 'ff_parquet')));
```
INFER_SCHEMA works for Parquet, Avro, ORC, JSON and CSV (CSV needs `PARSE_HEADER = TRUE` in the file format).

### Schema evolution
```sql
ALTER TABLE raw.orders SET ENABLE_SCHEMA_EVOLUTION = TRUE;
GRANT EVOLVE SCHEMA ON TABLE raw.orders TO ROLE loader;  -- or OWNERSHIP
```
- Adds **new columns** and **drops NOT NULL** on columns missing in new files; nested structured columns with `INFER_NESTED_TYPES`. Never changes existing column types.
- Requires **`MATCH_BY_COLUMN_NAME`**; for CSV with `PARSE_HEADER`, `ERROR_ON_COLUMN_COUNT_MISMATCH = FALSE`.
- Limit: one COPY adds max **100 columns** or applies one schema change (Snowpipe keeps going). Not via INSERT, not in tasks.
- Supported: COPY, Snowpipe, Snowpipe Streaming HP (standard + managed Iceberg, top-level columns), classic Streaming/Kafka limited.
- With Snowpipe, the **pipe owner** role needs EVOLVE SCHEMA / OWNERSHIP.

### Data source changes
- Land raw as **VARIANT** (schema-on-read) to absorb drift; use schema evolution for typed bronze.
- Column renamed upstream → schema evolution adds a new column, old one goes NULL; handle in silver (COALESCE) – evolution doesn't rename.
- Source moves bucket/account → new stage/storage integration, `ALTER PIPE … REFRESH`; change auto-ingest notifications.
- Source system replaced (e.g., Oracle → Openflow CDC) → reconcile with backfill + cutover; keep idempotent merges.

### Storage lifecycle policies
Schema-level policy that **expires (deletes)** or **archives** rows matching a condition; runs daily on shared compute.

```sql
CREATE STORAGE LIFECYCLE POLICY slp_old_events
  AS (event_ts TIMESTAMP)
  RETURNS BOOLEAN -> event_ts < DATEADD(DAY, -365, CURRENT_TIMESTAMP())
  ARCHIVE_TIER = COOL          -- COOL (min 90 days) | COLD (min 180 days, ~1/4 cost, retrieval up to 48 h)
  ARCHIVE_FOR_DAYS = 365;      -- omit tier/days = delete without archiving
-- attach with ALTER TABLE (exact clause: see ALTER TABLE reference) (unverified syntax: ADD STORAGE LIFECYCLE POLICY … ON (event_ts))
CREATE TABLE restored FROM ARCHIVE OF raw.events WHERE event_ts >= '2025-01-01';  -- retrieve
```
- Works on standard, transient, dynamic and non-auto-refresh interactive tables. Archived rows **cannot be queried directly**. COLD only on AWS/GCP. Tier fixed for the table's life.
- Policies replicate but don't run on secondary; archived data doesn't replicate; clones don't inherit the policy.
- UPDATE/DELETE/MERGE locked during a run; INSERT/COPY continue.
- Privilege: CREATE STORAGE LIFECYCLE POLICY on schema. Lifecycle policies do **not** export data to Iceberg.

## 1.16 Unloading

```sql
COPY INTO @export_stage/sales/
FROM (SELECT * FROM gold.sales WHERE sale_date >= '2026-01-01')
PARTITION BY ('date=' || TO_VARCHAR(sale_date))   -- Hive-style folders
FILE_FORMAT = (TYPE = PARQUET)
HEADER = TRUE                                      -- real column names in Parquet
MAX_FILE_SIZE = 268435456;                         -- default 16 MB, max 5 GB
```

| Option | Fact |
|---|---|
| Formats | **CSV, JSON, Parquet** only (no Avro/ORC/XML). JSON only from **VARIANT** columns. |
| `SINGLE = TRUE` | One file (named `data`), limited by MAX_FILE_SIZE (max 5 GB). |
| `PARTITION BY` | Any string expression; `INCLUDE_QUERY_ID` forced TRUE; `OVERWRITE` not supported with it. Partition on dates/booleans, not sensitive values. |
| `OVERWRITE` | Doesn't delete non-matching old files. |
| `DETAILED_OUTPUT` | One output row per file. |
| Security | Prefer storage integration + named stage. Account params **`PREVENT_UNLOAD_TO_INLINE_URL`** (block ad-hoc URLs/credentials) and **`PREVENT_UNLOAD_TO_INTERNAL_STAGES`** (data-exfiltration control). Direct URI unload not supported with outbound private connectivity – use a stage. |
| Then | `GET` downloads from internal stage (SnowSQL/CLI/drivers). |

Alternatives to unloading: Secure Data Sharing (no copy), Iceberg tables readable by other engines, reader accounts.

---

# 3.2 Tools in the ecosystem

## 2.1 Connectors

| Tool | How it works | Key facts / traps |
|---|---|---|
| **Kafka connector v4** (recommended) | Kafka Connect sink on **Snowpipe Streaming HP** only; PIPE objects | Exactly-once & ordered; up to 10 GB/s, 5–10 s latency; billed per GB ingested; server-side validation → error tables, client-side → DLQ (`errors.tolerance=all`); `snowflake.autocreate.table.type=iceberg` (4.1.0+) for managed Iceberg v2/v3; property `snowflake.ingestion.method` **removed** (v4 is streaming-only); schematization default changed (false in v3 → true in v4); migration manual within `offsets.retention.minutes` (default 7 days). |
| **Kafka connector v3** (legacy, deprecation planned) | `snowflake.ingestion.method` = `SNOWPIPE` (files to internal stage + Snowpipe) or `SNOWPIPE_STREAMING` (classic) | Default table: `RECORD_CONTENT` + `RECORD_METADATA` (VARIANT). File mode = higher latency, many small files. |
| **Spark connector** | Moves data between your Spark cluster and Snowflake (`net.snowflake.spark.snowflake`), query **pushdown** | Use when Spark (Databricks/EMR) stays; vs Snowpark Connect which removes the cluster. |
| **Python connector** | DB-API 2.0 driver (`snowflake-connector-python`), `write_pandas`, async queries | Apps/scripts; not a compute engine. |
| **ServiceNow connector V2** | Native App, ingests ServiceNow tables | Needs a **user warehouse with AUTO_RESUME** (serverless not supported); not in gov/GCP regions; resource monitor recommended. |
| **Google Analytics connectors** | Native Apps: **Raw Data** (GA4 → BigQuery export → BigQuery Storage API, event-level) and **Aggregate Data** (GA4 Data API v1 reports) | Raw = event-level analysis; Aggregate = report metrics. |
| **Zero-copy integration** | **SAP Business Data Cloud** (SAP Snowflake / BDC Connect, bidirectional data products via sharing) and **Salesforce Data Cloud/Data 360** (zero-copy sharing) | No ETL/copy; data stays governed in source; scenario keywords "without duplicating", "bidirectional". |

## 2.2 Drivers and APIs

- **Drivers**: JDBC, ODBC, Python, Go, Node.js, .NET, PHP, Spark/Kafka connectors; keep within support policy (client versions & support policy).
- **SYSTEM$ALLOWLIST()**: returns host/port pairs (types SNOWFLAKE_DEPLOYMENT, SNOWFLAKE_DEPLOYMENT_REGIONLESS, STAGE, OCSP_CACHE, SNOWSQL_REPO, CRL_DISTRIBUTION_POINT, CLIENT_FAILOVER, OUT_OF_BAND_TELEMETRY…) to add to **firewall/proxy allowlists**; feed to **SnowCD** to test connectivity. Private connectivity variant: `SYSTEM$ALLOWLIST_PRIVATELINK()`. Trap: a client that connects but fails on PUT/GET → STAGE host missing from allowlist.
- **SQL API** (`/api/v2/statements`): REST submit SQL, async with statement handle, poll results, multi-statement; auth OAuth/key-pair JWT/PAT; good for serverless apps without drivers. Not for PUT/GET file transfer (unverified for current version).

## 2.3 SnowSQL vs Snowflake CLI

| | SnowSQL | Snowflake CLI (`snow`) |
|---|---|---|
| Status | **Legacy**, bug fixes only (1.5.x supported to 16 Apr 2028) | Preferred for new work |
| Scope | SQL shell, PUT/GET, scripting variables | SQL (`snow sql`), objects, Streamlit, Native Apps, Snowpark, **`snow dbt deploy/execute`**, Git, SPCS, CI/CD |
| Migration | `snow helpers import-snowsql-connections` | |

## 2.4 Snowpark

- **Python / Scala / Java** DataFrame APIs – lazy, push down to SQL on a warehouse; stored procedures and UDFs/UDTFs in these languages; Anaconda/Artifact Repository packages.
- Snowpark-optimized warehouses for memory-heavy ML training in procedures.
- **Snowpark Connect for Spark** – run Spark code unchanged on Snowflake (see 1.12).
- Decision: new code → Snowpark; existing Spark code → Snowpark Connect; keep external Spark → Spark connector.

---

# 3.3 Transformation

## 3.1 Views, tables, and costs

| Object | Stored? | Freshness | Limits | Cost |
|---|---|---|---|---|
| **View** | No | Always current | none special | Compute at every query |
| **Secure view** | No | Current | Optimizer hides internals → may be slower; definition hidden from non-owners; required for sharing views | Same as view |
| **Materialized view** (Enterprise) | Yes | Always current (stale parts read from base) | **Single table**, no joins, no window functions, HAVING, ORDER BY, LIMIT, UDFs, nondeterministic functions; can't query DT/hybrid/views; can be on external table | Serverless background maintenance + storage |
| **Dynamic table** | Yes | Within TARGET_LAG | Joins, windows OK; some constructs force FULL | Warehouse refresh + storage |
| **Table + streams/tasks** | Yes | Task schedule / trigger | Full procedural control | Warehouse or serverless task |
| **Temporary table** | Session only | – | No Fail-safe, 0–1 d TT | Lowest storage |
| **Transient table** | Until dropped | – | No Fail-safe, 0–1 d TT | Cheaper for staging/landing |

**View & data types**: views are resolved at query time – changing a base column type or dropping a column can invalidate a view (`SELECT *` views don't pick up new columns automatically; recreate). Secure views are needed in shares; MV on a dropped/changed base table becomes invalid.

### Decision: streams+tasks vs dynamic tables vs MV

| Need | Choose |
|---|---|
| Declarative SQL pipeline, joins, target freshness, minimal orchestration | **Dynamic tables** |
| Procedural logic, calling procs/external APIs, fine control of MERGE, side effects (notifications) | **Streams + tasks** |
| Speed up repeated aggregation over **one** big table, always current | **Materialized view** |
| Hand-written incremental MERGE but declarative scheduling | **DT CUSTOM_INCREMENTAL** |
| Freshness in seconds | Streaming + DT (min lag 60 s) / interactive tables / hybrid tables |

## 3.2 Staging layers and tables

- Landing/bronze: **transient** (no Fail-safe → less storage), raw VARIANT; internal stage `@%table` for table-specific files.
- Temporary tables for session scratch in procedures.
- Silver/gold: permanent, clustered where needed; Time Travel per business need.
- Zero-copy **clones** for dev/test of pipelines.

## 3.3 Semi-structured data

```sql
SELECT o.value:sku::STRING AS sku, o.value:qty::NUMBER AS qty
FROM raw.orders r,
     LATERAL FLATTEN(INPUT => r.payload:items, OUTER => TRUE) o;   -- OUTER keeps rows with empty arrays
```
- FLATTEN output columns: SEQ, KEY, PATH, INDEX, VALUE, THIS. `RECURSIVE => TRUE` walks nested levels.
- **Structured types**: `ARRAY(NUMBER)`, `OBJECT(city VARCHAR, zip VARCHAR)`, `MAP(VARCHAR, NUMBER)` – typed, validated, better for Iceberg; VARIANT = flexible schema-on-read. Cast `payload::OBJECT(...)`.
- Lateral joins: `LATERAL` subquery/table function referencing columns of preceding table.

## 3.4 Time series

- **ASOF JOIN** – point-in-time lookup: `ASOF JOIN quotes q MATCH_CONDITION (t.trade_time >= q.quote_time) ON t.symbol = q.symbol`. MATCH_CONDITION operators `>= <= > <` (no `=`); ON equality only; unmatched left rows → NULLs (like LEFT JOIN); one match per left row.
- **Gap filling**: `RESAMPLE` clause + window functions **INTERPOLATE_LINEAR** (numeric), **INTERPOLATE_FFILL** (carry forward), **INTERPOLATE_BFILL** (carry backward); no explicit window frame.
- Also: `TIME_SLICE`, `DATE_BUCKET`, window functions, `CONDITIONAL_CHANGE_EVENT`.

## 3.5 AI-powered transformations (Cortex AI Functions)

| Function | Pipeline use |
|---|---|
| `AI_EXTRACT` | Pull fields from text/documents (invoices, contracts) into columns |
| `AI_SENTIMENT` | Overall/aspect sentiment for reviews, tickets |
| `AI_CLASSIFY`, `AI_FILTER`, `AI_AGG`, `AI_SUMMARIZE_AGG`, `AI_PARSE_DOCUMENT`, `AI_COMPLETE` | Classification, filtering, aggregation of text, document parsing |

Considerations: **billed per token** (input + output) on top of warehouse; warehouse size doesn't speed them up (≤ MEDIUM recommended); process only **new rows** (stream/task or incremental DT – AI functions are expensive to re-execute, ADAPTIVE avoids reinit); filter/limit text first; privileges `SNOWFLAKE.CORTEX_USER` / `AI_FUNCTIONS_USER`; monitor `CORTEX_AISQL_USAGE_HISTORY` (name unverified). Official sample Q5: stream on directory table + task running AI_PARSE_DOCUMENT (incremental), not DT FULL.

## 3.6 dbt Projects on Snowflake

- `DBT PROJECT` schema object deployed from a **workspace**, **Git repository** or `snow dbt deploy`; executed with `EXECUTE DBT PROJECT` (or `snow dbt execute`) using dbt Core / dbt Fusion runtime managed by Snowflake. Cost = warehouse only, no extra licence.

```sql
EXECUTE DBT PROJECT analytics.dbt.sales_proj ARGS = 'build --target prod';  -- ARGS form per SQL reference

CREATE TASK analytics.dbt.nightly_dbt
  WAREHOUSE = transform_wh                 -- user-managed warehouse REQUIRED (serverless not supported)
  SCHEDULE = 'USING CRON 0 2 * * * Europe/Prague'
AS EXECUTE DBT PROJECT analytics.dbt.sales_proj ARGS = 'build --target prod';
```

| Limitation / requirement | Detail |
|---|---|
| Project type | dbt Core and dbt Fusion (no dbt Cloud projects) |
| profiles | `profiles.yml` / `dbt_projects_profiles.yml` with warehouse, database, schema, role, `type: snowflake`; account/user may be empty (runs as current user) |
| Packages | `dbt deps` before deploy (packages in `dbt_packages`); external access integration for deps fetched at runtime (unverified detail) |
| Tasks | **Serverless tasks can't run dbt projects** – user-managed warehouse required |
| Procedures | Run from **caller's rights** procedures (owner's rights needs AUTO_COMPILE = FALSE for create/deploy) |
| Size | ≤ 100,000 files per deployed project |
| Logs | Set LOG_LEVEL/TRACE_LEVEL on the object; telemetry to SNOWFLAKE.TELEMETRY.EVENTS or account event table; DAG view max 300 models |
| CI/CD | Snowflake CLI in GitHub Actions/GitLab/Azure DevOps with OIDC; Slim CI and defer supported |
| Scheduling | Tasks (task graphs) or Airflow; concurrent executions allowed |

## 3.7 Stored procedures

| | Owner's rights (default) | Caller's rights | Restricted caller's rights |
|---|---|---|---|
| Privileges used | Owner role | Caller's session | Caller, restricted by owner grants |
| Session state | Can't read caller's session variables, limited session params | Full session access | |
| Use | Delegate controlled admin action (e.g., let analysts truncate one table) | Utilities acting as the user; dbt EXECUTE | Native apps |

Languages: SQL (**Snowflake Scripting** – `DECLARE`, `BEGIN…END`, cursors, `EXCEPTION`), Python/Java/Scala (Snowpark), JavaScript. Return tables with `RETURNS TABLE(...)`. Scripting supports loops, `RESULTSET`, `EXECUTE IMMEDIATE`.

## 3.8 Streams and tasks

```sql
CREATE STREAM bronze.orders_s ON TABLE bronze.orders APPEND_ONLY = TRUE;   -- inserts only (cheaper)
CREATE STREAM lake.ext_s ON EXTERNAL TABLE ext.clicks INSERT_ONLY = TRUE;  -- external / externally managed Iceberg

CREATE TASK silver.merge_orders
  TARGET_COMPLETION_INTERVAL = '5 MINUTE'        -- serverless (no WAREHOUSE) – required for serverless triggered
  WHEN SYSTEM$STREAM_HAS_DATA('bronze.orders_s') -- triggered task: no SCHEDULE needed
AS
MERGE INTO silver.orders t USING bronze.orders_s s ON t.order_id = s.order_id
WHEN MATCHED THEN UPDATE SET t.amount = s.amount
WHEN NOT MATCHED THEN INSERT (order_id, amount) VALUES (s.order_id, s.amount);

ALTER TASK silver.merge_orders RESUME;
```

**Streams**
- Types: **standard** (insert/update/delete; tables, views, DTs, managed Iceberg, directory tables), **append-only** (inserts; tables, DTs, managed Iceberg, views), **insert-only** (external tables, externally managed Iceberg, Delta Direct).
- Metadata columns: `METADATA$ACTION`, `METADATA$ISUPDATE`, `METADATA$ROW_ID`.
- Offset advances **only when consumed in a committed DML** (incl. CTAS, COPY INTO location); plain SELECT doesn't. Repeatable-read within a transaction.
- **Staleness**: offset outside retention → stale. Snowflake extends retention up to `MAX_DATA_EXTENSION_TIME_IN_DAYS` (default **14 days**) for tables with shorter retention; `STALE_AFTER` in SHOW STREAMS. Stale stream must be recreated (data loss risk) → consume regularly.
- `SYSTEM$STREAM_HAS_DATA` – avoids running a warehouse when empty; calling it on an empty stream prevents staleness.
- Streams on views: change tracking on base tables; no GROUP BY/DISTINCT/LIMIT/QUALIFY. Not on hybrid tables or materialized views.

**Tasks**
- **Serverless** (no WAREHOUSE; sizes XSMALL–XXLARGE via `SERVERLESS_TASK_MIN/MAX_STATEMENT_SIZE`; needs **EXECUTE MANAGED TASK**) vs **user-managed warehouse** (60 s min billing per resume; share with other loads). Serverless suits short, frequent tasks; warehouse suits long or shared-warehouse workloads and dbt.
- **Triggered tasks**: `WHEN SYSTEM$STREAM_HAS_DATA(...)` without SCHEDULE; run at most every **30 s** by default, down to **10 s** with `USER_TASK_MINIMUM_TRIGGER_INTERVAL_IN_SECONDS`.
- **Task graphs**: max **1000 tasks**, max **100 parents / 100 children** per task; all tasks same owner, same database+schema; root defines schedule; suspend root before modifying; version fixed at run start. `CONFIG` JSON on root + `SYSTEM$GET_TASK_GRAPH_CONFIG`; pass values `SYSTEM$SET_RETURN_VALUE` / `SYSTEM$GET_PREDECESSOR_RETURN_VALUE`.
- **Finalizer**: `CREATE TASK fin FINALIZE = root_task AS …` – runs after all tasks complete **or fail**; one per root; no children → cleanup/notification.
- Reliability: `SUSPEND_TASK_AFTER_NUM_FAILURES`, `TASK_AUTO_RETRY_ATTEMPTS`, `USER_TASK_TIMEOUT_MS`; only one instance of a scheduled task runs at a time (overlap skipped). Privileges: EXECUTE TASK (account), OWNERSHIP/OPERATE on the task.

## 3.9 Functions

| Type | Fact |
|---|---|
| **UDF** (SQL/Python/Java/Scala/JS) | Scalar, one row in/one value out; SQL UDFs can be inlined |
| **UDTF** | Returns table; Python handler class with `process` / `end_partition`; use `PARTITION BY` in `TABLE(...) OVER` for per-group state |
| **Vectorized Python UDF/UDTF** | Receives pandas DataFrame batches (`@vectorized(input=pandas.DataFrame)` / `_snowflake.vectorized`), much faster for ML scoring/numeric ops; `max_batch_size` hint |
| **Secure UDF** | `CREATE SECURE FUNCTION` – hides definition, prevents optimizations that could leak data; needed for sharing functions |
| **External function** | Calls remote service via **API integration** + cloud **proxy** (AWS API Gateway, Azure API Management, GCP API Gateway); batched JSON rows; legacy approach |
| **External network access** | Python/Java/Scala UDF/procedure calls internet endpoints directly via **NETWORK RULE (MODE = EGRESS)** + **SECRET** + **EXTERNAL ACCESS INTEGRATION** (`ALLOWED_NETWORK_RULES`, `ALLOWED_AUTHENTICATION_SECRETS`); no proxy; preferred for new API ingestion; private connectivity requires Business Critical |

```sql
CREATE NETWORK RULE api_rule MODE = EGRESS TYPE = HOST_PORT VALUE_LIST = ('api.vendor.com');
CREATE SECRET api_key TYPE = GENERIC_STRING SECRET_STRING = '***';
CREATE EXTERNAL ACCESS INTEGRATION vendor_eai
  ALLOWED_NETWORK_RULES = (api_rule) ALLOWED_AUTHENTICATION_SECRETS = (api_key) ENABLED = TRUE;
-- procedure: EXTERNAL_ACCESS_INTEGRATIONS = (vendor_eai) SECRETS = ('key' = api_key)
```

## 3.10 Notifications

- Notification integrations: **EMAIL**, **QUEUE** (outbound SNS / Event Grid / Pub/Sub; inbound for auto-ingest), **WEBHOOK** (Slack, Teams, PagerDuty…).
- `SYSTEM$SEND_EMAIL(integration, recipients, subject, body[, content_type])` – recipients must be **verified** users' emails in the account (or allowed on the integration).
- `SYSTEM$SEND_SNOWFLAKE_NOTIFICATION(message, integration_config)` – one call, multiple destinations (email + webhook + queue) and formats; helpers `SNOWFLAKE.NOTIFICATION.TEXT_PLAIN / TEXT_HTML / APPLICATION_JSON / INTEGRATION / EMAIL_INTEGRATION_CONFIG`; `ARRAY_CONSTRUCT` for multiple integrations. History: `NOTIFICATION_HISTORY` table function.
- Typical use: task finalizer emails pipeline status; Snowpipe `ERROR_INTEGRATION`; task `ERROR_INTEGRATION`; alerts.

```sql
CALL SYSTEM$SEND_SNOWFLAKE_NOTIFICATION(
  SNOWFLAKE.NOTIFICATION.TEXT_PLAIN('Nightly load failed'),
  ARRAY_CONSTRUCT(SNOWFLAKE.NOTIFICATION.INTEGRATION('teams_webhook_int'),
                  SNOWFLAKE.NOTIFICATION.EMAIL_INTEGRATION_CONFIG('email_int','Load alert',ARRAY_CONSTRUCT('ops@acme.com'))));
```

---

# Checklist and common traps

1. **"Within seconds" + Kafka/IoT** → Snowpipe Streaming (HP) / Kafka connector v4, never file-based Snowpipe or COPY every minute.
2. **Iceberg in customer S3 + Snowflake writes + maintenance** → Snowflake-managed Iceberg on an external volume; external engines read via Horizon Catalog. Externally managed = Snowflake doesn't compact/maintain.
3. **Dedup/joins after streaming** → dynamic tables (incremental). Streams + tasks only when procedural logic/side effects are required.
4. Snowpipe load metadata **14 days**, COPY **64 days**; Snowpipe doesn't guarantee order; default ON_ERROR differs (SKIP_FILE vs ABORT_STATEMENT).
5. Snowpipe billing is **per GB** (current docs) – no warehouse; Snowpipe Streaming HP **per uncompressed GB**.
6. Schema evolution needs **MATCH_BY_COLUMN_NAME** + **EVOLVE SCHEMA/OWNERSHIP** (pipe owner for Snowpipe); never changes types; doesn't work with INSERT or in tasks.
7. Dynamic table `REFRESH_MODE` can't be ALTERed; AUTO resolves once at creation; min TARGET_LAG 60 s; `DOWNSTREAM` lag.
8. MV = single table, no joins/window functions/UDFs, Enterprise. "Join + aggregation kept fresh" → DT, not MV.
9. Hybrid tables: no streams, DTs, MVs, Snowpipe, clustering, sharing, replication; 2 TB/DB.
10. Interactive tables: no UPDATE/DELETE; interactive warehouse 5 s timeout, 1 h min suspend/billing.
11. Streams go **stale** – consume or call SYSTEM$STREAM_HAS_DATA; recreate = lost changes. External tables → insert-only streams.
12. Triggered tasks: no SCHEDULE needed, ≥30 s default (10 s min). Serverless triggered tasks require TARGET_COMPLETION_INTERVAL. Finalizer runs even on failure.
13. dbt Projects: serverless tasks **can't** run them; caller's rights procedures; deploy via `snow dbt deploy`/Git/workspace.
14. External network access (EAI + network rule + secret) beats external functions (API integration + proxy) for new API calls.
15. Unload: CSV/JSON/Parquet only; JSON only from VARIANT; MAX_FILE_SIZE max 5 GB; PREVENT_UNLOAD_TO_INLINE_URL for exfiltration control.
16. Storage lifecycle policies archive/expire rows (COOL ≥90 d, COLD ≥180 d, up to 48 h retrieval); they don't move data to Iceberg; archived rows not directly queryable.
17. AI functions in pipelines: token cost; process only changes (stream+task / incremental DT); warehouse size doesn't speed them.
18. Firewall issues → `SYSTEM$ALLOWLIST` (+ SnowCD); PUT/GET failing → STAGE hosts missing.
19. SnowSQL is legacy; Snowflake CLI for CI/CD, dbt, Native Apps.
20. Spark: keep cluster → Spark connector; drop cluster, keep code → Snowpark Connect.

---

# Sources

- Overview of data loading – https://docs.snowflake.com/en/user-guide/data-load-overview
- COPY INTO <location> – https://docs.snowflake.com/en/sql-reference/sql/copy-into-location
- Snowpipe – https://docs.snowflake.com/en/user-guide/data-load-snowpipe-intro
- Snowpipe Streaming – https://docs.snowflake.com/en/user-guide/snowpipe-streaming/data-load-snowpipe-streaming-overview
- Snowpipe Streaming HP cost – https://docs.snowflake.com/en/user-guide/snowpipe-streaming/snowpipe-streaming-high-performance-cost
- Snowpipe Streaming Classic with Iceberg – https://docs.snowflake.com/en/user-guide/snowpipe-streaming/snowpipe-streaming-classic-iceberg
- Kafka connector v4 – https://docs.snowflake.com/en/connectors/kafkahp/about
- Kafka v3 → v4 migration – https://docs.snowflake.com/en/user-guide/kafka-connector/migrate-v3-to-v4
- Kafka connector overview – https://docs.snowflake.com/en/user-guide/kafka-connector-overview
- Apache Iceberg tables – https://docs.snowflake.com/en/user-guide/tables-iceberg
- CREATE DYNAMIC TABLE – https://docs.snowflake.com/en/sql-reference/sql/create-dynamic-table
- Dynamic table refresh modes – https://docs.snowflake.com/en/user-guide/dynamic-tables-refresh
- Hybrid table limitations – https://docs.snowflake.com/en/user-guide/tables-hybrid-limitations
- Interactive tables and warehouses – https://docs.snowflake.com/en/user-guide/interactive
- About Openflow – https://docs.snowflake.com/en/user-guide/data-integration/openflow/about
- Openflow Oracle GA – https://docs.snowflake.com/en/release-notes/2026/other/2026-02-27-openflow-oracle-ga
- Snowpark Connect – https://docs.snowflake.com/en/developer-guide/snowpark-connect/snowpark-connect-overview
- Schema evolution – https://docs.snowflake.com/en/user-guide/data-load-schema-evolution
- Storage lifecycle policies – https://docs.snowflake.com/en/user-guide/storage-management/storage-lifecycle-policies
- CREATE STORAGE LIFECYCLE POLICY – https://docs.snowflake.com/en/sql-reference/sql/create-storage-lifecycle-policy
- Data quality – https://docs.snowflake.com/en/user-guide/data-quality-intro
- SYSTEM$ALLOWLIST – https://docs.snowflake.com/en/sql-reference/functions/system_allowlist
- SnowSQL → Snowflake CLI – https://docs.snowflake.com/en/user-guide/snowsql-migrate
- ServiceNow connector – https://docs.snowflake.com/en/connectors/servicenow/about
- Google Analytics Raw Data connector – https://docs.snowflake.com/en/connectors/google/gard/gard-connector-about
- SAP zero-copy – https://docs.snowflake.com/en/user-guide/data-integration/zero-copy/about-sap-snowflake
- Materialized views – https://docs.snowflake.com/en/user-guide/views-materialized
- ASOF JOIN – https://docs.snowflake.com/en/sql-reference/constructs/asof-join
- INTERPOLATE_BFILL (gap filling family) – https://docs.snowflake.com/en/sql-reference/functions/interpolate_bfill
- dbt Projects on Snowflake – https://docs.snowflake.com/en/user-guide/data-engineering/dbt-projects-on-snowflake
- dbt Projects limitations – https://docs.snowflake.com/en/user-guide/data-engineering/dbt-projects-on-snowflake-limitations
- Streams – https://docs.snowflake.com/en/user-guide/streams-intro
- Tasks – https://docs.snowflake.com/en/user-guide/tasks-intro
- Task graphs – https://docs.snowflake.com/en/user-guide/tasks-graphs
- Triggered tasks – https://docs.snowflake.com/en/user-guide/tasks-triggered
- External network access – https://docs.snowflake.com/en/developer-guide/external-network-access/external-network-access-overview
- Notifications – https://docs.snowflake.com/en/user-guide/notifications/about-notifications
- SYSTEM$SEND_SNOWFLAKE_NOTIFICATION – https://docs.snowflake.com/en/user-guide/notifications/snowflake-notifications
- FLATTEN – https://docs.snowflake.com/en/sql-reference/functions/flatten
- Cortex AI Functions – https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql
- Caller's and owner's rights – https://docs.snowflake.com/en/developer-guide/stored-procedure/stored-procedures-rights
- Vectorized Python UDFs – https://docs.snowflake.com/en/developer-guide/udf/python/udf-python-batch
