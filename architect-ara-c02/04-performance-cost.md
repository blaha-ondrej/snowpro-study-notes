# Domain 4.0 – Performance and Cost Optimization (26 %)

ARA-C02 renamed this domain from "Performance Optimization" to "Performance and Cost Optimization" and added objective **4.3 Design Snowflake architecture to manage and optimize costs**. With 26 % it is the second-largest domain, roughly 17 of 65 questions.

| Objective | Content |
|---|---|
| 4.1 | Tools and best practices: Query Profile, query insights, metadata functions, Snowflake Optima, warehouse configuration (suspend/resume, scale up, scale out, QAS, Snowpark-optimized, interactive, Adaptive, Gen1/Gen2/Adaptive), SPCS, clustering, search optimization, materialized views, caching |
| 4.2 | Troubleshooting: clustering info, pruning, monitoring (ACCOUNT_USAGE vs INFORMATION_SCHEMA), alerts and notifications, event tables, Snowpipe event monitoring |
| 4.3 | Cost architecture: serverless (Snowpipe vs Streaming, serverless vs warehouse tasks, credit consumption), AI/ML cost (inference, Cortex Search, embeddings, CoCo, Analyst, Agents, CoWork), patterns (compute types, workload separation, dynamic tables), cost monitoring (tags, ACCOUNT_USAGE, resource monitors, budgets) |

---

## 0. Decision table: symptom → tool

Read this one first: each row starts from a symptom and leads to the feature that fixes it.

| Symptom (where you see it) | Root cause | Right tool | Common wrong answer |
|---|---|---|---|
| Queries **queue** under concurrency; each query is fast (`QUEUED_OVERLOAD_TIME`, `WAREHOUSE_LOAD_HISTORY.AVG_QUEUED_LOAD`) | not enough clusters | **multi-cluster (scale out)**, STANDARD policy if SLA matters; **separate workloads** | scaling up (a bigger warehouse does not add concurrency slots in the same way) |
| **Spilling** to local and especially **remote** storage (Query Profile → Statistics) | memory too small for sort/join/aggregate | **scale up**; for Snowpark/Python memory: **Snowpark-optimized**; reduce data (filter early, fewer columns) | multi-cluster (more clusters ≠ more memory per query) |
| A few **large scans with aggregation/selective filter** slow down the rest (outliers) | uneven workload | **QAS** (Enterprise+), check with `SYSTEM$ESTIMATE_QUERY_ACCELERATION` | scale up the whole warehouse for a few queries |
| **Selective point lookups** (`WHERE id = …`, `IN`, `LIKE '%x%'`, VARIANT path, geo) on a big table | pruning can't help with high-cardinality random values | **Search optimization service** (Enterprise+); Optima Indexing does it best-effort on Gen2 | clustering on a unique column |
| **Range filters** (date, region) scan most partitions (`Partitions scanned ≈ Partitions total`) | poor natural clustering | **clustering key** (multi-TB, queried often, changed rarely); check `SYSTEM$CLUSTERING_INFORMATION` | SOS (meant for point lookups) |
| Same **expensive aggregation** runs repeatedly, base table changes rarely | recomputation | **materialized view** (single table) or **dynamic table** (joins, pipelines) | result cache (broken by every DML) |
| **Exploding join** (join output rows ≫ input rows) | missing/incorrect join condition, duplicate keys | fix the SQL (join keys, dedupe, pre-aggregate) | scale up |
| Sub-second **dashboards/APIs** with high concurrency, repetitive selective queries | standard warehouse latency | **interactive warehouse + interactive tables** | huge standard warehouse |
| **Runaway** queries burn credits | no guardrail | `STATEMENT_TIMEOUT_IN_SECONDS`; resource monitor; budgets | — |
| Queries sit in queue forever | — | `STATEMENT_QUEUED_TIMEOUT_IN_SECONDS` (cancels queued statements; does **not** fix the queue) | treating it as a performance fix (trap in official Q4) |
| First query after idle is slow (cold cache) | warehouse suspended → local disk cache lost | longer `AUTO_SUSPEND` for BI warehouses with steady traffic | disabling result cache |

---

## 4.1 Performance and cost tools

### 4.1.1 Query Profile – reading bottlenecks

**What:** Graphical execution plan of a finished or running query (Snowsight → Query History → Query Profile). Each node is an **operator**; per operator you see % of time and rows. The same data via SQL: `GET_QUERY_OPERATOR_STATS('<query_id>')`.

**Key operators**

| Operator | Watch for |
|---|---|
| `TableScan` | partitions scanned vs total (pruning), bytes scanned, % scanned from cache |
| `Filter` | filter applied late (after a join) instead of being pushed down |
| `Join` / `CartesianJoin` | output rows ≫ input rows → **exploding join**; Cartesian = missing join condition |
| `Aggregate`, `Sort`, `WindowFunction` | memory-hungry → spilling |
| `ExternalScan` | external tables/stages; slow, no pruning stats unless partitioned |
| `Flatten` | semi-structured explosion |
| `UnionAll`, `Result`, `Insert` | — |

**Statistics pane – what each number tells you**

| Statistic | Meaning | Recommendation |
|---|---|---|
| **Bytes spilled to local storage** | operator memory exhausted, data written to warehouse SSD | acceptable in small amounts; consider scaling up |
| **Bytes spilled to remote storage** | local SSD also full, data written to cloud storage → very slow | **scale up** (more memory per node), process in smaller batches, or Snowpark-optimized for Python memory |
| **Partitions scanned / Partitions total** | pruning efficiency | if near 100 % with a filter → clustering, rewrite predicate (no function on the column), SOS for point lookups |
| **Percentage scanned from cache** | warehouse (local disk) cache hits | low after resume → cache was cold |
| **Partitions pruned by Snowflake Optima** | Optima Metadata/Indexing helped | — |

**Execution time breakdown:** Processing (CPU), Local Disk I/O (spilling locally or reading cache), Remote Disk I/O (reading storage or remote spill), Network communication (data exchange between nodes – skewed joins), Synchronization, Initialization.

**Queued time** is not an operator. It is in query details and `QUERY_HISTORY` columns: `QUEUED_OVERLOAD_TIME` (warehouse busy → scale out), `QUEUED_PROVISIONING_TIME` (waiting for resume/resize), `QUEUED_REPAIR_TIME`.

### 4.1.2 Query insights

**What:** Snowflake automatically attaches findings to queries. You see them in the Query Profile "Query insights" pane and in `SNOWFLAKE.ACCOUNT_USAGE.QUERY_INSIGHTS` (latency up to 90 min).

Columns: `start_time, end_time, total_elapsed_time, query_id, query_hash, query_parameterized_hash, warehouse_id, warehouse_name, insight_instance_id, insight_type_id, message, suggestions, is_opportunity, insight_topic`.

