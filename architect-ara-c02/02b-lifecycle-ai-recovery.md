# 2.3–2.5 Lifecycle, AI/Apps, Object Hierarchy & Recovery (ARA-C02)

> Domain 2.0 Snowflake Architecture, second half. Covers objectives **2.3 Create architecture solutions that support development lifecycles and workload requirements**, **2.4 Outline how objects exist within the Snowflake object hierarchy and how the hierarchy impacts an architecture**, **2.5 Establish data restoration and data recovery protocols**.
> Objectives 2.1–2.2 (data models, table types, sharing) are in the other D2 file.
> Verified against docs.snowflake.com on 22 Dec 2026. Anything that could not be verified is marked **(unverified)**.
> AI topics are covered in depth in `../snowflake-genai-specialty/01-overview.md` and `02b-apps-pipelines-models.md`. Here they are kept short and seen from the architect's side: which service fits, who needs which privilege, what it costs, how it is isolated.

---

## Contents

1. [2.3 Data lake, environments and workloads](#1-23-data-lake-environments-and-workloads)
2. [2.3 Development environments and tools](#2-23-development-environments-and-tools)
3. [2.3 Development lifecycle: migration, CI/CD, deployment, rollback](#3-23-development-lifecycle-migration-cicd-deployment-rollback)
4. [2.3 Basic AI and ML pipelines](#4-23-basic-ai-and-ml-pipelines)
5. [2.3 Application development: Streamlit, Snowpark, SPCS, Native Apps](#5-23-application-development)
6. [2.4 Object hierarchy](#6-24-object-hierarchy)
7. [2.5 Data restoration: Time Travel, corruption, cloning, backups](#7-25-data-restoration)
8. [2.5 Fail-safe](#8-25-fail-safe)
9. [2.5 Business continuity and DR: replication, failover, client redirect, WORM](#9-25-business-continuity-and-disaster-recovery)
10. [Recovery decision table](#10-recovery-decision-table)
11. [Checklist and common traps](#checklist-and-common-traps)
12. [Sources](#sources)

---

# 1. 2.3 Data lake, environments and workloads

## 1.1 Storage directory structure (data lake on a stage / external volume)

There is no single "correct" folder tree. What matters is whether the layout supports **pruning, incremental loading, lifecycle and access control**.

Recommended pattern for cloud storage behind an external stage or external volume:

```
s3://corp-lake/
  raw/<source_system>/<entity>/year=2026/month=12/day=22/<file>.parquet   -- landing zone, immutable
  staged/<domain>/<entity>/...                                            -- cleansed (if kept in lake)
  curated/<domain>/<data_product>/...                                     -- Iceberg tables / published
  archive/...                                                             -- storage lifecycle on the cloud side
```

| Design choice | Why it matters in Snowflake |
|---|---|
| Date/hour **partition folders** in the path | External tables can define `PARTITION BY` columns from `METADATA$FILENAME` → partition pruning; COPY/Snowpipe can load by `PATTERN` or prefix |
| **One prefix per source/entity** | Snowpipe auto-ingest event notifications and stage `URL` can be scoped per prefix; storage integration `STORAGE_ALLOWED_LOCATIONS` can be narrowed per zone |
| **Separate prefix (or bucket) per zone** | Different IAM permissions and lifecycle rules (raw = write-once, curated = Snowflake writes Iceberg) |
| Directory table on the stage (`DIRECTORY = (ENABLE = TRUE)`) | Catalog of unstructured files (PDFs, images) for AI pipelines; streams on directory tables drive incremental processing; internal stage files **replicate only when a directory table is enabled** |
| Iceberg tables in `curated/` | Open format, readable by other engines, external volume per zone |

## 1.2 Zones (data warehouse layers)

| Zone (synonyms) | Content | Typical Snowflake objects | Who has access |
|---|---|---|---|
| **Landing / raw / bronze** | Data as delivered, append-only, VARIANT allowed | Stages, Snowpipe/Snowpipe Streaming targets, transient or permanent raw tables | Loader service roles only |
| **Staging / integration / silver** | Typed, cleansed, deduplicated, conformed | Dynamic tables, streams + tasks, dbt models | Engineering roles |
| **Curated / presentation / gold** | Star schemas, data marts, data products, semantic views | Tables, secure views, semantic views, materialized views | Analysts, BI tools, AI agents, shares |
| **Sandbox / lab** | Ad-hoc experiments | Zero-copy clones, schemas per user, transient tables | Data scientists, short-lived |

Architectural rules:
- Map zones to **databases or schemas** (e.g. `RAW_DB`, `TRANSFORM_DB`, `ANALYTICS_DB`) so that grants, replication (database is the unit of replication), cloning and retention can be set per zone.
- **Raw zone with transient tables** saves Fail-safe storage if the source can be replayed. Curated zone stays **permanent** (Time Travel up to 90 days + Fail-safe).
- Use **managed access schemas** in curated zones so only the schema owner (or MANAGE GRANTS) grants privileges.

## 1.3 DevOps and DataOps principles

| Principle | Snowflake implementation |
|---|---|
| Everything as code | DDL in Git; DCM Projects `DEFINE` files; Terraform provider for account infrastructure; dbt for transformations |
| Version control inside Snowflake | Git repository clone (`CREATE GIT REPOSITORY`), Git-synced workspaces |
| Automated testing | dbt tests (`snow dbt execute … test`), data metric functions, CI on a clone |
| Environment parity | Same code with Jinja/variables per environment (DCM, dbt targets, `snow` connections) |
| Fast, cheap environments | **Zero-copy cloning** of databases/schemas for dev, test, CI |
| Observability | Event tables, ACCOUNT_USAGE, task/dynamic table history, alerts |
| Repeatable deployments | CI/CD with Snowflake CLI, `EXECUTE IMMEDIATE FROM` Git files, DCM `PLAN` → `DEPLOY` |

## 1.4 Production, development and sandbox

Two main isolation models:

| | **Separate databases in one account** (`PROD_DB`, `DEV_DB`, `TEST_DB`) | **Separate accounts in one organization** (`ACME-PROD`, `ACME-DEV`) |
|---|---|---|
| Data for dev | Zero-copy clone of prod (instant, cheap) | Cannot clone across accounts → **database replication** to the dev account (the secondary is read-only, so clone it locally to get a writable copy) or **data sharing** (read-only) |
| Isolation of admins | Same ACCOUNTADMIN, same users | Separate ACCOUNTADMIN, users, network policies, auth policies |
| Edition | Same edition for all | Prod can be **Business Critical**, dev Standard/Enterprise |
| Account parameters | Shared (e.g. `MIN_DATA_RETENTION_TIME_IN_DAYS`) | Independent per environment |
| Cost tracking | By warehouse/tags | Natural per account |
| Blast radius of a mistake | Grant error can expose prod | Hard boundary |
| Regulatory separation (PCI, HIPAA) | Weaker | Strong — preferred |
| Overhead | Low | More objects to manage (use Terraform/DCM, replication groups for users/roles) |

**Exam rule of thumb:** "different security/network/edition requirements, separate admins, compliance boundary" → **separate accounts**. "Fast realistic dev/test data, low cost, one team" → **databases (or schemas) + zero-copy clones** in one account.

Sandbox patterns:
- `CREATE SCHEMA sandbox_jan CLONE prod_db.mart;` — instant, storage only for changed micro-partitions.
- Sensitive data: clones keep masking/row access policies attached (policies are mapped to the clone), so the sandbox role still sees masked values. Check the policy body: if it relies on `CURRENT_ROLE()`, dev roles must not be in the "unmasked" list.
- Clean up: sandboxes should be transient (`CREATE TRANSIENT SCHEMA`) or time-boxed; clones of permanent tables keep storage once changed.

## 1.5 Data workloads, workload isolation and multi-workload architecture

Workloads: ingestion (bulk/streaming), transformation (ELT, dynamic tables), BI/interactive, data science/ML, AI (Cortex), applications (Streamlit, SPCS, Native Apps), data sharing, OLTP (hybrid tables / Snowflake Postgres).

**Isolation lever = compute.** Storage is shared; compute is separated by warehouse / compute pool.

| Requirement | Design |
|---|---|
| ELT slows dashboards | **Separate warehouses** per workload (`LOAD_WH`, `TRANSFORM_WH`, `BI_WH`) |
| Many concurrent BI users, queuing | **Multi-cluster warehouse** (Enterprise+), `SCALING_POLICY = STANDARD` for latency |
| Few huge scans delay small queries | **Query Acceleration Service** on the warehouse, or route big jobs to their own warehouse |
| ML training needs lots of memory | **Snowpark-optimized warehouse** |
| GPU, custom containers, long-running services | **SPCS compute pool** |
| Data consumers in another business unit | Data sharing → **consumer pays for its own compute** |
| Cost guardrails per workload | Resource monitors per warehouse, budgets, `STATEMENT_TIMEOUT_IN_SECONDS` per warehouse |
| Serverless background work (clustering, search optimization, Cortex Search refresh, tasks) | Serverless, billed separately; serverless tasks avoid a dedicated warehouse |

## 1.6 Data warehouse; ELT vs ETL

| | **ELT** (load raw, transform inside Snowflake) | **ETL** (transform before loading) |
|---|---|---|
| Where transformation runs | Snowflake warehouses (SQL, dbt, dynamic tables, Snowpark) | External tool / Spark / Openflow processors |
| Raw data kept | Yes (raw zone → replay, audit, new use cases) | Often not |
| Snowflake recommendation | **Default** — elastic compute, schema-on-read with VARIANT | When data must be filtered/masked before it lands (e.g. PII must never enter the platform), heavy non-SQL processing, or a legacy tool |
| Typical tools | COPY/Snowpipe + dbt / dynamic tables / tasks | Informatica, Matillion (can also do ELT push-down), Spark |

---

# 2. 2.3 Development environments and tools

## 2.1 Workspaces

Snowsight **Workspaces** is the file-based IDE (SQL, Python, notebooks, dbt projects) that replaces worksheets as the main editor.

| Workspace type | Storage | Access | Editing model | Typical use |
|---|---|---|---|---|
| **Private** | User's **Personal Database (PDB)** | Only the user | Changes visible immediately | Ad-hoc, admin, personal projects |
| **Git-synced** (private + Git) | PDB, synced to an external Git repo | User; Git for collaboration | Commit/push/pull from the workspace | Production code, multi-file projects |
| **Shared** | **Schema object** in a standard database/schema, RBAC-governed | Roles (READ / WRITE / OWNERSHIP) | **Draft → publish** per file | Team collaboration in Snowflake |

## 2.2 Shared Workspaces

- Created in a database and schema. Required: OWNERSHIP on the schema **or** USAGE on the database + USAGE and **CREATE WORKSPACE** on the schema.
- Privileges on the workspace: **READ** (view), **WRITE** (create/edit/delete files, includes READ), **OWNERSHIP** (one owner role).
- **Access to workspace files does not grant access to data or compute.** Users run the code with their own role.
- Edits are **drafts** visible only to the editor until **published**; publish history, compare, restore earlier versions. Upload/rename/delete take effect immediately.
- Sharing with a role requires that the role has USAGE on the workspace's database.

```sql
GRANT USAGE ON DATABASE dev_tools TO ROLE data_eng;
GRANT USAGE, CREATE WORKSPACE ON SCHEMA dev_tools.workspaces TO ROLE data_eng;
-- then create the shared workspace in Snowsight and share it with roles (READ/WRITE)
```

## 2.3 Workspace replication (multi-region DR)

- Replication/failover groups copy workspaces to secondary accounts; **secondary workspaces are read-only** until promotion.
- **Shared workspaces** replicate when their **database** is in the group.
- **Private workspaces** replicate when their **owning users** are replicated (`OBJECT_TYPES = USERS`) — this requires **Business Critical**.
- **Failover/failback** requires Business Critical.
- **LOCAL** workspaces (in a `LOCAL` schema) are not replicated.
- Not preserved: query results, selected role/warehouse/database/schema context of files. **Git integration must be reconfigured after failover.** Existing user workspaces in the secondary may be lost on the first refresh.

```sql
-- ORGADMIN enables replication on both accounts
USE ROLE ORGADMIN;
SELECT SYSTEM$GLOBAL_ACCOUNT_SET_PARAMETER('myorg.prod_eu', 'ENABLE_ACCOUNT_DATABASE_REPLICATION', 'true');

-- primary (Business Critical)
CREATE FAILOVER GROUP dev_tools_fg
  OBJECT_TYPES = USERS, ROLES, DATABASES
  ALLOWED_DATABASES = dev_tools              -- contains the shared workspaces
  ALLOWED_ACCOUNTS = myorg.dr_us
  REPLICATION_SCHEDULE = '10 MINUTE';

-- secondary
CREATE FAILOVER GROUP dev_tools_fg AS REPLICA OF myorg.prod_eu.dev_tools_fg;
```

## 2.4 Snowflake CoCo (formerly Cortex Code)

Agentic AI coding assistant for **developers and admins**.

| Surface | Status (Dec 2026) | Notes |
|---|---|---|
| CoCo in Snowsight | GA | In Workspaces and Admin pages: generate/explain/fix SQL with diffs, notebooks, dbt, admin tasks |
| CoCo Desktop | GA (macOS, Windows) | Standalone IDE |
| CoCo CLI (`cortex`) | GA | Local shell, files, Git, `AGENTS.md`, skills, MCP, full RBAC |
| CoCo for Excel / Google Sheets, Agent SDK | Preview | Queries run under the user's role |

Architect angle:
- **Runs with the user's role** — it can only see and change what that role can. RBAC, masking and row access policies apply.
- Requires **cross-region inference** to be enabled (Snowsight, Desktop, CLI).
- Billed by **tokens**; admins set **daily credit usage limits** (docs "Cost controls for CoCo"; exact parameter names not verified here).
- CoCo ≠ CoWork: CoWork (formerly Snowflake Intelligence) is for business users asking questions; CoCo is for building.

## 2.5 Snowflake CLI (`snow`)

Open-source CLI for developers and CI/CD; replaces SnowSQL for new work.

| Area | Commands (examples) |
|---|---|
| Connections | `snow connection add`, `snow connection test`, `snow connection list`; config in `config.toml` / `connections.toml`; `--temporary-connection` + env vars in CI |
| SQL | `snow sql -q "…"`, `snow sql -f deploy.sql` (supports templating variables) |
| Objects | `snow object list warehouse`, `snow object describe table …`, `snow object create …`, `snow object drop …` |
| Stages | `snow stage copy ./files @stage`, `snow stage list-files` |
| Git | `snow git fetch`, `snow git execute @repo/branches/main/scripts/*.sql` |
| Native Apps | `snow app init`, `snow app run` (dev install), `snow app deploy`, `snow app version create`, `snow app teardown`; project defined in `snowflake.yml` |
| Streamlit / Snowpark | `snow streamlit deploy`, `snow snowpark build` / `deploy` |
| SPCS | `snow spcs compute-pool …`, `snow spcs service …`, `snow spcs image-registry login` |
| **dbt** | `snow dbt deploy <name>`, `snow dbt execute <name> run|build|test|…`, `snow dbt list`, `describe`, `drop` |
| DCM | DCM Projects management via CLI (separate docs page; exact subcommands **(unverified)**) |

`snow dbt` details (CLI ≥ 3.13.0):
- `deploy` uploads the local project and creates/replaces a **DBT PROJECT** object (`--force` = `CREATE OR REPLACE`, may drop run history).
- Project folder must contain `dbt_project.yml` and `profiles.yml` (or `dbt_projects_profiles.yml`, which wins if both exist). The profile must define `type: snowflake`, `database`, `schema`, `role`; keep `account`/`user` as placeholders, credentials come from CI secrets.
- `execute` runs build, compile, deps, run, seed, snapshot, test, etc.; `--run-async`; `--dbt-version`; `--env`/`--env-vars` (CLI 3.28+).

```bash
snow dbt deploy sales_dbt --source ./dbt --connection ci
snow dbt execute sales_dbt build --connection ci
```

## 2.6 Snowflake Postgres

- Managed **PostgreSQL instances** run from Snowflake: each instance is a Postgres server on a **dedicated Snowflake-managed VM** with attached disks, in an isolated private network.
- Any Postgres client/ORM connects; built-in **PgBouncer** connection pooling; network control via firewall rules or **Private Link**.
- Postgres **major versions 16–19**; AWS and Azure (not GCP at the time of writing).
- Use when: high-throughput, high-concurrency **operational (OLTP)** database, apps that need Postgres-specific features/extensions, **lift-and-shift of existing Postgres apps without code changes**.
- Customer responsibilities: credentials and password policies, authentication, network rules, SSL verification, Postgres users/roles.

| Need | Hybrid tables | Snowflake Postgres |
|---|---|---|
| Existing Postgres app, ORM, no code change | ✗ (Snowflake SQL dialect) | ✓ |
| Single-row lookups + analytics in one Snowflake SQL engine, Snowflake RBAC/governance | ✓ | Postgres's own RBAC |
| Postgres extensions | ✗ | ✓ |

## 2.7 Snowflake Terraform provider

- Provider `snowflakedb/snowflake` (moved from Snowflake-Labs; now officially supported). Declarative, state-based management of **account infrastructure**: warehouses, databases, schemas, roles, grants, users, network policies, integrations, resource monitors.
- Strength: multi-account / multi-cloud IaC, same tool as the cloud infrastructure (S3 buckets, IAM roles for storage integrations), plan/apply review.
- Weakness: state file stored outside Snowflake; drift when people change objects manually; not ideal for data-level transformations (use dbt) or fine-grained table DDL with data (renaming a column may become drop/create).
- Typical split: **Terraform = platform/account objects**; **dbt / DCM = database objects and transformations**.

## 2.8 Git repositories in Snowflake

- A **Git repository object** is a **read-only local clone** of a remote repo (GitHub, GitLab, Bitbucket, Azure DevOps, AWS CodeCommit). You cannot commit or push through it (use Git-synced workspaces for that).
- Setup: API integration with `API_PROVIDER = git_https_api` (+ secret for private repos) → `CREATE GIT REPOSITORY`.
- `ALTER GIT REPOSITORY … FETCH` syncs branches/tags/commits; code uses the version from the last fetch.
- Uses: `EXECUTE IMMEDIATE FROM` a `.sql` file, handler code/imports for procedures and UDFs, tasks.

```sql
CREATE SECRET git_pat TYPE = PASSWORD USERNAME = 'ci-bot' PASSWORD = '<token>';
CREATE API INTEGRATION git_int
  API_PROVIDER = git_https_api
  API_ALLOWED_PREFIXES = ('https://github.com/acme')
  ALLOWED_AUTHENTICATION_SECRETS = (git_pat)
  ENABLED = TRUE;
CREATE GIT REPOSITORY ops.git.platform
  API_INTEGRATION = git_int
  GIT_CREDENTIALS = git_pat
  ORIGIN = 'https://github.com/acme/platform.git';

ALTER GIT REPOSITORY ops.git.platform FETCH;
EXECUTE IMMEDIATE FROM @ops.git.platform/branches/main/deploy/release_42.sql;
```

## 2.9 DCM Projects (Database Change Management)

- Native, **declarative** "objects as code" inside Snowflake: you describe the desired state, Snowflake computes and applies the changes.
- Definition files use **`DEFINE`** statements (`DEFINE DATABASE …`, `DEFINE TABLE …`, roles, warehouses, grants, dynamic tables, semantic views…); order doesn't matter; **Jinja2** templating for per-environment values; `manifest.yml`.
- Workflow: `EXECUTE DCM PROJECT <name> PLAN` (preview, `plan_result.json`) → deploy (`deploy_result.json`).
- **Drift detection:** run PLAN against the current account state to find changes made outside DCM, then redeploy.
- Recommendation: **one DCM project object per target environment** (dev/staging/prod); Git for collaboration.
- Status: product page shows no overall preview label; some object types/grants are "still in preview" and migration tools are experimental. Treat details as evolving.

```sql
-- definitions/infra.sql (Jinja)
DEFINE DATABASE {{env}}_SALES;
DEFINE SCHEMA {{env}}_SALES.MART;
DEFINE WAREHOUSE {{env}}_TRANSFORM_WH WAREHOUSE_SIZE = 'SMALL' AUTO_SUSPEND = 60;

EXECUTE DCM PROJECT finance_infra PLAN;   -- review changes / drift
```

### Tool choice

| Need | Best fit |
|---|---|
| Account infra across many accounts + cloud resources together | Terraform provider |
| Declarative DB objects natively in Snowflake, plan + drift, no external state | **DCM Projects** |
| SQL transformations, tests, lineage | dbt (dbt Projects on Snowflake, `snow dbt`) |
| Run versioned imperative scripts from Git inside Snowflake | Git repository + `EXECUTE IMMEDIATE FROM` |
| Scripting from CI runners | Snowflake CLI |
| AI-assisted authoring | CoCo |

---

# 3. 2.3 Development lifecycle: migration, CI/CD, deployment, rollback

## 3.1 Migration

Typical phases for a migration to Snowflake (Teradata, Oracle, SQL Server, Redshift, Hadoop):
1. **Assess** — inventory objects, workloads, dependencies (SnowConvert AI for code conversion assessment).
2. **Schema and code conversion** — DDL, views, procedures (SnowConvert AI), naming, data types.
3. **Historical data load** — export to cloud storage → COPY INTO; for very large volumes physical transfer appliances.
4. **Incremental sync** — CDC (Openflow, partner tools, Snowpipe/Streaming) while both systems run in parallel.
5. **Validate** — row counts, checksums/aggregates, query result comparison.
6. **Cut-over** — repoint BI/apps, freeze old system, keep it read-only for a fallback window.

Architect points: migrate **"lift and shift" first, then optimize** (clustering, dynamic tables) — or re-architect only where the old design fights Snowflake (indexes, heavy procedural loops, row-by-row updates).

## 3.2 CI and CD

```
feature branch → PR → CI:
   snow connection (key-pair / WIF / PAT from CI secrets)
   CREATE DATABASE ci_<pr> CLONE prod_db;          -- realistic data, zero-copy
   deploy changes to ci_<pr> (DCM PLAN/DEPLOY, snow dbt deploy/execute build, snow sql -f)
   run tests (dbt tests, data metric functions, assertions)
   DROP DATABASE ci_<pr>;
merge → CD:
   deploy to TEST → approvals → deploy to PROD
```

- Authentication for pipelines: **key-pair**, **Workload Identity Federation** (no secrets, uses the CI provider's identity, e.g. GitHub Actions OIDC) or **PATs** — never passwords (password-only service users are blocked by MFA rollout).
- Use a dedicated **service user** (`TYPE = SERVICE`) and a deployment role.

## 3.3 Deployment patterns

| Pattern | How | Note |
|---|---|---|
| Blue/green schema or table | Build new version in `X_NEW`, then `ALTER SCHEMA x SWAP WITH x_new` / `ALTER TABLE t SWAP WITH t_new` | Atomic metadata swap; consumers see the switch instantly |
| Declarative (DCM, Terraform) | Plan → review → apply | Safe for objects; data-changing DDL must be reviewed |
| Imperative migrations (scripts numbered V1, V2 …) | `EXECUTE IMMEDIATE FROM` Git, schemachange-style tools | Need a change-history table |
| Native App releases | Versions/patches + release directives | Consumers upgraded by provider |

## 3.4 Rollback process

| Situation | Rollback |
|---|---|
| Bad deployment of logic (views, procedures) | Redeploy previous Git commit/tag |
| Bad DML/transformation on data | **Time Travel**: `CREATE TABLE t_fix CLONE t BEFORE(STATEMENT => '<query_id>')` → `SWAP WITH` |
| Planned risky release | Take a **pre-release clone** (`CREATE SCHEMA mart_pre_r42 CLONE mart`) → on failure `ALTER SCHEMA mart SWAP WITH mart_pre_r42` |
| Dropped object | `UNDROP` within Time Travel |
| Need guaranteed restore point beyond Time Travel / immune to deletion | **Backups** (backup set) → `CREATE … FROM BACKUP SET` |
| Native App | Set release directive back to a previous version/patch |

Remember: rollback by clone/swap brings back **data and structure**, but **grants on the container are not cloned** (use `COPY GRANTS` for tables/views, or re-grant), and tasks in clones are **suspended**.

---

# 4. 2.3 Basic AI and ML pipelines

## 4.1 Snowflake ML functions (SQL, no ML expertise needed)

| Function class | Use case | Training | Inference |
|---|---|---|---|
| `SNOWFLAKE.ML.FORECAST` | Demand, sales, capacity per series (single or multi-series, exogenous variables) | `CREATE SNOWFLAKE.ML.FORECAST m(INPUT_DATA => TABLE(v), SERIES_COLNAME => 'store', TIMESTAMP_COLNAME => 'ds', TARGET_COLNAME => 'y');` | `CALL m!FORECAST(FORECASTING_PERIODS => 14);` |
| `SNOWFLAKE.ML.ANOMALY_DETECTION` | Outliers in time series (sensor, revenue, cost) | `CREATE SNOWFLAKE.ML.ANOMALY_DETECTION m(INPUT_DATA => …, TIMESTAMP_COLNAME => …, TARGET_COLNAME => …, LABEL_COLNAME => '');` | `CALL m!DETECT_ANOMALIES(INPUT_DATA => …, TIMESTAMP_COLNAME => …, TARGET_COLNAME => …);` |
| `SNOWFLAKE.ML.CLASSIFICATION` | Binary/multi-class prediction on tabular data (churn, lead scoring) | `CREATE SNOWFLAKE.ML.CLASSIFICATION m(INPUT_DATA => …, TARGET_COLNAME => 'churned');` | `SELECT m!PREDICT(INPUT_DATA => OBJECT_CONSTRUCT(*)) FROM …;` |
| Top Insights | Drivers of a metric change | — | `SNOWFLAKE.ML.TOP_INSIGHTS` |

Architect points: models are **schema-level objects** (need `CREATE SNOWFLAKE.ML.<CLASS>` on the schema); training/inference run on the **current warehouse** (larger/Snowpark-optimized for big training sets); schedule retraining + inference with **tasks**; results written to tables for BI. For custom models → Snowpark ML / Model Registry / SPCS.

## 4.2 Cortex AI services — what to choose

| Need | Service | Architect notes |
|---|---|---|
| Row-level LLM tasks in SQL pipelines (classify, extract, summarize, translate, sentiment, parse documents) | **Cortex AI Functions** (`AI_COMPLETE`, `AI_CLASSIFY`, `AI_EXTRACT`, `AI_PARSE_DOCUMENT`, `AI_AGG`…) | Token-billed; warehouse only orchestrates (≤ MEDIUM is enough); privilege `SNOWFLAKE.CORTEX_USER` / `AI_FUNCTIONS_USER` (CORTEX_USER is granted to PUBLIC by default → revoke to restrict); run incrementally (streams/tasks, dynamic tables) to avoid reprocessing |
| Semantic search / RAG over text | **Cortex Search** (`CREATE CORTEX SEARCH SERVICE … TARGET_LAG … WAREHOUSE …`) | Hybrid vector + keyword; refresh warehouse + serving cost (index size × time) + embeddings; consumers need **USAGE on the service**; replication of Cortex Search services needs Business Critical |
| Natural language → SQL over structured data | **Cortex Analyst** over a **semantic view** (metrics, dimensions, synonyms, verified queries) | Accuracy comes from the semantic view (metrics with explicit aggregation, VQR); caller needs SELECT on underlying tables |
| One conversational interface over structured + unstructured + actions | **Cortex Agents** (`CREATE AGENT`, tools: Analyst, Search, custom procedures, MCP connectors) | Agent runs with the **caller's role**; threads keep multi-turn context; `SNOWFLAKE.CORTEX_AGENT_USER` + USAGE on agent + privileges on all tool objects |
| Business users' chat UI | **Snowflake CoWork** (formerly Snowflake Intelligence) on top of agents | No app to build |

## 4.3 Snowflake-managed MCP server and external connectors

| | **Snowflake-managed MCP server** | **MCP connectors** (external MCP servers: Slack, Jira, Gmail, GitHub…) |
|---|---|---|
| Direction | External AI client (Claude, Cursor, custom agent) → **Snowflake tools** | Snowflake agent → **external system** |
| Object | `CREATE MCP SERVER … FROM SPECIFICATION $$ tools: … $$` (Analyst, Search, agent, SQL execution, UDF/procedure tools) | `CREATE API INTEGRATION … API_PROVIDER = external_mcp` + `CREATE EXTERNAL MCP SERVER` |
| Access control | **USAGE on the MCP server** + privileges on every underlying object (USAGE on search service, SELECT on semantic view tables, USAGE on agent/function) — access to the server ≠ access to the tools | OAuth per user to the external system; agent spec references the MCP server |
| Network | Endpoint `https://<account>.snowflakecomputing.com/api/v2/databases/<db>/schemas/<schema>/mcp-servers/<name>`; network policies apply | Egress controlled by the integration's allowed prefixes |
| Data residency note | Tool results leave Snowflake to the client's model | Snowflake calls third-party endpoints |

---

# 5. 2.3 Application development

## 5.1 Streamlit in Snowflake — warehouse runtime vs container runtime

| Aspect | **Warehouse runtime** | **Container runtime** |
|---|---|---|
| Instance model | Personal instance **per viewer**, on demand | **One shared, long-running instance** for all viewers |
| App code runs on | Virtual warehouse (also runs queries) | **Compute pool** node; queries on `QUERY_WAREHOUSE` |
| Packages | Snowflake Conda channel (`environment.yml`) | **PyPI** (`requirements.txt` / `pyproject.toml`), external access integration to install |
| Versions | Python 3.9–3.11, Streamlit 1.22+ (limited) | Python 3.11, Streamlit 1.50+ |
| Caching | Not shared across sessions | Shared memory/disk, full caching |
| Cost | Warehouse per second while viewers active | Containers cheaper per minute → better for frequently used apps |
| Startup | Slower per viewer | Faster per viewer, slower deploy |
| Rights | Owner's rights | Owner's rights by default, **supports restricted caller's rights** |
| Cortex Agents API from the app | Not supported (per GenAI pack research) | Supported |

### Restricted caller's rights

- App queries run with the **viewer's privileges**, but **only those the admin explicitly allowed via caller grants**. Default is owner's rights.
- **Container runtime only** (Streamlit ≥ 1.53.1). Errors in warehouse runtime and local development.
- Code: `st.connection("snowflake-callers-rights")` (caller) vs `st.connection("snowflake")` (owner); one app can use both.
- Grants: admin grants `MANAGE CALLER GRANTS ON ACCOUNT` to a manager role → manager grants the **app owner role** `CALLER USAGE` on DB/schema, `CALLER SELECT` on tables (+ normal USAGE on warehouse).
- Uses the viewer's **default role** (not the Snowsight-selected one); token valid 2 minutes from session start → create the connection at the top of the script; cache with `scope="session"`.
- Use case: row access policies must filter per viewer; different users see different data in the same app.

```sql
GRANT MANAGE CALLER GRANTS ON ACCOUNT TO ROLE app_sec_admin;
USE ROLE app_sec_admin;
GRANT CALLER USAGE ON DATABASE sales TO ROLE sales_app_owner;
GRANT CALLER USAGE ON SCHEMA sales.mart TO ROLE sales_app_owner;
GRANT CALLER SELECT ON TABLE sales.mart.orders TO ROLE sales_app_owner;
```

## 5.2 Snowpark

- DataFrame API (Python, Java, Scala) pushed down to SQL on warehouses; UDFs/UDTFs/stored procedures; vectorized UDFs; **pandas on Snowflake** (Modin) for pandas syntax at scale; **Snowpark Connect** for Spark code.
- Memory-heavy single-node work (ML training in a procedure) → **Snowpark-optimized warehouse**.
- External calls need **external access integrations**; packages from the Anaconda channel or Artifact Repository (PyPI).

## 5.3 Snowpark Container Services (SPCS)

| Concept | What |
|---|---|
| **Image repository** | `CREATE IMAGE REPOSITORY` — OCI registry inside Snowflake (schema object) |
| **Compute pool** | Account-level set of VM nodes: `CREATE COMPUTE POOL p MIN_NODES = 1 MAX_NODES = 3 INSTANCE_FAMILY = CPU_X64_S;` (GPU families available); auto-suspend; billed per node-time |
| **Service** | Long-running (web app, API, model server): `CREATE SERVICE … IN COMPUTE POOL p FROM SPECIFICATION …` |
| **Job service** | Runs to completion (batch, training): `EXECUTE JOB SERVICE IN COMPUTE POOL p NAME = j FROM SPECIFICATION …` — can be **called from a task** for scheduling |
| **Service function** | SQL function that calls a service endpoint |

Networking:
- **Ingress:** endpoints private by default; `public: true` exposes via Snowflake-assigned hostname with Snowflake authentication; owner role needs **`BIND SERVICE ENDPOINT` on the account**. Requests time out after 90 s → make long operations async.
- **Service-to-service:** via endpoints defined in specs; containers in one instance via localhost.
- **Egress:** **no internet by default** → **external access integration** with egress network rules (full hostnames, no wildcards; ports 22, 80, 443, 1024+); owner role needs USAGE on the EAI and READ on secrets. Private connectivity via `SYSTEM$PROVISION_PRIVATELINK_ENDPOINT` + `PRIVATE_HOST_PORT` network rule.
- **ACCOUNTADMIN cannot create services** → use a dedicated role.

## 5.4 Native App Framework

- Provider builds an **application package** (manifest.yml, setup script, Streamlit UI, procedures/UDFs, optionally **containers via SPCS**) → publishes via a **listing** (Marketplace or private) → consumer installs an **APPLICATION** object in **their own account**.
- Consumer data never leaves the consumer account; provider IP (code) is protected; consumer grants access via **references** and **application roles**; requested account privileges are approved by the consumer.
- Versioning: versions and patches, **release directives** control which version consumers get (also rollback).
- Development: `snow app init/run/deploy/version`; event sharing + telemetry for provider support.
- Use when: distribute logic/apps to other Snowflake accounts (vs data sharing = distribute data only).

---

# 6. 2.4 Object hierarchy

```
ORGANIZATION  (ORGADMIN / organization account with GLOBALORGADMIN)
 └─ ACCOUNT   (edition, region, cloud; ACCOUNTADMIN)
     ├─ Account-level objects: USERS, ROLES (account roles), WAREHOUSES, RESOURCE MONITORS,
     │   COMPUTE POOLS, INTEGRATIONS (storage, API, security, notification, external access, catalog),
     │   NETWORK POLICIES, CONNECTIONS, REPLICATION/FAILOVER GROUPS, SHARES, DATABASES, EXTERNAL VOLUMES
     └─ DATABASE  (standard | catalog-linked | shared/imported e.g. SNOWFLAKE)
         ├─ DATABASE ROLES
         └─ SCHEMA (standard or MANAGED ACCESS)
             └─ Schema objects: tables (all types), views, semantic views, stages, file formats,
                sequences, pipes, streams, tasks, UDFs, procedures, policies (masking, RAP, auth,
                password, session, backup), tags, secrets, network rules, Cortex Search services,
                agents, MCP servers, services (SPCS), image repositories, Streamlit apps, notebooks,
                Git repositories, backup sets, DBT projects, shared workspaces, alerts, models
```

How the hierarchy impacts architecture:

| Fact | Consequence |
|---|---|
| Privileges are **not inherited downward** automatically — USAGE is needed on DB **and** schema, then privilege on the object | Every access path = 3 grants; use future grants / managed access |
| **Roles and warehouses are account-level** | Not cloned or shared with databases; must be replicated with replication/failover groups (`ROLES`, `WAREHOUSES`) in Business Critical |
| **Database is the unit** of replication, cloning (with all children), retention inheritance and sharing | Group objects with the same DR/sharing/retention needs in the same database |
| **Database roles** live inside a database | Can be granted to shares (differentiated access for consumers); replicate and clone with the database; cannot be granted directly to users (via account role) |
| Account roles cannot be granted to shares | Use database roles for shares |
| Parameters cascade **account → database → schema → table** (e.g. `DATA_RETENTION_TIME_IN_DAYS`), lowest level wins (except `MIN_DATA_RETENTION_TIME_IN_DAYS` floor) | Set defaults at DB level per zone |
| Warehouses are not tied to databases | Any warehouse can query any database the role can access → isolation by warehouse grants |
| Separate accounts = separate everything account-level | Strong isolation for prod/dev, different editions |

### Standard databases
Normal permanent (or `TRANSIENT`) databases; can be cloned, replicated, shared; Time Travel and Fail-safe per table type.

### Catalog-linked databases
- A database **linked to an external Iceberg REST catalog** (e.g. Snowflake Open Catalog, Polaris, Unity via REST) **or AWS Glue** through a catalog integration: `CREATE DATABASE lake_db LINKED_CATALOG = (CATALOG = 'my_catalog_int');`
- Snowflake **polls the catalog** (`SYNC_INTERVAL_SECONDS`, default 30) and **auto-discovers namespaces as schemas and Iceberg tables** — no per-table DDL. Optional `ALLOWED_NAMESPACES`, `BLOCKED_NAMESPACES`, `ALLOWED_WRITE_OPERATIONS` (default `ALL`, `NONE` = read-only), `EXTERNAL_VOLUME` (if the catalog doesn't vend credentials).
- Write support: create schemas, externally managed Iceberg tables, DML (position deletes, not equality deletes).
- **Limitations: replication and cloning not supported; `UNDROP ICEBERG TABLE` not supported; remote catalog access control isn't synced** (govern with Snowflake RBAC, masking, tags). Sharing via direct share/listing supported for REST-based ones.
- Health: `SYSTEM$CATALOG_LINK_STATUS`.

### Default-shared SNOWFLAKE database
- System-defined, **read-only, imported (shared) database** in every account: `ACCOUNT_USAGE` (≈1-year history, latency up to hours), `ORGANIZATION_USAGE`, `READER_ACCOUNT_USAGE`, `DATA_SHARING_USAGE`, `CORTEX`, `ML` classes, `LOCAL`, etc.
- Access: `GRANT IMPORTED PRIVILEGES ON DATABASE SNOWFLAKE TO ROLE …` (all) or granular **SNOWFLAKE database roles**: `OBJECT_VIEWER`, `USAGE_VIEWER`, `GOVERNANCE_VIEWER`, `SECURITY_VIEWER`; AI: `CORTEX_USER`, `AI_FUNCTIONS_USER`, `CORTEX_ANALYST_USER`, `CORTEX_AGENT_USER`.
- Cannot be cloned, modified or replicated; each account has its own (usage history is not replicated).

---

# 7. 2.5 Data restoration

## 7.1 Time Travel

| | Standard Edition | Enterprise Edition and higher |
|---|---|---|
| Permanent objects | default 1, max **1** day (0 allowed) | default 1, **0–90** days |
| Transient / temporary | 0 or 1 day | 0 or 1 day |
| Fail-safe after Time Travel | 7 days (permanent only) | 7 days (permanent only) |

Parameters:
- `DATA_RETENTION_TIME_IN_DAYS` — on account, database, schema, table; lowest explicit level wins.
- `MIN_DATA_RETENTION_TIME_IN_DAYS` — **account-level only, ACCOUNTADMIN**; does not replace the object setting; **effective retention = MAX(DATA_RETENTION_TIME_IN_DAYS, MIN_DATA_RETENTION_TIME_IN_DAYS)**. A 0 on a table is overridden by a higher minimum. Use it to stop teams disabling Time Travel.

Querying and restoring:
```sql
SELECT * FROM orders AT(TIMESTAMP => '2026-12-21 08:00:00'::TIMESTAMP_LTZ);
SELECT * FROM orders AT(OFFSET => -60*30);                 -- 30 minutes ago (seconds)
SELECT * FROM orders BEFORE(STATEMENT => '01b2c3…');        -- state just before a query
CREATE TABLE orders_fix CLONE orders BEFORE(STATEMENT => '01b2c3…');
ALTER TABLE orders SWAP WITH orders_fix;                    -- atomic restore, keep bad copy for audit
UNDROP TABLE orders;  UNDROP SCHEMA mart;  UNDROP DATABASE sales;
```

Rules and traps:
- Request outside the retention period → error.
- `UNDROP` restores **in place** to the latest pre-drop state; **fails if an object with the same name exists** → rename the existing one first. Tables/schemas restore into the current schema/database. Privilege: CREATE privilege for the object type on the container (plus object-specific requirements).
- **Dropped container:** child objects are retained for the **parent's** retention, even if they had their own longer setting → drop children explicitly first if their retention must be honored.
- **Reducing retention:** data outside the new period moves to Fail-safe (permanent) by a background process. **Increasing** extends data still in Time Travel.
- Retention **0** = Time Travel off; dropped objects with 0 days cannot be UNDROPped; changes go to Fail-safe (permanent) or are deleted (transient).
- Cost: changed/deleted micro-partitions are stored for the retention period (high-churn tables with 90 days = expensive) → raw/staging zones often transient with 0–1 day.

## 7.2 Data corruption impacts

"Corruption" here means logically wrong data (bad ETL, wrong UPDATE/MERGE, wrong file loaded, malicious deletion), not hardware failure (Snowflake handles storage durability).

| Impact | Why | Protocol |
|---|---|---|
| Corruption **replicates** to secondaries on the next refresh | Replication copies the current state, not history; secondaries keep their own Time Travel | Replication is **not a backup**; restore via Time Travel on primary (or secondary's own Time Travel if caught in time), backups |
| Downstream objects (dynamic tables, streams, MVs, shares, extracts) propagate bad data | Incremental pipelines consume it | Suspend tasks/dynamic tables, identify `query_id` in QUERY_HISTORY / ACCESS_HISTORY, restore source with `BEFORE(STATEMENT)`, then full refresh downstream |
| Corruption noticed after Time Travel window | History gone from Time Travel | Fail-safe (Support, best effort, days) or **backups** |
| Ransomware / insider deletes data and shortens retention | Time Travel can be set to 0 by an owner | `MIN_DATA_RETENTION_TIME_IN_DAYS`, **backups with retention lock (WORM)**, least privilege for OWNERSHIP |
| Cloned table from corrupted source | Clone copies the state at the point in time | Clone with `AT/BEFORE` a point before the corruption |
| Streams on a restored (swapped/re-created) table | Stream offset tied to the old table → stale/invalid | Recreate streams after restore |

## 7.3 Cloning (zero-copy)

`CREATE <object> <name> CLONE <source> [AT | BEFORE (...)]` — metadata-only for standard tables; storage paid only for micro-partitions that diverge later.

**Cloneable:** databases, schemas, tables (permanent, transient; temp tables only to temp/transient), dynamic tables, event tables (to event tables), streams, tasks, stages (external named; internal named only with `INCLUDE INTERNAL STAGES`), file formats, sequences, pipes (external stage only), database roles (`CREATE DATABASE ROLE … CLONE`), alerts, UDFs/procedures with the container. **Not cloneable:** account-level objects (users, roles, warehouses, integrations…), **backup sets and backup policies**, catalog-linked databases, shared (imported) databases, hybrid tables at table level.

Privileges (CREATE … CLONE reference): **SELECT** on a source table; **OWNERSHIP** on a source pipe, stream, task; **USAGE** on other objects; plus CREATE privilege on the target container.

What happens to child objects:

| Object | Behavior in a clone |
|---|---|
| **Grants** | Child objects in a cloned DB/schema **keep their grants**; the **cloned container itself does not inherit** grants on the source container. Single tables/views: no grants unless **`COPY GRANTS`** (all except OWNERSHIP) |
| **Tasks** | **Suspended** by default → `ALTER TASK … RESUME` |
| **Alerts** | Suspended |
| **Pipes** | Pipes on **internal stages are not cloned**; external-stage pipes are cloned; `AUTO_INGEST = FALSE` → paused, `AUTO_INGEST = TRUE` → `STOPPED_CLONED`; cloning role becomes owner |
| **Streams** | Cloned, but **unconsumed records are inaccessible**; history starts at clone time |
| **Stages** | External named stages cloned (cloud storage untouched); **internal named stages only with `INCLUDE INTERNAL STAGES`**; table stages cloned **empty** |
| **Sequences** | If DB/schema cloned → table refers to cloned sequence; table cloned alone → still refers to source sequence |
| **Foreign keys** | Same container cloned → reference cloned PK table; different containers → still reference the source |
| **Clustering** | Key kept; **Automatic Clustering suspended** on the clone |
| **Masking / RAP / tags** | Clone stays attached to the same policies; tags kept; cloning a schema clones its policies |
| **Parameters** | Inherited from source (explicit) or defaults |
| **Hybrid tables** | **Database clone only**; schema clone fails unless `IGNORE HYBRID TABLES`; table clone not supported; it's a **size-of-data copy** (compute + time), not zero-copy; `STATEMENT` Time Travel not supported |
| **Iceberg (Snowflake-managed)** | Shares base location; clone DML writes new files; both transient or both permanent |

Time Travel cloning: fails if the source didn't exist at that point; fails if any child's retention is shorter unless `IGNORE TABLES WITH INSUFFICIENT DATA RETENTION`; clone gets current names/structure. Clone of a table with retention 0 during heavy DML can fail with "Data is not available" → set retention to 1 before cloning.

Clone vs backup vs replication: a clone lives in the same account and **can be dropped by anyone with privileges** — it is a restore tool, not a protected backup.

## 7.4 Native backup framework (Snowflake Backups, WORM)

GA: **WORM backups GA on 10 Dec 2025** (study-guide resource "Dec 10, 2025: General availability of WORM backups").

| Object | What it is |
|---|---|
| **Backup set** | Schema-level object holding point-in-time backups of **one table, schema or database** (an object can have multiple sets) |
| **Backup policy** | Schema-level object defining `SCHEDULE` (minutes or cron, **minimum 60 minutes**), `EXPIRE_AFTER_DAYS`, optional **`WITH RETENTION LOCK`**; one policy → many sets; needs at least schedule or expiration |
| **Retention lock (WORM)** | **No role, not even ACCOUNTADMIN or Snowflake Support, can delete** backups before expiry; expiry can be increased, not decreased; **applying a locked policy is irreversible**; the set/schema/database/account can't be dropped while unexpired backups exist |
| **Legal hold** | On an individual backup; prevents modification/deletion even after expiry; **removable** by a role with `APPLY LEGAL HOLD`; access audited |

Editions: backups on **all editions**; **retention lock and legal hold require Business Critical** or higher.

Privileges: `CREATE BACKUP POLICY`, `CREATE BACKUP SET` (+ USAGE) on the schema; SELECT (table) / USAGE (schema/db) on the target; `APPLY` on the backup policy; **`APPLY BACKUP RETENTION LOCK` on the account** for locked policies; **`APPLY LEGAL HOLD` on the account** (ACCOUNTADMIN by default). Scheduled operations run as the **backup set owner**; failures in `ACCOUNT_USAGE.BACKUP_OPERATION_HISTORY`.

```sql
CREATE BACKUP POLICY ops.dr.ledger_7y
  WITH RETENTION LOCK
  SCHEDULE = '1440 MINUTE'          -- daily (min 60 minutes; cron also allowed)
  EXPIRE_AFTER_DAYS = 2555;         -- ~7 years

CREATE BACKUP SET ops.dr.ledger_bs
  FOR DATABASE ledger
  WITH BACKUP POLICY ops.dr.ledger_7y;

ALTER BACKUP SET ops.dr.ledger_bs ADD BACKUP;                 -- manual backup now
SHOW BACKUPS IN BACKUP SET ops.dr.ledger_bs;                  -- get backup_id
CREATE DATABASE ledger_restored FROM BACKUP SET ops.dr.ledger_bs IDENTIFIER '<backup_id>';
ALTER BACKUP SET ops.dr.ledger_bs SUSPEND BACKUP POLICY;      -- or RESUME
```

Restore behavior: always to a **new name**; restored **tasks and dynamic tables start suspended**; references outside the backup scope still point to the original objects.

Limitations: **not supported/included** — transient tables (incl. transient dynamic), temporary, external, **hybrid** tables, streams, pipes, stages, materialized views and other types; Iceberg only Snowflake-managed on AWS; account-level objects (users, roles) not included; tables with aggregation/projection policies make backup creation fail; backup sets/policies can't be cloned; a set tied to a dropped object can't get new backups.

Cost: serverless compute for scheduled create/expire, warehouse for restore, storage for retained bytes (like clone retention: `RETAINED_FOR_CLONE_BYTES`, `BACKUP_STORAGE_USAGE`). Long locked retention = unavoidable storage cost.

Backups vs Time Travel: retention independent of Time Travel; a locked policy can't be shortened (Time Travel can be set to 0); Time Travel history is not stored in a backup; backups replicate with replication groups (refresh the secondary right after placing a legal hold).

---

# 8. 2.5 Fail-safe

- **7 days**, non-configurable, starts **when Time Travel ends**.
- **Permanent tables only** — transient and temporary tables have **no Fail-safe** (that's their point: lower storage cost).
- **Not user-accessible**: no SQL, no UNDROP. Recovery only by **Snowflake Support case**, **best effort**, hours to days, for extreme operational failures; recovery uses serverless compute (`FAILSAFE_RECOVERY` in METERING_HISTORY).
- Storage is billed (visible to ACCOUNTADMIN in cost management).
- Not supported for tables loaded with **Snowpipe Streaming classic** architecture.
- Snowflake recommends **Backups** for critical data instead of relying on Fail-safe.
- Fail-safe data is **not replicated**; each account has its own.

Total protection for a permanent table in Enterprise with 90-day retention: up to 90 + 7 = 97 days (only the first 90 self-service).

---

# 9. 2.5 Business continuity and disaster recovery

## 9.1 Replication groups vs failover groups

| | Database replication / **replication group** | **Failover group** |
|---|---|---|
| Purpose | Read-only copies (DR readiness, read scaling, data distribution across regions/clouds) | DR with **promotion** of the secondary to read-write primary |
| Edition | Databases and shares: **all editions**; other account objects: **Business Critical** | **Business Critical** (targets must also be BC+) |
| Secondary | Read-only | Read-only until `ALTER FAILOVER GROUP … PRIMARY` |
| Consistency | Point-in-time consistent across all objects in the group | Same |

Objects that can be in groups (`OBJECT_TYPES`): `DATABASES`, `SHARES` (outbound only), `USERS`, `ROLES` (with grants), `WAREHOUSES`, `RESOURCE MONITORS`, `INTEGRATIONS` (security, API, notification, storage, external access; via `ALLOWED_INTEGRATION_TYPES`), `NETWORK POLICIES`, `ACCOUNT PARAMETERS`, external volumes, listings, workspaces (via DB/users), PATs (with users). A database can belong to only one replication/failover group.

```sql
-- prerequisite: ORGADMIN enables replication for source and target accounts
SELECT SYSTEM$GLOBAL_ACCOUNT_SET_PARAMETER('myorg.prod_aws', 'ENABLE_ACCOUNT_DATABASE_REPLICATION', 'true');

-- primary account (Business Critical)
CREATE FAILOVER GROUP prod_fg
  OBJECT_TYPES = USERS, ROLES, WAREHOUSES, RESOURCE MONITORS, DATABASES,
                 INTEGRATIONS, NETWORK POLICIES, ACCOUNT PARAMETERS
  ALLOWED_DATABASES = sales, finance
  ALLOWED_INTEGRATION_TYPES = SECURITY INTEGRATIONS, API INTEGRATIONS, STORAGE INTEGRATIONS
  ALLOWED_ACCOUNTS = myorg.dr_azure
  REPLICATION_SCHEDULE = '10 MINUTE';          -- drives RPO

-- target account
CREATE FAILOVER GROUP prod_fg AS REPLICA OF myorg.prod_aws.prod_fg;
ALTER FAILOVER GROUP prod_fg REFRESH;          -- manual refresh

-- failover (run in target, role with FAILOVER privilege)
ALTER FAILOVER GROUP prod_fg SUSPEND;          -- planned failover: stop scheduled refresh first
ALTER FAILOVER GROUP prod_fg PRIMARY;
ALTER FAILOVER GROUP prod_fg RESUME;           -- in remaining secondaries
```

Refresh: initial refresh on creation; one refresh at a time; scheduled refresh runs as the group owner role. **Promotion is not possible while a refresh is running** → suspend before a graceful failover. Cost: data transfer (cross-region/cloud) + compute for refresh + storage in target.

## 9.2 What replicates and what doesn't

| Replicated / special behavior | Not replicated |
|---|---|
| Tables, views, procedures, UDFs, policies, tags, sequences | **Time Travel and Fail-safe history** (only latest version; secondary keeps its own) |
| **Tasks**: in groups replicated resumed only if resumed on primary and owner role exists on target; with plain DB replication always suspended; run only after promotion | **Files on external stages**, user stages and table stages |
| **Internal stage files** only if a directory table is enabled | **Event tables** |
| **Streams**: replicated; append-only streams on replicated sources not supported; new streams in a primary group not replicated | Inbound `TYPE = QUEUE` notification integrations |
| **Dynamic tables**: read-only, not refreshed on secondary; first refresh after failover may reinitialize | Iceberg tables with external catalog (only Snowflake-managed replicate) |
| Pipes: copy history only if pipe and table in same group; **Snowpipe with Kafka connector not supported** for failover; Snowpipe Streaming supported (offset gaps possible) | Query/login history (each account its own), SNOWFLAKE database |
| Users/roles: refresh can drop local objects without global identifier in target | Archived COOL/COLD storage tiers |
| Cortex Search services (Business Critical), backups/backup sets | Catalog-linked databases (replication not supported); inbound shares |

## 9.3 Client redirect (connection objects)

- **Business Critical+**. A **connection** object gives a stable URL `<org>-<connection_name>.snowflakecomputing.com` (PrivateLink: `…privatelink.snowflakecomputing.com` + DNS CNAMEs) that points to whichever account holds the **primary connection**.
- Primary and secondary connections must be in **different regions**.
- Clients need minimum versions (e.g. Snowflake CLI 3.0.0, JDBC 3.8.4, Python connector 1.8.3); Snowsight supported.
- OAuth sessions must re-authenticate after redirect **unless the OAuth security integration is replicated**.

```sql
-- source account
CREATE CONNECTION prod_conn;
ALTER CONNECTION prod_conn ENABLE FAILOVER TO ACCOUNTS myorg.dr_azure;
-- target account (same name)
CREATE CONNECTION prod_conn AS REPLICA OF myorg.prod_aws.prod_conn;
-- during outage, in target
ALTER CONNECTION prod_conn PRIMARY;
```

Privileges: ACCOUNTADMIN to create/alter connections; `FAILOVER` on the connection can be granted to another role.

**Full DR stack** = failover group (data + account objects, RPO by schedule) + connection (client redirect, RTO) + integrations/network policies replicated + runbook (suspend refresh, promote group, promote connection, resume tasks, check pipes/streams).

## 9.4 WORM backups in BC/DR

- Backups with **retention lock** = immutable recovery points against ransomware, insider deletion, regulatory retention (SEC 17a-4-style). **Business Critical** for retention lock/legal hold.
- Replication protects against **region/cloud outage**; backups protect against **logical corruption and malicious deletion** (corruption replicates; locked backups don't disappear). Use both.

---

# 10. Recovery decision table

| Scenario | First choice | Notes |
|---|---|---|
| Wrong UPDATE/DELETE 2 hours ago | Clone `BEFORE(STATEMENT => qid)` + SWAP | Or INSERT missing rows from `AT` query |
| Table dropped yesterday | `UNDROP TABLE` | Rename any new table with same name first |
| Transient table dropped 3 days ago | Reload from source | Transient: max 1 day TT, no Fail-safe, not in backups |
| Corruption discovered after Time Travel ended, no backups | Snowflake Support → **Fail-safe** (if within 7 days after TT) | Best effort, slow |
| Need restore points for 1 year independent of Time Travel | **Backup set + policy** | All editions |
| Regulator: undeletable for 7 years | Backup policy **WITH RETENTION LOCK** | Business Critical; irreversible |
| Litigation: keep one specific backup indefinitely, release later | **Legal hold** | `APPLY LEGAL HOLD` |
| Region outage, RPO ≤ 15 min, apps reconnect automatically | **Failover group** (`REPLICATION_SCHEDULE`) + **client redirect** | Business Critical |
| Read-only copy of data in another region for reporting | Database replication / replication group | All editions |
| Dev environment with prod data | Zero-copy clone | Grants on container not cloned |
| Risky release | Pre-release clone + SWAP rollback | |

---

# Checklist and common traps

1. **Replication is not a backup.** Logical corruption replicates on the next refresh; Time Travel history is not replicated. Answer with Time Travel/backups for corruption, failover groups for outages.
2. **Failover groups, client redirect, replication of users/roles/warehouses/integrations, retention lock, legal hold → Business Critical.** Database and share replication and basic backups → all editions.
3. **Time Travel limits:** Standard max 1 day; Enterprise permanent 0–90; transient/temporary max 1; **effective = MAX(object, MIN_DATA_RETENTION_TIME_IN_DAYS)**; MIN is account-level only.
4. **Dropped schema/database:** children use the **parent's** retention.
5. **UNDROP fails** if a same-named object exists → rename first.
6. **Fail-safe:** 7 days, permanent tables only, Support only, best effort — never "query Fail-safe with AT".
7. **Cloning:** tasks suspended; internal-stage pipes not cloned; unconsumed stream records inaccessible; container grants not inherited (child grants are); internal named stages only with `INCLUDE INTERNAL STAGES`; Automatic Clustering suspended on clone; hybrid tables only at database level and not zero-copy.
8. **Clone privileges:** SELECT on tables, OWNERSHIP on pipes/streams/tasks, USAGE on others.
9. **Backups:** retention lock irreversible (even Support can't remove it), expiry can only grow; legal hold removable; restore always to a new name; transient/hybrid/external tables and stages not supported; minimum schedule 60 minutes.
10. **Planned failover:** suspend the secondary's scheduled refresh before `ALTER FAILOVER GROUP … PRIMARY`.
11. **Client redirect:** connection URL `<org>-<connection>`; primary and secondary in **different regions**; replicate the OAuth integration to avoid re-auth.
12. **Separate accounts vs databases** for environments: compliance, different editions, separate admins/network policies → accounts.
13. **Workload isolation = separate warehouses**; concurrency = multi-cluster; long scans hurting small queries = QAS / separate warehouse; memory-heavy ML = Snowpark-optimized; containers/GPU = SPCS compute pool.
14. **Streamlit:** many viewers + PyPI + shared cache → container runtime; per-viewer row filtering → **restricted caller's rights (container runtime only)**; warehouse runtime = owner's rights only.
15. **SPCS:** public endpoint needs `BIND SERVICE ENDPOINT`; egress needs EAI (no wildcards); batch = `EXECUTE JOB SERVICE` (schedulable from a task); ACCOUNTADMIN cannot own services.
16. **Git repository object is read-only** — no push; fetch to see new commits; `EXECUTE IMMEDIATE FROM`.
17. **DCM Projects** = native declarative DEFINE + PLAN/DEPLOY + drift; Terraform = external state, account infra; dbt = transformations.
18. **Shared workspace access ≠ data access.** Private workspaces replicate with **users** (Business Critical); shared ones with their **database**; Git integration must be reconfigured after failover.
19. **Managed MCP server** = outside client → Snowflake; **MCP connectors** = Snowflake agent → Jira/Slack/Gmail. USAGE on the server doesn't grant the tools' underlying objects.
20. **Catalog-linked databases** can't be replicated or cloned — DR for them lives in the external catalog/storage.
21. **SNOWFLAKE database** — grant `IMPORTED PRIVILEGES` or SNOWFLAKE database roles; not cloneable/replicable.
22. **Roles and warehouses are account-level** → not part of database clones or database replication; use account object replication (Business Critical).

---

# Sources

- Workspaces replication — https://docs.snowflake.com/en/user-guide/ui-snowsight/workspaces-replication
- Shared workspaces — https://docs.snowflake.com/en/user-guide/ui-snowsight/workspaces-shared
- Snowflake CoCo overview — https://docs.snowflake.com/en/user-guide/cortex-code/cortex-code
- snow dbt commands — https://docs.snowflake.com/en/developer-guide/snowflake-cli/data-pipelines/dbt-projects
- Snowflake Postgres — https://docs.snowflake.com/en/user-guide/snowflake-postgres/about
- Git repositories in Snowflake — https://docs.snowflake.com/en/developer-guide/git/git-overview
- DCM Projects — https://docs.snowflake.com/en/user-guide/dcm-projects/dcm-projects-overview
- Streamlit runtime environments — https://docs.snowflake.com/en/developer-guide/streamlit/app-development/runtime-environments
- Restricted caller's rights in Streamlit — https://docs.snowflake.com/en/developer-guide/streamlit/features/restricted-callers-rights
- SPCS service networking — https://docs.snowflake.com/en/developer-guide/snowpark-container-services/service-network-communications
- Catalog-linked databases — https://docs.snowflake.com/en/user-guide/tables-iceberg-catalog-linked-database
- Time Travel — https://docs.snowflake.com/en/user-guide/data-time-travel
- Fail-safe — https://docs.snowflake.com/en/user-guide/data-failsafe
- Cloning considerations — https://docs.snowflake.com/en/user-guide/object-clone
- Clone databases with hybrid tables — https://docs.snowflake.com/en/user-guide/tables-hybrid-clone
- Backups (backup sets, policies, retention lock, legal hold) — https://docs.snowflake.com/en/user-guide/backups
- Introduction to replication and failover — https://docs.snowflake.com/en/user-guide/account-replication-intro
- Replication considerations — https://docs.snowflake.com/en/user-guide/account-replication-considerations
- Failover and failback — https://docs.snowflake.com/en/user-guide/account-replication-failover-failback
- Client redirect — https://docs.snowflake.com/en/user-guide/client-redirect
- Earlier GenAI pack (Cortex Agents/Analyst/Search/MCP details): `../snowflake-genai-specialty/01-overview.md`, `02b-apps-pipelines-models.md`

Not fetched in this session (from prior knowledge / GenAI pack, believed accurate): ML function syntax, Native App Framework, Terraform provider, Snowflake CLI non-dbt command names, CREATE … CLONE privilege list, SNOWFLAKE database roles. Marked **(unverified)** where specific: DCM CLI subcommands, CoCo credit-limit parameter names.