| `insight_topic` | Example `insight_type_id` |
|---|---|
| TABLE_SCAN | `QUERY_INSIGHT_NO_FILTER_ON_TOP_OF_TABLE_SCAN`, `…_UNSELECTIVE_FILTER`, `…_LIKE_WITH_LEADING_WILDCARD`, `…_FILTER_WITH_CLUSTERING_KEY`, `…_SEARCH_OPTIMIZATION_USED`, `…_SNOWFLAKE_OPTIMA` |
| JOIN | `…_JOIN_WITH_NO_JOIN_CONDITION`, `…_INEFFICIENT_JOIN_CONDITION`, `…_EXPLODING_JOIN`, `…_NESTED_EXPLODING_JOIN`, `…_SNOWFLAKE_OPTIMA_PLANNING_OPPORTUNITY` |
| AGGREGATION | `QUERY_INSIGHT_INEFFICIENT_AGGREGATE` |
| UNION | `QUERY_INSIGHT_UNNECESSARY_UNION_DISTINCT` |
| WAREHOUSE | `QUERY_INSIGHT_REMOTE_SPILLING`, `QUERY_INSIGHT_QUEUED_OVERLOAD` |

```sql
-- Top repeated query patterns that spill remotely in the last 7 days
SELECT query_parameterized_hash, warehouse_name, COUNT(*) AS n, ANY_VALUE(suggestions) AS tip
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_INSIGHTS
WHERE insight_type_id = 'QUERY_INSIGHT_REMOTE_SPILLING'
  AND start_time > DATEADD(day, -7, CURRENT_TIMESTAMP())
GROUP BY 1, 2 ORDER BY n DESC;
```

`is_opportunity = TRUE` means there is something to fix. Insights are **not** collected for queries on interactive tables.

### 4.1.3 Metadata functions (system functions for tuning)

| Function | Returns | Use |
|---|---|---|
| `SYSTEM$CLUSTERING_INFORMATION('t' [, '(cols)'])` | JSON: `cluster_by_keys`, `total_partition_count`, `total_constant_partition_count`, `average_overlaps`, `average_depth`, `partition_depth_histogram`, clustering version (Classic vs Optima) | evaluate a current or candidate key; works without a defined key if you pass columns |
| `SYSTEM$CLUSTERING_DEPTH('t' [, '(cols)'])` | only average depth (a number) | quick check |
| `SYSTEM$ESTIMATE_AUTOMATIC_CLUSTERING_COSTS('t', '(cols)')` | estimated initial + maintenance credits | before `CLUSTER BY` |
| `SYSTEM$ESTIMATE_QUERY_ACCELERATION('<query_id>')` | eligibility + estimated times per scale factor, or reason (`NO_LARGE_ENOUGH_SCAN`…) | before enabling QAS |
| `SYSTEM$ESTIMATE_SEARCH_OPTIMIZATION_COSTS('t' [, 'EQUALITY(c)…'])` | build, storage, maintenance estimate (±50 %) | before `ADD SEARCH OPTIMIZATION` |
| `GET_QUERY_OPERATOR_STATS('<query_id>')` | Query Profile as a table | automate profile analysis |
| `EXPLAIN` / `SYSTEM$EXPLAIN_PLAN_JSON` | plan without running (partitions assigned) | check pruning before execution |
| `RESULT_SCAN(LAST_QUERY_ID())` | previous result as a table | post-process SHOW/CALL output |
| `SYSTEM$PIPE_STATUS('pipe')` | pipe state, pending files, last error | Snowpipe troubleshooting |

"Metadata" also matters for cost: `COUNT(*)`, `MIN`/`MAX` on a column and similar queries can be answered from micro-partition metadata (metadata cache in cloud services) without running a warehouse.

### 4.1.4 Snowflake Optima

**What:** A set of automatic workload optimizations included in all editions, with no tuning:

| Component | What it does | Requirement / cost |
|---|---|---|
| **Optima Indexing** | detects repetitive point-lookup patterns and builds **hidden indexes** (built on SOS) best-effort | Gen2 standard or Adaptive warehouse; **no additional cost** |
| **Optima Metadata** | finds inefficient pruning (e.g. `UPPER()`/`LOWER()` in WHERE) and creates extra metadata to prune | Gen2 or Adaptive |
| **Optima Planning** | records execution data and improves later plans (join order on skewed/correlated data); on by default | Gen2 or Adaptive |
| **Optima Clustering** | successor of Automatic Clustering: faster clustering of new data, prioritises query-relevant data, key up to **1 KB** (Classic used the first 5 bytes per column); **billed per uncompressed GB ingested**, not compute hours | new clustered tables from **1 Sep 2026**; existing stay on Clustering Classic; version shown in `SYSTEM$CLUSTERING_INFORMATION` |

**Use cases:** many point lookups with no time to tune (Indexing); analysts write `WHERE UPPER(name) = …` (Metadata); skewed joins (Planning). **When not enough:** you need **guaranteed** index freshness or performance → enable search optimization explicitly. Optima is best-effort and does not replace good query design.

**Monitoring:** Query Profile insights "Snowflake Optima used" / "Snowflake Optima planning used", statistic "Partitions pruned by Snowflake Optima"; `QUERY_INSIGHTS`; `TABLE_QUERY_PRUNING_HISTORY`; `AUTOMATIC_CLUSTERING_HISTORY`.

**Exam angle:** "Point lookups are slow on a Gen1 warehouse and Optima doesn't help" → Optima needs Gen2 or Adaptive. "Index must always be current" → SOS.

### 4.1.5 Virtual warehouse configuration

#### Auto-suspend and auto-resume

```sql
CREATE WAREHOUSE bi_wh
  WAREHOUSE_SIZE = 'MEDIUM'
  AUTO_SUSPEND = 300        -- seconds of inactivity before suspend; 0/NULL = never
  AUTO_RESUME = TRUE        -- resume on the next query
  INITIALLY_SUSPENDED = TRUE;
```

- Billing: per second, **60 s minimum** at every start/resume. A warehouse that suspends after 60 s and resumes every 90 s pays the minimum repeatedly.
- Suspend **drops the local disk (warehouse) cache**. BI warehouses with steady traffic: longer `AUTO_SUSPEND` (e.g. 5–10 min). ETL warehouses with batch jobs: short `AUTO_SUSPEND` (60 s).
- Interactive warehouses: minimum `AUTO_SUSPEND` = 3600 s.

#### Scale up / down (resize)

- Each size doubles compute and credits/hour (XS 1, S 2, M 4, L 8 … for Gen1 standard; see the Service Consumption Table for Gen2 rates).
- Helps **complex/large queries and spilling**, not concurrency.
- Resizing a running warehouse: running queries finish on the old size, new and queued queries use the new size. Scaling up bills 1 min for the added compute.
- Larger is not always faster: small queries, single-threaded UDFs and AI functions don't benefit (Cortex AI functions: no larger than MEDIUM).

#### Scale out (multi-cluster, Enterprise+)

```sql
ALTER WAREHOUSE bi_wh SET
  MIN_CLUSTER_COUNT = 1
  MAX_CLUSTER_COUNT = 4
  SCALING_POLICY = 'STANDARD';   -- or 'ECONOMY'
```

| Mode | Setting | Behaviour |
|---|---|---|
| Maximized | MIN = MAX > 1 | all clusters always run; scaling policy ignored |
| Auto-scale | MAX > MIN | clusters added on queueing, removed on low load |

| Policy | Starts a cluster | Shuts down |
|---|---|---|
| **STANDARD** (default) | as soon as queries queue or Snowflake estimates insufficient capacity; prefers **no queueing** | after sustained low load, least-loaded cluster, one at a time (≤ 10 clusters) |
| **ECONOMY** | only if estimated load keeps the new cluster busy **≥ 6 minutes**; prefers **saving credits**, tolerates queueing | when < 6 minutes of work remains on the least-loaded cluster |

- Max cluster count via SQL: up to 300 for XS–M, 160 for L, 80 XL, 40 2XL, 20 3XL, 10 for 4XL–6XL (Snowsight UI caps at 10).
- Max credits/hour = size credits × MAX_CLUSTER_COUNT.
- Interactive warehouses support only STANDARD.
- ECONOMY + queueing while fewer than max clusters run → switch to **STANDARD**; large scans delaying small queries → **QAS**.

#### Concurrency and timeouts

| Parameter | Level | Effect |
|---|---|---|
| `MAX_CONCURRENCY_LEVEL` | warehouse (default 8) | max concurrent statements per cluster. **Lower** → each query gets more resources, more queueing (or more clusters on multi-cluster). **Higher** → more parallel small queries, risk of spilling |
| `STATEMENT_QUEUED_TIMEOUT_IN_SECONDS` | account/user/session/warehouse (0 = no timeout) | cancels a statement that waited in the queue too long. Does **not** reduce queueing |
| `STATEMENT_TIMEOUT_IN_SECONDS` | account/user/session/warehouse (default 172800 = 2 days) | cancels running statements after the limit → protects against runaway cost. Lowest value between session and warehouse wins |

#### Query Acceleration Service (QAS, Enterprise+)

- **What:** offloads parts of eligible queries (scan + filter/aggregation) to shared serverless compute.
- **Eligible:** large scans with aggregation or selective filters; large scans in INSERT/CTAS/COPY. **Not eligible:** too few partitions, unselective filters or very high GROUP BY cardinality, nondeterministic functions (`SEQ`, `RANDOM`).
- **Parameters:**

```sql
ALTER WAREHOUSE etl_wh SET
  ENABLE_QUERY_ACCELERATION = TRUE
  QUERY_ACCELERATION_MAX_SCALE_FACTOR = 8;  -- multiplier of warehouse size that may be leased; default 8; 0 = no upper limit
```

- **Default ON** for new Gen2 standard warehouses and new multi-cluster warehouses (scale factor 8). Converting Gen1 → Gen2 or single → multi-cluster does **not** enable it.
- **Check before:** `SYSTEM$ESTIMATE_QUERY_ACCELERATION('<query_id>')`; account-wide `ACCOUNT_USAGE.QUERY_ACCELERATION_ELIGIBLE` (`eligible_query_acceleration_time`, `upper_limit_scale_factor`).
- **Cost:** serverless credits per second, separate from warehouse credits → `QUERY_ACCELERATION_HISTORY` (ACCOUNT_USAGE, ORGANIZATION_USAGE, INFORMATION_SCHEMA function).
- **When:** ad hoc analytics with unpredictable outliers; when only some queries are large. **Not** for queueing of small queries, spilling, or point lookups.

#### Snowpark-optimized warehouses

```sql
CREATE WAREHOUSE ml_wh
  WAREHOUSE_SIZE = 'MEDIUM'
  WAREHOUSE_TYPE = 'SNOWPARK-OPTIMIZED'
  RESOURCE_CONSTRAINT = 'MEMORY_16X';   -- default
```

| RESOURCE_CONSTRAINT | Memory | Minimum size |
|---|---|---|
| `MEMORY_1X`, `MEMORY_1X_x86` | 16 GB | XSMALL |
| `MEMORY_16X`, `MEMORY_16X_x86` (default) | 256 GB | MEDIUM |
| `MEMORY_64X`, `MEMORY_64X_x86` | 1 TB (AWS preview; not Azure/GCP) | LARGE |

- **Use:** memory-intensive single-node Snowpark work (ML training in a stored procedure, large UDF/UDTF state), x86-specific packages.
- Slower start/resume than standard. Non-Snowpark SQL does not benefit. Gen2 does not apply to Snowpark-optimized.

#### Interactive warehouses with interactive tables

```sql
-- on a standard warehouse:
CREATE INTERACTIVE TABLE orders_it
  CLUSTER BY (customer_id)              -- required
  TARGET_LAG = '20 minutes'             -- optional auto-refresh, min 60 s
  WAREHOUSE = maint_wh                  -- refresh compute
AS SELECT * FROM raw.orders;

CREATE INTERACTIVE WAREHOUSE dash_iwh WAREHOUSE_SIZE = 'XSMALL';
ALTER WAREHOUSE dash_iwh ADD TABLES (orders_it);   -- cache warming, up to 100 tables
```

| Fact | Value |
|---|---|
| Purpose | sub-second, high-concurrency, selective repetitive queries: dashboards, data APIs, alerting, agentic AI |
| Query timeout | fixed **5 s**; set `FALLBACK_WAREHOUSE` to rerun longer queries on a standard warehouse (role needs USAGE on both) |
| AUTO_SUSPEND | minimum **3600 s** |
| Billing | **1 h minimum** per resume, then per second → avoid suspend/resume cycles |
| Resize | only when suspended (cluster counts can change while running) |
| Scaling policy | STANDARD only |
| Interactive table limits | no UPDATE/DELETE (only INSERT OVERWRITE), no streams, no ADD/DROP COLUMN, no Fail-safe (Time Travel yes), no query insights; `CALL` and `->>` not supported on the warehouse |

#### Adaptive Compute (Adaptive Warehouses)

```sql
CREATE ADAPTIVE WAREHOUSE analysts_awh
  MAX_QUERY_PERFORMANCE_LEVEL = 'XLARGE'   -- per-statement ceiling, default XLARGE (XSMALL…X4LARGE)
  QUERY_THROUGHPUT_MULTIPLIER = 2          -- total concurrent work; 0 = unlimited, else ≥ 2; default 2
  STATEMENT_TIMEOUT_IN_SECONDS = 3600;
-- alternative: CREATE WAREHOUSE … WAREHOUSE_TYPE = 'ADAPTIVE'
```

- GA, **Enterprise+**, selected regions. All adaptive warehouses in an account share an account-dedicated pool; resources picked per query.
- **Not used:** `WAREHOUSE_SIZE`, `MIN/MAX_CLUSTER_COUNT`, `SCALING_POLICY`, QAS settings (QAS included in compute), suspend/resume policies.
- **Billing:** per query by compute used; nothing at creation; reported as warehouse COMPUTE credits; budgets, resource monitors, `WAREHOUSE_METERING_HISTORY`, `QUERY_METERING_HISTORY` work as usual. Resource monitor SUSPEND → the adaptive warehouse is **disabled**.
- Can't convert to/from X5L/X6L, Snowpark-optimized or interactive.

#### Gen1 vs Gen2 vs Adaptive vs others

| | Gen1 standard | Gen2 standard | Adaptive | Snowpark-optimized | Interactive |
|---|---|---|---|---|---|
| Create | `GENERATION = '1'` / `RESOURCE_CONSTRAINT = STANDARD_GEN_1` | `GENERATION = '2'` / `STANDARD_GEN_2` (default where available) | `CREATE ADAPTIVE WAREHOUSE` | `WAREHOUSE_TYPE='SNOWPARK-OPTIMIZED'` | `CREATE INTERACTIVE WAREHOUSE` |
| Control | size, clusters, QAS | size, clusters, QAS (QAS default on for new) | only ceiling + throughput | size + memory | size + clusters |
| Strength | legacy, all sizes | faster hardware, faster DML and scans, Optima | lowest ops, many queries at similar cost to Gen2 | memory | sub-second latency |
| Limits | no Optima Indexing/Metadata/Planning | not X5L/X6L; not all regions; DR secondary must support Gen2 | Enterprise+, less control; Gen2 preferred for HTAP-heavy | slower start | 5 s timeout, 1 h min billing |
| Pick when | — | ELT, predictable workloads where you tune size | mixed ad hoc analyst workloads, small ops team | ML training, big UDF state | dashboards/APIs |

Switching generation is allowed while running; in-flight queries finish on old resources and you pay for both until they complete. Generation shows in `SHOW WAREHOUSES.resource_constraint`.

### 4.1.6 Snowpark Container Services – compute pools and services

```sql
CREATE COMPUTE POOL api_pool
  MIN_NODES = 1
  MAX_NODES = 3                 -- caps autoscaling = caps cost
  INSTANCE_FAMILY = CPU_X64_XS  -- like warehouse size: CPU_X64_S/M/L, HIGHMEM_X64_*, GPU_NV_*
  AUTO_RESUME = TRUE
  AUTO_SUSPEND_SECS = 600       -- suspend when no services run
  INITIALLY_SUSPENDED = TRUE;

CREATE SERVICE api_svc IN COMPUTE POOL api_pool
  FROM @specs SPECIFICATION_FILE = 'spec.yaml'
  MIN_INSTANCES = 1 MAX_INSTANCES = 3;
ALTER SERVICE api_svc SUSPEND;   -- needed so the pool can auto-suspend
```

- Pool states: STARTING, ACTIVE, IDLE, STOPPING, RESIZING, SUSPENDED. Billed while nodes exist (IDLE, ACTIVE, STOPPING, RESIZING), not in STARTING or SUSPENDED (from the SPCS cost page).
- A **running service keeps the pool active** → AUTO_SUSPEND_SECS does nothing while a long-running service is up. Suspend the service (e.g. a task on a schedule) or use job services.
- Suspending a pool suspends services but **job services** run to completion.
- Instance family = cost lever (GPU only for GPU workloads). Usage: `SNOWPARK_CONTAINER_SERVICES_HISTORY`. Resource monitors **don't** cover compute pools → budgets.

### 4.1.7 Clustering

| Concept | Detail |
|---|---|
| **Natural clustering** | data stays in load order; time-ordered loads naturally cluster by date. Often good enough |
| **Clustering key** | `ALTER TABLE t CLUSTER BY (to_date(event_ts), region)`; max 3–4 columns/expressions; order **lowest → highest cardinality**; prefer filter columns, then join columns |
| **Automatic Clustering** | serverless background reclustering; `ALTER TABLE t SUSPEND RECLUSTER` / `RESUME RECLUSTER`; cost in `AUTOMATIC_CLUSTERING_HISTORY`; suspended on clones |
| **Optima Clustering** | new clustered tables since 1 Sep 2026; billed per uncompressed GB ingested; high-cardinality keys become cheaper |
| **When to cluster** | multi-TB table, queries selective on the same columns, queried often, changed rarely; test baselines first |
| **When not** | small tables, constant churn (trickle DML), unique columns (use SOS), boolean columns |
| **Cardinality** | Classic: reduce very high cardinality with an expression (`TO_DATE(ts)`, `SUBSTRING`) |
| **Side effects** | reclustering writes new micro-partitions → Time Travel/Fail-safe storage grows |
| **Not supported** | hybrid tables |

`average_depth` close to 1 = well clustered; large depth and many overlaps = poor pruning.

### 4.1.8 Search optimization service (SOS, Enterprise+)

```sql
SELECT SYSTEM$ESTIMATE_SEARCH_OPTIMIZATION_COSTS('sales.customers', 'EQUALITY(email), SUBSTRING(notes)');
ALTER TABLE sales.customers ADD SEARCH OPTIMIZATION ON EQUALITY(email), SUBSTRING(notes);
ALTER TABLE events ADD SEARCH OPTIMIZATION ON EQUALITY(payload:device.id), GEO(location);
SHOW TABLES LIKE 'customers';  -- search_optimization_progress
```

- **Supported:** selective point lookups (=, IN), `SEARCH`/`SEARCH_IP`, substring and regex (`LIKE`, `ILIKE`, `RLIKE`), VARIANT/OBJECT/ARRAY elements, structured types, GEOGRAPHY functions, conjunctions, also DELETE/UPDATE/MERGE predicates.
- **Not used:** casting the column (`CAST(col AS NUMBER) = 2`); before the search access path is fully built.
- **Cost:** storage of search access path (~¼ of table, up to table size for unique columns) + build compute + maintenance compute (∝ churn) — serverless per second. Reduce: few tables/columns, batch DML, drop SOS before a full recluster. Estimates can differ by up to 50 %.
- **Privileges:** OWNERSHIP on the table + `ADD SEARCH OPTIMIZATION` on the schema.
- **SOS vs clustering vs MV:** SOS = needle in haystack; clustering = ranges; MV = precomputed aggregates.

### 4.1.9 Materialized views (Enterprise+)

- **Limits:** one table only (no joins), no UDFs, window functions, HAVING, ORDER BY, LIMIT, nested subqueries, MINUS/EXCEPT/INTERSECT, GROUPING SETS/ROLLUP/CUBE; limited aggregates (SUM, COUNT, MIN, MAX, AVG, APPROX_COUNT_DISTINCT, STDDEV/VARIANCE…); deterministic functions only; can't query other views/DTs/hybrid tables.
- **Cost:** storage + **serverless** maintenance (`MATERIALIZED_VIEW_REFRESH_HISTORY`). Resource monitors do **not** track MVs. Suspending maintenance defers cost.
- **Benefits:** always current (query combines MV and base delta); **optimizer rewrite** can use an MV without the query naming it; works on external tables.
- **Use when:** result small vs base, expensive computation, queried often, base changes rarely.

| | Materialized view | Dynamic table |
|---|---|---|
| Joins, complex SQL | no | yes |
| Freshness | always current | `TARGET_LAG` (min 1 min) or DOWNSTREAM |
| Compute | serverless | your warehouse |
| Query rewrite | yes | no |
| Pipelines (chains) | no | yes |

### 4.1.10 Caching

| Layer | Where | Lifetime | Cost |
|---|---|---|---|
| **Result cache** (persisted query results) | cloud services | **24 h**, each reuse resets, max **31 days** from first execution | no warehouse needed → free compute; result storage not billed to you |
| **Local disk (warehouse) cache** | SSD of the warehouse nodes | until warehouse **suspends** (or resize changes nodes) | indirect: longer AUTO_SUSPEND costs idle credits |
| **Metadata cache** | cloud services | always | `COUNT(*)`, MIN/MAX, SHOW served without warehouse |

**Result reuse conditions:** exact same query text (case and aliases matter), no nondeterministic functions (`RANDOM`, `UUID_STRING`, `RANDSTR`), no external functions, no hybrid tables, table data unchanged (no DML, no recluster changes), role has privileges on all tables (SHOW: same role), result-affecting config unchanged. Even then reuse is not guaranteed. Turn off for benchmarks: `ALTER SESSION SET USE_CACHED_RESULT = FALSE`. Large results (> 100 KB) use a token valid 6 h.

---

## 4.2 Troubleshooting existing architectures

### 4.2.1 Clustering information and pruning

Workflow:
1. Query Profile → `TableScan`: Partitions scanned vs total. Filter on a column with a function (`WHERE YEAR(order_date) = 2026`) can hurt pruning → rewrite to a range.
2. `SYSTEM$CLUSTERING_INFORMATION('t', '(order_date)')` → high `average_depth`/overlaps = data not organised for that filter.
3. Decide: clustering key (range filters), SOS (point lookups), rewrite predicate, or Optima Metadata (Gen2).
4. `ACCOUNT_USAGE.TABLE_QUERY_PRUNING_HISTORY` shows pruning per table over time.

### 4.2.2 Monitoring: ACCOUNT_USAGE vs INFORMATION_SCHEMA

| | `SNOWFLAKE.ACCOUNT_USAGE` | `<db>.INFORMATION_SCHEMA` |
|---|---|---|
| Latency | **45 min – 3 h** (QUERY_HISTORY ~45 min; metering ~3 h; QUERY_INSIGHTS up to 90 min) | real time |
| Retention | **365 days** | short: QUERY_HISTORY 7 days, WAREHOUSE_LOAD_HISTORY/METERING 14 days, COPY_HISTORY 14 days |
| Dropped objects | included | not included |
| Scope | whole account | the database (table functions) |
| Access | `SNOWFLAKE` database roles (`USAGE_VIEWER`, `GOVERNANCE_VIEWER`, `OBJECT_VIEWER`…) or IMPORTED PRIVILEGES | privileges on the objects |

Key views for performance: `QUERY_HISTORY` (elapsed, queued times, bytes spilled, partitions scanned, `QUERY_TAG`), `WAREHOUSE_LOAD_HISTORY` (`AVG_RUNNING`, `AVG_QUEUED_LOAD`, `AVG_QUEUED_PROVISIONING`, `AVG_BLOCKED`), `QUERY_INSIGHTS`, `QUERY_ACCELERATION_ELIGIBLE`.

```sql
-- Is the warehouse overloaded? (5-min intervals)
SELECT start_time, avg_running, avg_queued_load, avg_queued_provisioning
FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_LOAD_HISTORY
WHERE warehouse_name = 'BI_WH' AND start_time > DATEADD(day, -7, CURRENT_TIMESTAMP())
ORDER BY avg_queued_load DESC LIMIT 20;
```

`AVG_QUEUED_LOAD` > 0 regularly → scale out or separate workloads. `AVG_QUEUED_PROVISIONING` → waits during resume/resize (not overload).

### 4.2.3 Alerts and notifications

```sql
CREATE ALERT long_query_alert
  -- no WAREHOUSE → serverless alert (needs EXECUTE MANAGED ALERT)
  SCHEDULE = '10 MINUTE'
  IF (EXISTS (
      SELECT 1 FROM TABLE(INFORMATION_SCHEMA.QUERY_HISTORY())
      WHERE execution_status = 'RUNNING' AND total_elapsed_time > 1800000))
  THEN CALL SYSTEM$SEND_SNOWFLAKE_NOTIFICATION(
         SNOWFLAKE.NOTIFICATION.TEXT_PLAIN('Long running query detected'),
         SNOWFLAKE.NOTIFICATION.INTEGRATION('slack_webhook_int'));
ALTER ALERT long_query_alert RESUME;   -- alerts are created suspended
```

- Types: **scheduled** (whole data each run) and **on new data** (no SCHEDULE, only new rows, change tracking required).
- Privileges: `EXECUTE ALERT` (granted by ACCOUNTADMIN), `EXECUTE MANAGED ALERT` for serverless, `CREATE ALERT` on schema.
- Helpers: `SNOWFLAKE.ALERT.LAST_SUCCESSFUL_SCHEDULED_TIME()`, `SCHEDULED_TIME()`, `GET_CONDITION_QUERY_UUID()`.
- Notifications: `SYSTEM$SEND_EMAIL` (email notification integration), `SYSTEM$SEND_SNOWFLAKE_NOTIFICATION` (email, webhook – Slack/Teams/PagerDuty, cloud queue).
- Cost: serverless → `SERVERLESS_ALERT_HISTORY`; warehouse alerts → warehouse minimum billing on each run. Infrequent alerts → serverless.
- History: `ALERT_HISTORY`. `SUSPEND_ALERT_AFTER_NUM_FAILURES`.

### 4.2.4 Event tables (logging, tracing, metrics)

- An event table stores logs, trace events (spans) and metrics from UDFs, procedures, Snowpark, SPCS, Native Apps, dynamic tables/tasks events, Cortex Agents observability.
- Default: `SNOWFLAKE.TELEMETRY.EVENTS` is active; you can create your own and set `ALTER ACCOUNT SET EVENT_TABLE = db.sch.my_events` (or at database level).
- Levels (default off/low): `LOG_LEVEL` (`OFF`, `TRACE`, `DEBUG`, `INFO`, `WARN`, `ERROR`, `FATAL`), `TRACE_LEVEL` (`OFF`, `ALWAYS`, `ON_EVENT`), `METRIC_LEVEL` (`NONE`, `ALL`). Set on account, database, schema or the object itself.
- Ingest is serverless (telemetry data ingest is a billed service, budgetable by tag). Higher levels → more events → more cost.
- "Logs don't appear" → check LOG_LEVEL on the object/session and which event table is associated.

### 4.2.5 Snowpipe events monitoring

| Need | Tool |
|---|---|
| Push notification on load errors (auto-ingest and Snowpipe REST) | `CREATE PIPE … ERROR_INTEGRATION = my_notif_int` (notification integration to SNS / Event Grid / Pub/Sub) |
| Pipe state, pending files, last error | `SYSTEM$PIPE_STATUS('db.sch.pipe')` |
| Per-file load results | `COPY_HISTORY` (INFORMATION_SCHEMA function 14 days, ACCOUNT_USAGE 365 days), `VALIDATE_PIPE_LOAD` |
| Credits | `PIPE_USAGE_HISTORY` (`CREDITS_USED`, `BYTES_BILLED`; 365 days, up to 3 h latency) |
| Snowpipe Streaming | channel status (`SHOW CHANNELS`, offset tokens), `SNOWPIPE_STREAMING_FILE_MIGRATION_HISTORY` / client history views (unverified exact names for HP architecture) |
| Custom checks | alert on new data in an event table or on COPY_HISTORY |

---

## 4.3 Cost-efficient architecture

### 4.3.1 Serverless features and credit consumption

**Credit model basics**

- Warehouses: per second, 60 s minimum per resume; idle running time costs.
- Serverless features (Snowpipe, serverless tasks, automatic clustering, SOS, MV maintenance, QAS, replication) have their own per-feature rates; dynamic tables are **not** serverless – they refresh on your warehouse. Rates come from the Serverless Feature Credit Table; billing is per second, each its own bill line.
- **Cloud services**: billed only for the part above **10 % of daily warehouse usage**. Daily adjustment = min(10 % of warehouse credits, cloud services credits). Serverless compute is **not** counted in the 10 % base. Example: warehouse 100 credits, cloud services 8 → 0 billed; cloud services 15 → 5 billed. View: `METERING_DAILY_HISTORY` (`CREDITS_USED_CLOUD_SERVICES`, `CREDITS_ADJUSTMENT_CLOUD_SERVICES`, `CREDITS_BILLED`).
- Cloud-services-heavy patterns: many tiny queries, frequent SHOW/metadata commands, complex compilation, high-frequency COPY listing large stages.

#### Snowpipe vs Snowpipe Streaming

| | Snowpipe (file-based, auto-ingest/REST) | Snowpipe Streaming – high-performance architecture | Snowpipe Streaming – classic |
|---|---|---|---|
| Input | files in stage | rows via SDK/REST, Kafka connector | rows via SDK |
| Latency | ~1 minute | seconds (~5 s) | seconds |
| Billing | **fixed credits per GB loaded** (text: uncompressed; binary: observed size); **no per-file fee** since 2025 (BC/VPS 1 Aug 2025, Std/Ent 8 Dec 2025); no warehouse | **flat rate per uncompressed GB ingested** | serverless compute + active client connections |
| View | `PIPE_USAGE_HISTORY` | (see Streaming cost views) | `SNOWPIPE_STREAMING_CLIENT_HISTORY` (unverified) |
| Pick when | data already lands as files | Kafka/IoT/CDC rows with second-level latency | legacy |

Batch `COPY INTO` on a warehouse is still cheapest when you can load large batches rarely on a warehouse that runs anyway.

#### Serverless vs warehouse (user-managed) tasks

| | Serverless task | User-managed task |
|---|---|---|
| Definition | omit `WAREHOUSE`; optional `USER_TASK_MANAGED_INITIAL_WAREHOUSE_SIZE`, `SERVERLESS_TASK_MIN_STATEMENT_SIZE` (default XSMALL), `SERVERLESS_TASK_MAX_STATEMENT_SIZE` (default XXLARGE), `TARGET_COMPLETION_INTERVAL` | `WAREHOUSE = etl_wh` |
| Billing | actual compute usage, serverless rate (higher per hour than a warehouse – see consumption table), no 60 s minimum per resume | warehouse size × time, 60 s minimum per resume |
| Best for | short/frequent tasks, underutilised warehouses, adaptive sizing | many tasks sharing a warehouse that runs anyway; must-not-fail loads; long procedures |
| Cost view | `SERVERLESS_TASK_HISTORY` | `WAREHOUSE_METERING_HISTORY` |
| Privilege | `EXECUTE MANAGED TASK` | USAGE on warehouse |

Triggered tasks (`WHEN SYSTEM$STREAM_HAS_DATA('s')`) avoid empty runs; serverless triggered tasks require `TARGET_COMPLETION_INTERVAL`.

### 4.3.2 AI and ML cost management

| Service | What you pay | Control / tracking |
|---|---|---|
| **AI functions** (AI_COMPLETE, AI_CLASSIFY, AI_FILTER, AI_AGG…) | **AI Credits** per 1M **input + output** tokens, per model; embeddings input only; warehouse on top (≤ MEDIUM) | `CORTEX_AI_FUNCTIONS_USAGE_HISTORY` / `CORTEX_FUNCTIONS_QUERY_USAGE_HISTORY`; model allowlist/RBAC; smaller models |
| **Vector embeddings** | generation: AI_EMBED input tokens; **storage**: VECTOR column is normal table storage | embed only new/changed rows (stream/DT/incremental); choose dimension wisely |
| **Cortex Search** | (1) **serving**: credits per GB/month of indexed data while serving, **even with zero queries**; (2) **embedding tokens** for inserted/updated rows; (3) **warehouse** for refresh (nothing if no changes); storage | `ALTER CORTEX SEARCH SERVICE s SUSPEND SERVING` / `SUSPEND INDEXING`; longer `TARGET_LAG`; dedicated warehouse ≤ MEDIUM; index only needed columns; `CORTEX_SEARCH_DAILY_USAGE_HISTORY`, `CORTEX_SEARCH_SERVING_USAGE_HISTORY` |
| **Cortex Analyst** | standalone REST: **per message** (successful responses); via Agents: tokens; plus **warehouse** for generated SQL | `CORTEX_ANALYST_USAGE_HISTORY`; dedicated warehouse |
| **Cortex Agents** | AI Credits per 1M tokens (orchestration, by model) **+ every tool** (Analyst, Search, warehouse SQL, custom tools, web search) | `CORTEX_AGENT_USAGE_HISTORY`; observability traces (`SNOWFLAKE.LOCAL.GET_AI_OBSERVABILITY_EVENTS`, token usage + latency per span); separate warehouse per agent; resource budgets |
| **Snowflake CoWork** (formerly Snowflake Intelligence) | AI Credits by tokens of the selected model + services invoked by its agents + warehouse | `SNOWFLAKE_COWORK_USAGE_HISTORY`; **resource budgets** (tag the CoWork object: `ALTER SNOWFLAKE INTELLIGENCE … SET TAG`), **shared resource budgets** per department, **per-user quotas**; enforcement periodic (~2 h low-latency, up to 8 h) → alert at 80 %; block by revoking a dedicated role in a custom action (no direct block action yet) |
| **Cortex Code (CoCo)** | AI Credits | **daily credit usage limits** per surface: `CORTEX_CODE_CLI_DAILY_EST_CREDIT_LIMIT_PER_USER`, `CORTEX_CODE_DESKTOP_…`, `CORTEX_CODE_SNOWSIGHT_…`; account level (`ALTER ACCOUNT`) or per user (`ALTER USER`, overrides); `-1` = no limit (default), `0` = blocked, `n` = blocked when rolling-24h estimate > n; only ACCOUNTADMIN; plus budgets and per-user quotas |
| **SPCS / model serving** | compute pool by instance family × time | MAX_NODES, AUTO_SUSPEND_SECS, suspend services |
| **Fine-tuning** | trained tokens = input × epochs | `CORTEX_FINE_TUNING_USAGE_HISTORY` |

AI Credits are separate from platform credits (no capacity discount; global vs regional routing price). Resource monitors **cannot** limit any of these → budgets, quotas, CoCo limits.

### 4.3.3 Advanced architecture patterns

**Compute and workload types**

| Workload | Compute choice |
|---|---|
| ELT/batch transformations, predictable | Gen2 standard, sized per job, short AUTO_SUSPEND |
| BI dashboards, many users | multi-cluster (STANDARD), longer AUTO_SUSPEND; sub-second → interactive warehouse + interactive tables |
| Ad hoc analysts, unpredictable | Adaptive warehouse (or Gen2 + QAS) |
| Python ML training, big memory | Snowpark-optimized |
| Containers, custom models, GPU | SPCS compute pool |
| Small frequent jobs | serverless tasks/alerts |
| Data loading files | Snowpipe; rows → Snowpipe Streaming |

**Workload separation:** one warehouse per workload type (ingest, transform, BI, data science, AI agents) → no contention, right size per workload, clean cost attribution, separate resource monitors. Don't over-fragment (many idle warehouses each paying minimums).

**Dynamic table configuration**

```sql
CREATE DYNAMIC TABLE stg_orders
  TARGET_LAG = DOWNSTREAM          -- refresh only when a downstream DT needs it
  WAREHOUSE = transform_wh
  REFRESH_MODE = INCREMENTAL       -- AUTO | FULL | INCREMENTAL
  INITIALIZE = ON_SCHEDULE         -- or ON_CREATE (default)
AS SELECT …;

CREATE DYNAMIC TABLE mart_sales
  TARGET_LAG = '15 minutes'        -- freshness requirement only at the end of the chain
  WAREHOUSE = transform_wh
AS SELECT … FROM stg_orders JOIN …;
```

- Cost drivers: **target lag** (shorter → more refreshes), **refresh mode** (incremental cheaper on large tables with small changes; FULL for complex/non-incremental SQL or when most data changes), **warehouse size**. Monitor `DYNAMIC_TABLE_REFRESH_HISTORY`. Suspend DTs you don't need. Sample Q5: DT with `REFRESH_MODE = FULL` on growing doc set = expensive.

### 4.3.4 Cost monitoring, attribution and reporting

**Tagging strategies**

```sql
CREATE TAG governance.tags.cost_center ALLOWED_VALUES 'finance', 'sales', 'it';
ALTER WAREHOUSE finance_wh SET TAG governance.tags.cost_center = 'finance';
ALTER USER jdoe SET TAG governance.tags.cost_center = 'sales';     -- user-level attribution
ALTER SESSION SET QUERY_TAG = 'dashboard:revenue';                  -- query-level

-- Dedicated warehouses → join metering with tags
SELECT tr.tag_value, SUM(m.credits_used) AS credits
FROM SNOWFLAKE.ACCOUNT_USAGE.WAREHOUSE_METERING_HISTORY m
JOIN SNOWFLAKE.ACCOUNT_USAGE.TAG_REFERENCES tr
  ON tr.domain = 'WAREHOUSE' AND tr.object_name = m.warehouse_name
 AND tr.tag_name = 'COST_CENTER'
WHERE m.start_time >= DATE_TRUNC('month', CURRENT_DATE)
GROUP BY 1;

-- Shared warehouse → per-query attribution
SELECT query_tag, SUM(credits_attributed_compute) AS credits
FROM SNOWFLAKE.ACCOUNT_USAGE.QUERY_ATTRIBUTION_HISTORY
WHERE start_time >= DATE_TRUNC('month', CURRENT_DATE)
GROUP BY 1;
```

- Object tags: on warehouses, users, databases, tables, CoWork objects, compute pools → join with metering or used by **custom budgets**.
- `QUERY_TAG`: per session/user/account; attribution in shared warehouses (`QUERY_ATTRIBUTION_HISTORY` excludes idle time).
- Org level: `ORGANIZATION_USAGE` views for multi-account chargeback.

**ACCOUNT_USAGE views for cost**

| View | Use |
|---|---|
| `WAREHOUSE_METERING_HISTORY` | hourly credits per warehouse (compute + cloud services) |
| `METERING_HISTORY` | hourly credits by service type (incl. serverless) |
| `METERING_DAILY_HISTORY` | daily, with cloud services adjustment and billed credits |
| `QUERY_ATTRIBUTION_HISTORY` | credits per query (shared warehouses) |
| `TAG_REFERENCES` | which objects have which tag |
| `AUTOMATIC_CLUSTERING_HISTORY`, `SEARCH_OPTIMIZATION_HISTORY`, `MATERIALIZED_VIEW_REFRESH_HISTORY`, `PIPE_USAGE_HISTORY`, `SERVERLESS_TASK_HISTORY`, `QUERY_ACCELERATION_HISTORY`, `SERVERLESS_ALERT_HISTORY` | serverless features |
| `CORTEX_AI_FUNCTIONS_USAGE_HISTORY`, `CORTEX_SEARCH_DAILY_USAGE_HISTORY`, `CORTEX_ANALYST_USAGE_HISTORY`, `CORTEX_AGENT_USAGE_HISTORY`, `SNOWFLAKE_COWORK_USAGE_HISTORY` | AI |
| `SNOWPARK_CONTAINER_SERVICES_HISTORY` | compute pools |
| `STORAGE_USAGE`, `TABLE_STORAGE_METRICS` | storage incl. Time Travel / Fail-safe |

**Resource monitors vs budgets**

| | Resource monitor | Budget |
|---|---|---|
| Covers | **warehouses only** (+ their cloud services) | warehouses **and** serverless, AI (19 services), SPCS, by object or tag |
| Can stop spend | yes: `SUSPEND` (lets running queries finish), `SUSPEND_IMMEDIATE` (cancels) | not by itself; **custom actions** (stored procedures) at thresholds can suspend/revoke |
| Notify | `NOTIFY` (email; up to 5 non-admin users via `NOTIFY_USERS` for warehouse-level) | email, cloud queues, webhooks; forecast-based daily alert |
| Interval | daily/weekly/monthly/yearly/never, custom start | calendar month (UTC) |
| Latency | near real time | up to 6.5 h; low-latency tier 1 h (12× budget compute cost) |
| Scope | one account-level monitor; many warehouse-level; a warehouse in only one warehouse-level monitor; max 500 warehouses per monitor | account budget (one) + up to 1,000 custom budgets |
| Who | only ACCOUNTADMIN creates/assigns (grant MONITOR/MODIFY to others) | `BUDGET_ADMIN`/`BUDGET_VIEWER`, `BUDGET_CREATOR`, `APPLYBUDGET` on objects |
| Thresholds | % of quota, can exceed 100 %; 1 SUSPEND, 1 SUSPEND_IMMEDIATE, up to 5 NOTIFY | thresholds up to 500 % (CoWork resource budgets) |
| Doesn't cover | serverless, AI, MVs, SPCS; cloud services can't be suspended | hybrid tables; not replicated |

```sql
CREATE RESOURCE MONITOR bi_rm WITH
  CREDIT_QUOTA = 500
  FREQUENCY = MONTHLY
  START_TIMESTAMP = IMMEDIATELY
  TRIGGERS ON 75 PERCENT DO NOTIFY
           ON 100 PERCENT DO SUSPEND
           ON 110 PERCENT DO SUSPEND_IMMEDIATE;
ALTER WAREHOUSE bi_wh SET RESOURCE_MONITOR = bi_rm;

-- Custom budget by tag
CREATE SNOWFLAKE.CORE.BUDGET finops.budgets.sales_budget();
CALL finops.budgets.sales_budget!SET_SPENDING_LIMIT(1000);
CALL finops.budgets.sales_budget!SET_RESOURCE_TAGS([[(SELECT SYSTEM$REFERENCE('TAG','governance.tags.cost_center','SESSION','APPLYBUDGET')),'sales']], 'UNION');
CALL finops.budgets.sales_budget!SET_EMAIL_NOTIFICATIONS('finops_email_int', 'finops@example.com');
```

(The `SET_RESOURCE_TAGS` argument shape follows the docs example pattern; check the exact form in the budget docs before use – partly unverified.)

---

## Checklist and common traps

1. **Queueing vs spilling.** Queueing → scale out (multi-cluster) or separate workloads. Spilling → scale up / Snowpark-optimized. Swapping them is the classic distractor.
2. **ECONOMY saves credits but tolerates queueing.** If an SLA is missed while fewer than max clusters run → STANDARD. Raising MAX_CLUSTER_COUNT doesn't help when max isn't reached.
3. **STATEMENT_QUEUED_TIMEOUT_IN_SECONDS cancels queued queries**; it never makes them run faster.
4. **QAS** = outlier large scans; needs Enterprise; default on only for **new** Gen2 and new multi-cluster warehouses; check with `SYSTEM$ESTIMATE_QUERY_ACCELERATION`; billed separately as serverless.
5. **SOS for point lookups/substring/VARIANT/geo; clustering for ranges.** Clustering on a unique ID is a trap. SOS on a cast column doesn't work.
6. **Optima** requires Gen2 or Adaptive (except Clustering); Indexing is free and best-effort; guaranteed → SOS. Optima Clustering billed per GB ingested.
7. **MV = single table, no joins**; joins/pipelines → dynamic tables. MVs are not tracked by resource monitors.
8. **Result cache**: 24 h, extended up to 31 days, requires identical text and unchanged data; needs no running warehouse. Suspend kills only the **local disk cache**.
9. **Interactive**: 5 s timeout, FALLBACK_WAREHOUSE, AUTO_SUSPEND ≥ 3600, 1 h minimum billing per resume, interactive tables need CLUSTER BY and allow only INSERT OVERWRITE.
10. **Adaptive**: no size/cluster/QAS settings, MAX_QUERY_PERFORMANCE_LEVEL + QUERY_THROUGHPUT_MULTIPLIER, Enterprise+, billed per query; Gen2 better for HTAP-heavy and full control.
11. **Gen2**: not X5L/X6L, not Snowpark-optimized; replicated secondary region must support Gen2.
12. **Resource monitors control warehouses only.** Serverless/AI/SPCS → budgets (custom by tag), CoCo daily limits, CoWork resource budgets, per-user quotas.
13. **Budgets don't stop spend by themselves** – custom actions (stored procedures) do; latency up to 6.5 h (1 h low-latency).
14. **Cloud services**: only the part above 10 % of daily warehouse usage is billed; serverless doesn't count toward the 10 %.
15. **Cortex Search** bills serving per GB/month even without queries → suspend serving / indexing, longer TARGET_LAG, warehouse ≤ MEDIUM.
16. **Cortex Analyst** standalone = per message; within Agents = tokens; SQL always on a warehouse.
17. **ACCOUNT_USAGE** = latency + 365 days + dropped objects; **INFORMATION_SCHEMA** = real time + short retention.
18. **Snowpipe** = per GB, no per-file fee since 2025; **Snowpipe Streaming HP** = per uncompressed GB; Kafka/rows with seconds latency → Streaming.
19. **Serverless tasks** for short/frequent jobs (no 60 s minimum); warehouse tasks when a warehouse runs anyway or the load must not fail.
20. **TARGET_LAG = DOWNSTREAM** on intermediate DTs saves refreshes.
21. **Attribution**: dedicated warehouses → object tags + `WAREHOUSE_METERING_HISTORY` + `TAG_REFERENCES`; shared warehouses → `QUERY_TAG` + `QUERY_ATTRIBUTION_HISTORY`.
22. **SPCS**: a running service keeps the compute pool billed; MAX_NODES caps autoscaling cost.

## Unverified / to double-check

- Snowpipe Streaming classic cost view names (`SNOWPIPE_STREAMING_CLIENT_HISTORY`, `SNOWPIPE_STREAMING_FILE_MIGRATION_HISTORY`) – (unverified).
- `CORTEX_ANALYST_USAGE_HISTORY` and `CORTEX_SEARCH_*` names come from the earlier GES-C02 pack; the current AI pricing page lists only Agent, CoWork and AI Functions views.
- Exact relative rate of serverless tasks vs warehouses – see the Service Consumption Table (not quoted).
- Exact argument shape of the budget `SET_RESOURCE_TAGS` method.
- SPCS billed states (IDLE/ACTIVE/STOPPING/RESIZING, not STARTING/SUSPENDED) come from the earlier GES-C02 pack; the compute pool page fetched here defers to a separate cost section.

## Sources

- Snowflake Optima – https://docs.snowflake.com/en/user-guide/snowflake-optima
- Gen2 standard warehouses – https://docs.snowflake.com/en/user-guide/warehouses-gen2
- Adaptive Compute – https://docs.snowflake.com/en/user-guide/warehouses-adaptive
- Interactive analytics – https://docs.snowflake.com/en/user-guide/interactive
- Multi-cluster warehouses – https://docs.snowflake.com/en/user-guide/warehouses-multicluster
- Query Acceleration Service – https://docs.snowflake.com/en/user-guide/query-acceleration-service
- Snowpark-optimized warehouses – https://docs.snowflake.com/en/user-guide/warehouses-snowpark-optimized
- QUERY_INSIGHTS view – https://docs.snowflake.com/en/sql-reference/account-usage/query_insights
- Persisted query results – https://docs.snowflake.com/en/user-guide/querying-persisted-results
- Clustering keys – https://docs.snowflake.com/en/user-guide/tables-clustering-keys
- Search optimization – https://docs.snowflake.com/en/user-guide/search-optimization-service
- SOS cost estimation – https://docs.snowflake.com/en/user-guide/search-optimization/cost-estimation
- Materialized views – https://docs.snowflake.com/en/user-guide/views-materialized
- SPCS compute pools – https://docs.snowflake.com/en/developer-guide/snowpark-container-services/working-with-compute-pool
- Alerts – https://docs.snowflake.com/en/user-guide/alerts
- Understanding compute cost – https://docs.snowflake.com/en/user-guide/cost-understanding-compute
- Snowpipe billing – https://docs.snowflake.com/en/user-guide/data-load-snowpipe-billing
- Snowpipe Streaming HP cost – https://docs.snowflake.com/en/user-guide/snowpipe-streaming/snowpipe-streaming-high-performance-cost
- Tasks – https://docs.snowflake.com/en/user-guide/tasks-intro
- Resource monitors – https://docs.snowflake.com/en/user-guide/resource-monitors
- Budgets – https://docs.snowflake.com/en/user-guide/budgets
- Snowflake AI pricing – https://docs.snowflake.com/en/user-guide/snowflake-cortex/pricing
- CoCo daily credit limits – https://docs.snowflake.com/en/user-guide/cortex-code/credit-usage-limit
- CoCo cost controls – https://docs.snowflake.com/en/user-guide/cortex-code/cost-controls
- CoWork resource budgets – https://docs.snowflake.com/en/user-guide/snowflake-cortex/snowflake-cowork/cowork-resource-budgets
- Cortex Agents monitoring – https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-monitor
- Parameters (MAX_CONCURRENCY_LEVEL default 8, STATEMENT_TIMEOUT_IN_SECONDS default 2 days) – https://docs.snowflake.com/en/sql-reference/parameters
- Cost attribution – https://docs.snowflake.com/en/user-guide/cost-attributing
- Snowpipe error notifications – https://docs.snowflake.com/en/user-guide/data-load-snowpipe-errors
- Dynamic table target lag – https://docs.snowflake.com/en/user-guide/dynamic-tables-target-lag
- Cortex Search costs – https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-search/cortex-search-costs
