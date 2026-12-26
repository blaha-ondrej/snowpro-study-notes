# 1.0 Accounts and Security (27 %)

> For SnowPro Advanced: Architect **ARA-C02** (available since 15 Dec 2026).
> Documentation state as of 22 Dec 2026, checked on docs.snowflake.com. Anything I could not confirm on a current docs page is marked *(unverified)*.
> Question style: long scenario, numbered requirements, "Which architecture…" or "Select TWO". Distractors are real Snowflake features used in the wrong place, at the wrong level, or in the wrong edition.

Contents
- [1.1 Environment: parameters, accounts, organizations](#11-design-the-snowflake-environment)
- [1.2 Security, privacy, compliance, governance](#12-design-an-architecture-that-meets-data-security-privacy-compliance-and-governance-requirements)
  - RBAC, UBAC, DAC, access methods, Streamlit and Workspace grants
  - Storage integrations, secure views, governance policies, classification, editions
  - Data quality (DMFs, profiling, anomaly detection)
- [1.3 Security principles](#13-outline-snowflake-security-principles)
  - Encryption and Tri-Secret Secure self-service
  - Network policies, network rules, external access, private connectivity
  - Data exfiltration
  - SCIM provisioning
  - Authentication: SAML/OIDC, MFA, key pair, WIF, PAT, authentication policies
- [Checklist and common traps](#checklist-and-common-traps)
- [Sources](#sources)

---

## 1.1 Design the Snowflake environment

### 1.1.1 Parameters and the parameter hierarchy

Three types of parameter:

| Type | Set with | Cascade | Example |
|---|---|---|---|
| **Account** | `ALTER ACCOUNT` only | none, account-wide | `PERIODIC_DATA_REKEYING`, `REQUIRE_STORAGE_INTEGRATION_FOR_STAGE_CREATION`, `ALLOW_CLIENT_MFA_CACHING`, `MIN_DATA_RETENTION_TIME_IN_DAYS` |
| **Session** | `ALTER ACCOUNT` → `ALTER USER` → `ALTER SESSION` | **account → user → session** | `TIMEZONE`, `QUERY_TAG`, `STATEMENT_TIMEOUT_IN_SECONDS` (also on warehouse) |
| **Object** | `ALTER ACCOUNT` → `CREATE/ALTER <object>` | **account → database → schema → table**, or account → warehouse, account → user | `DATA_RETENTION_TIME_IN_DAYS`, `MAX_CONCURRENCY_LEVEL`, `DATA_METRIC_SCHEDULE`, `NETWORK_POLICY` |

Precedence rule: **the most specific level wins.** A session value overrides the user value, which overrides the account value. A table value overrides schema, database and account.

Special cases:
- `NETWORK_POLICY` is the only parameter that ACCOUNTADMIN or SECURITYADMIN can set at both account and user level. The user-level policy overrides the account-level one.
- `PREVENT_UNLOAD_TO_INLINE_URL` and `PREVENT_UNLOAD_TO_INTERNAL_STAGES` are user-type parameters ("set for Account » User"). Since BCR 2025_01, `PREVENT_UNLOAD_TO_INLINE_URL` is user-level and only ACCOUNTADMIN can set it.
- `STATEMENT_TIMEOUT_IN_SECONDS` exists on both the warehouse (object) and the session. **The lower of the two applies** *(unverified on the current page, well-known behaviour)*.
- `MIN_DATA_RETENTION_TIME_IN_DAYS` (account) sets a floor: effective retention = MAX(DATA_RETENTION_TIME_IN_DAYS, MIN_DATA_RETENTION_TIME_IN_DAYS). Range 0–1 on Standard, 0–90 on Enterprise+.
- Some parameters can only be changed by specific roles. For example, `ENABLE_UNREDACTED_QUERY_SYNTAX_ERROR` needs the AUDIT privilege.

```sql
-- what is set and at what level (the "level" column shows ACCOUNT / USER / SESSION / DATABASE / '' = default)
SHOW PARAMETERS;                              -- session parameters for this session
SHOW PARAMETERS IN ACCOUNT;                   -- all parameters, account values
SHOW PARAMETERS LIKE 'DATA_RETENTION%' IN DATABASE sales;
SHOW PARAMETERS IN WAREHOUSE etl_wh;
SHOW PARAMETERS IN USER jsmith;

ALTER ACCOUNT SET TIMEZONE = 'Europe/Prague';            -- default for everyone
ALTER USER jsmith SET TIMEZONE = 'America/New_York';     -- overrides account for this user
ALTER SESSION SET TIMEZONE = 'UTC';                      -- overrides both, this session only
ALTER SCHEMA sales.raw SET DATA_RETENTION_TIME_IN_DAYS = 1;   -- overrides database/account for this schema
ALTER ACCOUNT UNSET TIMEZONE;                             -- back to Snowflake default
```

**Central account and additional accounts.** Parameters are per account. There is no org-wide parameter inheritance. In a multi-account design, standardise parameters with IaC (Terraform provider, Snowflake CLI, DCM projects) or replicate account objects (users, roles, network policies, parameters) with **replication groups / failover groups**. Account parameters are part of the `ACCOUNT PARAMETERS` object type in a replication group.

**Scenario:** *ETL jobs must time out after 1 h, analysts after 15 min, on the same warehouse.* → Set `STATEMENT_TIMEOUT_IN_SECONDS` at user level (or session) per service/human user. A warehouse-level value applies to everyone, so it is the wrong level.

### 1.1.2 Single account vs multiple accounts

| Factor | Single account | Multiple accounts (one org) |
|---|---|---|
| Isolation | logical only (DBs, roles, warehouses) | hard boundary: separate RBAC, network policy, parameters, auth |
| Region / cloud | one region | accounts in different regions/clouds (data residency, latency, DR) |
| Edition | one edition for all | mix: BC account for PHI/PCI, Enterprise for the rest (cost) |
| Cost attribution | tags, warehouses, budgets | natural per-account billing |
| Admin overhead | low | higher: users, roles, integrations per account (mitigate with SCIM, replication groups, org users) |
| Data movement | none | Secure Data Sharing (same region), replication / listings with Cross-Cloud Auto-Fulfillment (cross-region) |
| Blast radius | an ACCOUNTADMIN mistake affects everything | contained |

Typical patterns:
- **Environment isolation:** `ORG-DEV`, `ORG-TEST`, `ORG-PROD` accounts. PROD gets strict network/auth policies, DEV gets zero-copy data via sharing or replicated masked copies. A cheaper alternative is one account with `DEV_`, `PROD_` databases plus separate warehouses and roles (logical isolation). Choose separate accounts when regulation demands it, when you need different network/auth controls, or when admins must be separated.
- **Segmented accounts:** per business unit (data mesh domains), per subsidiary, per region (EU vs US residency), per regulated workload (BC edition only where PHI lives).
- **Hub-and-spoke / data mesh:** central governed "hub" account shares data products to domain accounts. Use listings and the internal marketplace.

Features that work **across accounts** in an organization:
- Secure Data Sharing (same region), listings + Cross-Cloud Auto-Fulfillment (other regions/clouds)
- Database, share and account-object replication (replication groups); failover groups, failover/failback and Client Redirect (**Business Critical+**)
- ORGANIZATION_USAGE views (cost, usage, login history across accounts); premium views in the organization account
- Organization users and user groups (organization account)
- Internal marketplace / organization listings
- Workspaces replication (multi-region DR of Workspaces, covered more in Domain 2) *(details unverified)*

Constraints when defining the account strategy:
- Account name is unique within the org. Preferred identifier is `orgname-accountname`. The legacy account locator cannot be changed.
- Secure Data Sharing directly only within the same region. Cross-region needs replication or auto-fulfillment, which costs storage plus transfer.
- Some objects do not replicate (for example, some integrations or external objects; check per object type).

### 1.1.3 Organizations and the organization account

- An **organization** groups all accounts of one customer. It is used for account lifecycle, billing, replication enablement and org-wide usage.
- The **organization account** is a special account for org-level administration. **Only one per organization. Requires Enterprise+.** Created with `CREATE ORGANIZATION ACCOUNT` (run as ORGADMIN from an ORGADMIN-enabled account). You can't convert an existing account into it.
- Role **GLOBALORGADMIN** exists only in the organization account. It does account lifecycle (create/drop accounts), enables replication, accepts Marketplace terms for the org, manages organization users/groups, and uses premium `ORGANIZATION_USAGE` views (for example `TAG_REFERENCES` across accounts, query history across accounts; these cost extra).
- **ORGADMIN** in a regular account is being phased out (at least three months' notice). New org-level features need the organization account.
- Moving the organization account to another region requires it to be Business Critical. For hybrid orgs (regulated + non-regulated), create it in the regulated region.

```sql
USE ROLE ORGADMIN;  -- in an ORGADMIN-enabled account
CREATE ORGANIZATION ACCOUNT myorg_admin
  ADMIN_NAME = admin
  ADMIN_PASSWORD = '...'
  EMAIL = 'admin@example.com'
  EDITION = ENTERPRISE;

-- later, in the organization account
USE ROLE GLOBALORGADMIN;
CREATE ACCOUNT prod_eu ADMIN_NAME = ... EDITION = BUSINESS_CRITICAL REGION = aws_eu_central_1;
SHOW ACCOUNTS;
```

Decision guide:

| Requirement | Pick |
|---|---|
| Separate PHI workloads with stricter controls, rest stays cheaper | Separate **BC** account for PHI, Enterprise for others |
| EU data must stay in EU, US in US | Accounts per region, share aggregates only |
| DR with automatic client reconnect | BC accounts in 2 regions + failover group + Client Redirect |
| Org-wide view of who has which tag/what costs | Organization account + premium ORGANIZATION_USAGE views |
| Small team, low ops budget, dev/prod separation | Single account, separate DBs/warehouses/roles, maybe database roles |

### 1.1.4 Access methods

- **SQL**: any client: Snowsight worksheets/Workspaces, SnowSQL, Snowflake CLI (`snow`), drivers (JDBC, ODBC, Python, Go, .NET, Node.js), SQL API (REST).
- **Snowsight UI**: web; respects the same RBAC. The UI may hide items the role can't see.
- **Snowflake clients**: connectors/drivers, Snowpark, Kafka/Spark connectors, Snowpipe Streaming SDK.
- Authentication policy `CLIENT_TYPES` can limit which clients a user can use (`SNOWFLAKE_UI`, `DRIVERS`, `SNOWFLAKE_CLI`, `SNOWSQL`). It is best-effort and **doesn't restrict the REST APIs**.

---

## 1.2 Design an architecture that meets data security, privacy, compliance, and governance requirements

### 1.2.1 RBAC: role hierarchy and inheritance

Access control frameworks Snowflake combines:
- **DAC**: every object has an owner (a role) that can grant access.
- **RBAC**: privileges → roles → users (the main model).
- **UBAC**: privileges granted **directly to users**. They are only considered **when secondary roles are ALL**.

System roles:

```
              ACCOUNTADMIN
              /          \
     SECURITYADMIN      SYSADMIN  ← custom roles should roll up here
          |                 |
      USERADMIN        (custom functional roles → access roles)
                 PUBLIC (granted to every user and role)
GLOBALORGADMIN (organization account only)   ORGADMIN (outside hierarchy, being phased out)
```

| Role | Holds | Use for |
|---|---|---|
| ACCOUNTADMIN | SYSADMIN + SECURITYADMIN | billing, account params, top-level only. ≥2 users, MFA, **not a default role**, don't create objects with it, don't use in scripts |
| SECURITYADMIN | `MANAGE GRANTS` + inherits USERADMIN | global grant management, network policies |
| USERADMIN | `CREATE USER`, `CREATE ROLE` | user/role lifecycle |
| SYSADMIN | `CREATE WAREHOUSE`, `CREATE DATABASE` | object ownership hierarchy |
| PUBLIC | auto-granted to everyone | only things truly everyone may use |

Inheritance: granting role A to role B → B gets all privileges of A (B is "above" A). Privileges flow **up**. A role granted to a user gives the user that role's privileges plus everything below it.

Important points:
- **No super-role**: ACCOUNTADMIN cannot modify/drop objects owned by a custom role unless that role is (directly or indirectly) granted to ACCOUNTADMIN, hence "roll custom roles up to SYSADMIN".
- The owner of an object is the **role**, not the user.

#### Functional vs access roles

"There is no technical difference" between them. It is a design pattern:
- **Access roles** hold object privileges (for example `SALES_DB_RO`, `SALES_DB_RW`). Best implemented as **database roles** so they live inside the database.
- **Functional roles** map to job functions (`ANALYST`, `DATA_ENGINEER`) and get access roles granted. Users get functional roles.
- Top functional roles are granted to SYSADMIN.

```sql
USE ROLE USERADMIN;
CREATE ROLE analyst;                     -- functional
GRANT ROLE analyst TO ROLE SYSADMIN;

USE ROLE SYSADMIN;
CREATE DATABASE ROLE sales.sales_ro;     -- access role inside the database
GRANT USAGE ON SCHEMA sales.mart TO DATABASE ROLE sales.sales_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA sales.mart TO DATABASE ROLE sales.sales_ro;
GRANT SELECT ON FUTURE TABLES IN SCHEMA sales.mart TO DATABASE ROLE sales.sales_ro;
GRANT DATABASE ROLE sales.sales_ro TO ROLE analyst;
GRANT ROLE analyst TO USER jsmith;
```

Future grants: schema-level future grants **take precedence** over database-level future grants for the same object type. When both exist, only the schema-level ones apply *(well-known rule; not restated on the best-practices page I checked)*.

#### Database roles

- Exist inside one database. The database owner manages them without account-level privileges (decentralised).
- **Cannot be activated in a session.** Grant them to account roles (or to other database roles in the same DB, or to a share).
- Ideal for **data sharing**: grant different database roles to a share, and the consumer maps them to their own account roles → different consumer groups see different subsets.
- Constraints: a database role granted to a share can't have other database roles granted to it. If a database role is granted to another database role, the grantee can't be granted to a share. Account roles **can't** be granted to database roles.
- Replicated/cloned with the database.
- `IS_DATABASE_ROLE_IN_SESSION()` exists for policies.

#### Secondary roles

- A session has **one primary role** plus any number of secondary roles: `USE SECONDARY ROLES { ALL | NONE | r1, r2 }`.
- `ALL` is re-evaluated each statement, so new grants take effect immediately.
- **CREATE privileges come only from the primary role**, and the new object is owned by the primary role. All other actions (SELECT, DML, DDL on owned objects) may be authorised by **any** active role.
- `DEFAULT_SECONDARY_ROLES` user property: new users get `('ALL')` by default since the 2024_08 bundle *(not on the USE SECONDARY ROLES page; unverified on a current page)*.
- Secondary roles let a user combine access across functional roles without building "union" roles.
- Policies should use `IS_ROLE_IN_SESSION('X')` (checks primary + secondary + inherited roles) rather than `CURRENT_ROLE() = 'X'` (primary only). `IS_ROLE_IN_SESSION` returns NULL in shared objects accessed from a consumer account.

#### PUBLIC vs secondary roles

- **PUBLIC** is a pseudo-role granted to every user and role. Anything granted to PUBLIC is available to everyone. Objects owned by PUBLIC are open to all. Use it only for truly global things.
- Secondary roles are a per-session choice of roles the user **already holds**. They don't widen access beyond the user's grants.
- Trap: to really remove a privilege from someone, check PUBLIC grants **and** secondary roles. Test with `USE SECONDARY ROLES NONE`.

### 1.2.2 UBAC (privileges granted directly to users)

```sql
GRANT USAGE ON STREAMLIT app_db.apps.sales_app TO USER joe;
GRANT SELECT ON TABLE app_db.sandbox.t1 TO USER joe;
GRANT DATABASE ROLE sales.sales_ro TO USER joe;   -- database role straight to a user (see GRANT DATABASE ROLE)
```

Rules:
- Effective **only when the user has all secondary roles enabled** (`USE SECONDARY ROLES ALL` / `DEFAULT_SECONDARY_ROLES = ('ALL')`).
- **CREATE and OWNERSHIP cannot be granted to users.** No future grants to users.
- Grantor needs MANAGE GRANTS, OWNERSHIP, or the privilege WITH GRANT OPTION. In a managed access schema, only the schema owner or MANAGE GRANTS.
- Docs say direct grants "may increase the proliferation of grants". Recommended **only for person-to-person sharing** (for example sharing a Streamlit app, a worksheet-like object, a single table to a colleague). Personal databases and Workspaces use this pattern.

Decision guide:

| Need | Use |
|---|---|
| Many users with the same job function | RBAC (functional + access roles) |
| One person shares an app/procedure with one colleague ad hoc | UBAC `GRANT … TO USER` |
| Auditable, reviewable, IdP-driven access | RBAC + SCIM-provisioned roles |
| Object creation rights | RBAC only (CREATE can't go to users) |

### 1.2.3 Grants for Streamlit apps and Workspace objects

**Streamlit in Snowflake**
- Create: `CREATE STREAMLIT` on schema + USAGE on DB and schema + USAGE on warehouse (+ READ on the source stage). Container runtime: + USAGE on the **compute pool**, + USAGE on external access integration for PyPI packages. Secrets only for warehouse runtime.
- View/use: USAGE on DB, schema **and the Streamlit object** (via role or directly to the user, then secondary roles ALL needed). Future grants: `GRANT USAGE ON FUTURE STREAMLITS IN SCHEMA …`.
- Apps run with **owner's rights**: the app queries with the owner role's privileges, not the viewer's. Container-runtime apps can be configured with **restricted caller's rights**.
- In a **managed access schema**, USAGE isn't auto-granted when the owner shares the app; the schema owner/MANAGE GRANTS must grant it.
- Embedding: needs the **EMBED** privilege on the app. OWNERSHIP does not imply EMBED.

```sql
GRANT USAGE ON DATABASE streamlit_db TO ROLE st_dev;
GRANT USAGE ON SCHEMA streamlit_db.apps TO ROLE st_dev;
GRANT CREATE STREAMLIT ON SCHEMA streamlit_db.apps TO ROLE st_dev;
GRANT USAGE ON WAREHOUSE streamlit_wh TO ROLE st_dev;
GRANT USAGE ON COMPUTE POOL streamlit_pool TO ROLE st_dev;     -- container runtime only
GRANT USAGE ON STREAMLIT streamlit_db.apps.sales_app TO ROLE sales_viewer;
```

**Workspaces**
- **Private workspaces** live in the user's **personal database**. Git-synced workspaces are private workspaces linked to a Git repo.
- **Shared workspaces** are **RBAC schema objects** in a database/schema with a draft-and-publish model.
  - Create: own the schema, or USAGE on DB + USAGE and `CREATE WORKSPACE` on the schema.
  - Privileges on the workspace: **READ** (view), **WRITE** (create/edit/delete files, includes READ), **OWNERSHIP** (one role).
  - Granting `CREATE WORKSPACE` onward needs schema ownership, MANAGE GRANTS, or WITH GRANT OPTION.
  - File access ≠ data access: "Users run queries with their own execution privileges."
  - A private workspace can't be converted; copy/move files into a shared one.

```sql
GRANT CREATE WORKSPACE ON SCHEMA dev.team_ws TO ROLE data_engineer;
GRANT READ  ON WORKSPACE dev.team_ws.pipelines TO ROLE analyst;
GRANT WRITE ON WORKSPACE dev.team_ws.pipelines TO ROLE data_engineer;
SHOW GRANTS ON WORKSPACE dev.team_ws.pipelines;
```

### 1.2.4 DAC: ownership and managed access schemas

- Every object has exactly one owner role. The owner has all privileges on it and can grant them (DAC).
- `GRANT OWNERSHIP ON … TO ROLE … { COPY | REVOKE } CURRENT GRANTS` transfers ownership. COPY keeps existing grants, REVOKE drops them.
- **Managed access schema** (`CREATE SCHEMA … WITH MANAGED ACCESS`): object owners **lose** the right to grant. Only the **schema owner** or a role with **MANAGE GRANTS** can grant privileges on objects in it. This centralises grant decisions while letting developers create objects.

```sql
CREATE SCHEMA finance.mart WITH MANAGED ACCESS;
ALTER SCHEMA finance.raw ENABLE MANAGED ACCESS;
```

| Need | Use |
|---|---|
| Developers create tables but must not share them freely | Managed access schema |
| Centralised security team decides all grants | Managed access + SECURITYADMIN (MANAGE GRANTS) |
| Owners manage their own sharing | Regular schema (DAC) |

Owner's rights vs caller's rights stored procedures:
- **Owner's rights** (default `EXECUTE AS OWNER`) run with the owner role's privileges. Caller can't see the code (unless granted) and can't change session state. Good for controlled privileged operations, such as letting a role truncate a table without granting it ownership.
- **Caller's rights** (`EXECUTE AS CALLER`) run with the caller's privileges and session context.
- **Restricted caller's rights** (`EXECUTE AS RESTRICTED CALLER`) use the caller's privileges, limited to what the owner explicitly allows with caller grants *(details unverified)*.

### 1.2.5 Data access: storage integrations

A **storage integration** is an account-level object that stores the cloud identity (AWS IAM role, Azure service principal/consent, GCS service account) Snowflake uses to reach external storage. **No credentials in stage definitions.**

```sql
USE ROLE ACCOUNTADMIN;     -- or a role with CREATE INTEGRATION
CREATE STORAGE INTEGRATION s3_int
  TYPE = EXTERNAL_STAGE
  STORAGE_PROVIDER = 'S3'
  ENABLED = TRUE
  STORAGE_AWS_ROLE_ARN = 'arn:aws:iam::123456789012:role/snowflake_access'
  STORAGE_ALLOWED_LOCATIONS = ('s3://corp-landing/sales/', 's3://corp-export/')
  STORAGE_BLOCKED_LOCATIONS = ('s3://corp-landing/sales/secret/');

DESC INTEGRATION s3_int;   -- STORAGE_AWS_IAM_USER_ARN + STORAGE_AWS_EXTERNAL_ID → put into IAM trust policy

GRANT USAGE ON INTEGRATION s3_int TO ROLE data_engineer;
CREATE STAGE raw.landing URL = 's3://corp-landing/sales/' STORAGE_INTEGRATION = s3_int;
```

- Creating it: ACCOUNTADMIN or `CREATE INTEGRATION`. Using it in a stage: USAGE on the integration.
- `STORAGE_ALLOWED_LOCATIONS` / `STORAGE_BLOCKED_LOCATIONS` limit which buckets/paths stages can point to. That is an exfiltration control.
- Combine with `REQUIRE_STORAGE_INTEGRATION_FOR_STAGE_CREATION` and `REQUIRE_STORAGE_INTEGRATION_FOR_STAGE_OPERATION` (account) so nobody can create/use stages with inline keys.
- Iceberg uses **external volumes** (separate object). Outbound HTTP uses **external access integrations**. Exam distractors mix these up.

### 1.2.6 Security protocols: secure views

- `CREATE SECURE VIEW` hides the definition from non-owners (SHOW VIEWS, GET_DDL, INFORMATION_SCHEMA.VIEWS) and **disables optimizations that could leak hidden rows** (for example, pushing user UDFs below filters).
- Trade-off: **can be slower**. Don't use them for "convenience" views.
- Required to share views via Secure Data Sharing: only secure views, secure MVs and secure UDFs can be shared.
- In shared secure views, `CURRENT_ROLE()`/`CURRENT_USER()` return NULL. Use `CURRENT_ACCOUNT()` (or database roles in the share) to filter per consumer.
- Avoid exposing sequence IDs (they reveal row counts). Use UUIDs.
- Least-privileged way to read all view definitions: `SNOWFLAKE.OBJECT_VIEWER` database role (ACCOUNT_USAGE.VIEWS).

### 1.2.7 Data governance: tags, policies, classification

#### Object tags

- Schema-level object. A tag is a key; the value is a string. It can be set on account, warehouse, database, schema, table, column, user, role, etc. **Tag lineage/inheritance**: a tag on a schema applies to tables and columns below it.
- Max 50 tags per object *(well-known limit, unverified on current page)*. Optional `ALLOWED_VALUES`.
- Privileges: `CREATE TAG` on schema; `APPLY TAG` (global) or `APPLY` on a specific tag plus ownership of the target.
- Lookups: `SYSTEM$GET_TAG`, `TAG_REFERENCES` (Information Schema function / ACCOUNT_USAGE view), `SYSTEM$GET_TAG_ON_CURRENT_COLUMN` / `SYSTEM$GET_TAG_ON_CURRENT_TABLE` inside policies.
- Some tagging features need Enterprise+ (tag-based masking, classification). Basic tagging works on Standard.

#### Masking policies (Dynamic Data Masking) — Enterprise+

```sql
CREATE MASKING POLICY gov.policies.email_mask AS (val STRING) RETURNS STRING ->
  CASE WHEN IS_ROLE_IN_SESSION('PII_READER') THEN val
       ELSE REGEXP_REPLACE(val, '.+@', '*****@') END;

ALTER TABLE crm.customers MODIFY COLUMN email SET MASKING POLICY gov.policies.email_mask;
```

- Column-level, evaluated at query time. The input type must equal the return type.
- **Conditional masking**: extra arguments = other columns (`AS (val STRING, consent BOOLEAN)` + `USING (email, consent)`).
- Can't drop a policy while it is assigned.
- Centralised model: a governance role with `CREATE MASKING POLICY` + `APPLY MASKING POLICY` (global) owns policies. Owners of tables don't need to know policy logic.
- External Tokenization = masking policy calling an external function (detokenise for authorised roles).

#### Tag-based masking — Enterprise+

```sql
CREATE TAG gov.tags.pii ALLOWED_VALUES 'email','phone','name';
ALTER TAG gov.tags.pii SET MASKING POLICY gov.policies.string_mask,
                           MASKING POLICY gov.policies.number_mask;   -- one per data type
ALTER SCHEMA crm.mart SET TAG gov.tags.pii = 'email';                  -- protects all matching-type columns below
```

- "A tag can have only **one masking policy per data type**."
- **Direct column masking policy takes precedence** over tag-based masking.
- **"A masking policy cannot be assigned to a system tag."** (So you can't attach masking to `SNOWFLAKE.CORE.SEMANTIC_CATEGORY` / `PRIVACY_CATEGORY`. Map classification results to **your own tags** with `column_tag_map` and put the masking policy on that tag.)
- Neither the tag nor the policy can be dropped while assigned to each other.
- A materialized view can't be created on a table protected by tag-based masking. A column can't be in both a masking policy signature and a row access policy signature.
- Required: global **APPLY MASKING POLICY** + global **APPLY TAG** for DB/schema-level tagging.
- Policy body can read tag values: `SYSTEM$GET_TAG_ON_CURRENT_COLUMN('gov.tags.pii') = 'email'`.

#### Row access policies — Enterprise+

```sql
CREATE ROW ACCESS POLICY gov.policies.region_rap AS (region STRING) RETURNS BOOLEAN ->
  IS_ROLE_IN_SESSION('GLOBAL_SALES')
  OR EXISTS (SELECT 1 FROM gov.mapping.role_region m
             WHERE m.region = region AND IS_ROLE_IN_SESSION(m.role_name));

ALTER TABLE sales.orders ADD ROW ACCESS POLICY gov.policies.region_rap ON (region);
```

- One row access policy per table/view. Evaluated **before** masking. Mapping-table lookups are the standard pattern.
- Can't be applied to tags *(well-known; unverified on a current page)*.

#### Aggregation, projection and join policies (privacy policies, Enterprise+, typical in sharing/clean rooms)

| Policy | What it enforces | Key syntax | Notes |
|---|---|---|---|
| **Aggregation** | Queries must aggregate into groups ≥ MIN_GROUP_SIZE | `AS () RETURNS AGGREGATION_CONSTRAINT -> AGGREGATION_CONSTRAINT(MIN_GROUP_SIZE => 5)` / `NO_AGGREGATION_CONSTRAINT()` | allowed aggregates: AVG, COUNT [DISTINCT], HLL, SUM; small groups go to a **remainder group** with NULL key; entity-level privacy via entity key; no ROLLUP/CUBE/window functions; no MVs |
| **Projection** | Column can't appear in final output | `AS () RETURNS PROJECTION_CONSTRAINT -> PROJECTION_CONSTRAINT(ALLOW => false)` | still usable in WHERE, JOIN, GROUP BY; can't be on a tag; one per column |
| **Join** | Table can only be queried **joined** with another table, optionally only on allowed keys | `AS () RETURNS JOIN_CONSTRAINT -> JOIN_CONSTRAINT(JOIN_REQUIRED => TRUE)` + `JOIN POLICY jp ALLOWED JOIN KEYS (col)` | inner/natural/left/right OK; FULL OUTER, cross, ASOF, LATERAL, UNION not; one per table; "do not guarantee" protection, for semi-trusted partners |

Evaluation order: row access → projection check → masking.

```sql
CREATE AGGREGATION POLICY gov.policies.min5 AS () RETURNS AGGREGATION_CONSTRAINT ->
  CASE WHEN IS_ROLE_IN_SESSION('ADMIN') THEN NO_AGGREGATION_CONSTRAINT()
       ELSE AGGREGATION_CONSTRAINT(MIN_GROUP_SIZE => 5) END;
ALTER TABLE share_db.s.patients SET AGGREGATION POLICY gov.policies.min5;

CREATE PROJECTION POLICY gov.policies.no_proj AS () RETURNS PROJECTION_CONSTRAINT ->
  PROJECTION_CONSTRAINT(ALLOW => false);
ALTER TABLE share_db.s.customers MODIFY COLUMN email SET PROJECTION POLICY gov.policies.no_proj;

CREATE JOIN POLICY gov.policies.jp AS () RETURNS JOIN_CONSTRAINT ->
  JOIN_CONSTRAINT(JOIN_REQUIRED => TRUE);
ALTER TABLE share_db.s.customers SET JOIN POLICY gov.policies.jp ALLOWED JOIN KEYS (hashed_email);
```

Decision guide (which control?):

| Requirement | Control |
|---|---|
| Hide/obfuscate values of a column per role | Masking policy |
| Same masking across hundreds of columns, new columns protected automatically | Tag-based masking (+ tag inheritance / auto classification) |
| User sees only rows of their region | Row access policy (+ mapping table) |
| Partner may only see aggregates of ≥ N records | Aggregation policy |
| Partner may filter/join on email but never output it | Projection policy |
| Partner may only use the table to overlap/join with their own data on a specific key | Join policy with ALLOWED JOIN KEYS |
| Hide view logic and avoid optimizer leaks | Secure view |
| Partner must not see raw data at all, only approved templated queries | Data Clean Room |

#### Sensitive data classification — Enterprise+

Two ways:

1. **Manual / on demand**: `SYSTEM$CLASSIFY` stored procedure.
```sql
CALL SYSTEM$CLASSIFY('hr.tables.empl_info', null);                                  -- recommend only
CALL SYSTEM$CLASSIFY('hr.tables.empl_info', {'sample_count': 1000, 'auto_tag': true}); -- set system tags
CALL SYSTEM$CLASSIFY('hr.tables.empl_info', 'gov.cls.my_profile');                   -- use a profile
```
  - Options: `sample_count` (1–10000), `auto_tag`, `ai_mode` (preview), `use_all_custom_classifiers`, `custom_classifiers`.
  - Output JSON per column: `semantic_category`, `privacy_category`, `confidence` (HIGH/MEDIUM/LOW), `alternates`…
  - Caller's rights. `auto_tag` requires the calling role to have OWNERSHIP on the schema (per docs).

2. **Automatic** with a **classification profile** assigned to a database or schema (the recommended "new tables are discovered automatically" design):
```sql
CREATE OR REPLACE SNOWFLAKE.DATA_PRIVACY.CLASSIFICATION_PROFILE gov.cls.pii_profile({
  'minimum_object_age_for_classification_days': 0,
  'maximum_classification_validity_days': 30,
  'auto_tag': true,
  'tag_map': {
    'column_tag_map': [
      {'tag_name': 'gov.tags.pii', 'tag_value': 'Highly Confidential',
       'semantic_categories': ['NAME', 'NATIONAL_IDENTIFIER']}
    ]
  }
});
CALL gov.cls.pii_profile!SET_CUSTOM_CLASSIFIERS({'medical_codes': gov.cls.medical_codes!list()});

ALTER DATABASE clinic SET CLASSIFICATION_PROFILE = 'gov.cls.pii_profile';   -- schema-level overrides DB-level
ALTER TAG gov.tags.pii SET MASKING POLICY gov.policies.string_mask;          -- masking on the USER tag
```
  - Keys: `auto_tag`, `minimum_object_age_for_classification_days`, `maximum_classification_validity_days`, `scheduling_mode` (`AUTO` default; setting day keys → `CUSTOM`), `classify_views`, `ai_mode`, `tag_map` → `column_tag_map` (array of `tag_name`, `tag_value`, `semantic_categories`; order resolves conflicts), `snowflake_semantic_categories`, `custom_classifiers`.
  - Classification starts about 1 hour after assigning the profile.
  - Privileges: create profile → `SNOWFLAKE.CLASSIFICATION_ADMIN` database role + `CREATE SNOWFLAKE.DATA_PRIVACY.CLASSIFICATION_PROFILE` on schema. Assign → `EXECUTE AUTO CLASSIFICATION` (account or DB/schema; owner has it). Tagging → `APPLY TAG` on account. Use profile → `<profile>!PRIVACY_USER` instance role.
- **System tags** set by classification: `SNOWFLAKE.CORE.SEMANTIC_CATEGORY` (for example EMAIL, NAME, NATIONAL_IDENTIFIER) and `SNOWFLAKE.CORE.PRIVACY_CATEGORY` (IDENTIFIER, QUASI_IDENTIFIER, SENSITIVE, INSENSITIVE).
- **Custom classifiers** (`SNOWFLAKE.DATA_PRIVACY.CUSTOM_CLASSIFIER`) add regex-based categories, such as internal codes.

Common pattern: *auto discovery of new tables + masking by role without per-column assignment* → **classification profile with auto_tag + column_tag_map → user-defined tags → tag-based masking**. Not: masking on system tags (not allowed). Not: per-table SYSTEM$CLASSIFY (not automatic for new tables). Not: row access policy (rows, not columns).

#### Horizon Catalog, access history, lineage

- **Snowflake Horizon Catalog** is the umbrella for governance: classification, tags, policies, access history, lineage, data quality, trust center, discovery.
- `ACCOUNT_USAGE.ACCESS_HISTORY` (Enterprise+) shows which columns each query read/wrote, plus policies applied. Used for audit and to prove compliance.
- **Trust Center** scans the account against CIS benchmarks *(not in guide bullets; context only)*.

### 1.2.8 Compliance and edition features

| Feature | Standard | Enterprise | Business Critical | VPS |
|---|:-:|:-:|:-:|:-:|
| Basic object tags, RBAC, network policies, MFA, SSO, encryption at rest/in transit | ✔ | ✔ | ✔ | ✔ |
| Time Travel up to 90 days, `MIN_DATA_RETENTION_TIME_IN_DAYS` > 1 | – | ✔ | ✔ | ✔ |
| Periodic rekeying | – | ✔ | ✔ | ✔ |
| Masking (column-level security), row access policies, tag-based masking | – | ✔ | ✔ | ✔ |
| Classification, aggregation/projection/join policies | – | ✔ | ✔ | ✔ |
| Data quality (DMFs) | – | ✔ | ✔ | ✔ |
| ACCESS_HISTORY | – | ✔ | ✔ | ✔ |
| Multi-cluster warehouses, MVs, search optimization, QAS | – | ✔ | ✔ | ✔ |
| Organization account | – | ✔ | ✔ | ✔ |
| **Tri-Secret Secure** (CMK) | – | – | ✔ | ✔ |
| **Private connectivity** (PrivateLink / Private Link / PSC), privatelink-only enforcement, private egress (`PRIVATE_HOST_PORT`) | – | – | ✔ | ✔ |
| **HIPAA/HITRUST (PHI), PCI DSS** and other regulated data support | – | – | ✔ | ✔ |
| **Failover/failback, Client Redirect** | – | – | ✔ | ✔ |
| Database/share/account replication (replication groups) | ✔ | ✔ | ✔ | ✔ |
| Dedicated metadata store / isolated environment | – | – | – | ✔ |

Join policies: Enterprise+ per the join-policy page (not listed on the editions page).

Exam pattern: *"Company must store PHI and sign a BAA"* → **Business Critical**. *"Customer must be able to revoke Snowflake's access to its data"* → **Tri-Secret Secure (BC)**. *"No traffic over public internet"* → **PrivateLink (BC)**. *"Column masking"* → Enterprise is enough.

### 1.2.9 Data quality monitoring

#### Data metric functions (DMFs) — Enterprise+

- **System DMFs** in `SNOWFLAKE.CORE`: `NULL_COUNT`, `NULL_PERCENT`, `BLANK_COUNT`, `BLANK_PERCENT`, `DUPLICATE_COUNT`, `UNIQUE_COUNT`, `ROW_COUNT`, `FRESHNESS`, `DATA_METRIC_SCHEDULED_TIME`, `ACCEPTED_VALUES`, `AVG`, `MIN`, `MAX`, `STDDEV` *(the full list is on the System DMFs page; the names I confirmed directly: NULL_COUNT, ROW_COUNT, ACCEPTED_VALUES, DUPLICATE_COUNT, BLANK_COUNT, DATA_METRIC_SCHEDULED_TIME)*.
- **Custom DMFs**: `CREATE DATA METRIC FUNCTION … (arg_t TABLE(col type)) RETURNS NUMBER AS 'SELECT …'`.
- **Expectations** turn a DMF value into a pass/fail check.
- **Schedule** is set **per table/view** (one schedule for all DMFs on that object), default 1 hour.
- Serverless compute billed as "Data Quality Monitoring". **Only scheduled runs are billed**. Creating DMFs and manual calls are not.
- Supported: standard, dynamic, event, external, Iceberg, materialized, temporary/transient tables, views. **Not** hybrid tables or streams. Not on shared objects, not in reader accounts. Max **50,000 DMF associations per account**.
- Results: `SNOWFLAKE.LOCAL.DATA_QUALITY_MONITORING_RESULTS` (view), raw event table `…_RESULTS_RAW`.

```sql
ALTER TABLE sales.orders SET DATA_METRIC_SCHEDULE = '60 MINUTE';
-- or 'USING CRON 0 6 * * * UTC'   or 'TRIGGER_ON_CHANGES' (runs when DML changes the table)
ALTER TABLE sales.orders ADD DATA METRIC FUNCTION SNOWFLAKE.CORE.NULL_COUNT ON (customer_id)
  EXPECTATION no_null_customer (VALUE = 0);
ALTER TABLE sales.orders ADD DATA METRIC FUNCTION SNOWFLAKE.CORE.ACCEPTED_VALUES
  ON (status, status -> status IN ('OPEN','SHIPPED','CLOSED'));
ALTER TABLE sales.orders ADD DATA METRIC FUNCTION SNOWFLAKE.CORE.ROW_COUNT ON ()
  ANOMALY_DETECTION = TRUE;                        -- volume anomaly detection
ALTER TABLE sales.orders SET DATA_METRIC_SCHEDULE = '';   -- suspend all DMFs on the table
```

Privileges:
- `EXECUTE DATA METRIC FUNCTION` (account) to associate a DMF. It is granted to the `SNOWFLAKE.PUBLIC` application role, so account roles inherit it by default.
- USAGE on the DMF (system DMFs: PUBLIC already has it through `SNOWFLAKE.DATA_METRIC_USER`). For custom DMFs, grant it explicitly.
- OWNERSHIP of the table (or SELECT + `EXECUTE AS ROLE`).
- View results: application roles `SNOWFLAKE.DATA_QUALITY_MONITORING_ADMIN` (everything, including RAW), `…_VIEWER` (filtered by your privileges), `…_LOOKUP` (function only, granted to PUBLIC).

#### Anomaly detection

- Built on DMFs. Learns from history and flags values outside a predicted range. Today for **volume (ROW_COUNT)** and **freshness**.
- `ANOMALY_DETECTION = TRUE` on the association (or at schema level, overridable per object). `SENSITIVITY` adjustable. Training status `TRAINING_IN_PROGRESS`.
- Results in `SNOWFLAKE.LOCAL.DATA_QUALITY_MONITORING_RESULTS_RAW` and the view `SNOWFLAKE.LOCAL.DATA_QUALITY_MONITORING_ANOMALY_DETECTION_STATUS`.
- Schema-level monitoring from the Snowsight data quality dashboard (freshness + volume checks on all tables of a schema). Requires privileges such as MANAGE DATA QUALITY *(name seen in search results, not on the access-control page)*.

#### Snowsight data profiling and monitoring UI

- Catalog → Database Explorer → table → **Data Quality** tab → **Data Profile**: row count, last updated, nulls per column, min/max, most common values. **No setup**. It runs background queries on a warehouse (warehouse credits).
- The Data Quality tab and the data quality dashboard also let you add DMFs/expectations and see violations without SQL.
- Alerting: use **alerts** on the results view + **notification integrations** (email/webhook/queue).

Decision guide:

| Need | Use |
|---|---|
| Quick one-off look at distributions of a new table | Snowsight Data Profile |
| Continuous rule "no NULL customer_id" with alerting | DMF + expectation + schedule + alert |
| Detect "today's load is unusually small" without hand-tuned thresholds | ROW_COUNT DMF with ANOMALY_DETECTION |
| Check only when data changes, minimise cost | `DATA_METRIC_SCHEDULE = 'TRIGGER_ON_CHANGES'` |
| Business-specific rule (e.g. order total = sum of lines) | Custom DMF |

---

## 1.3 Outline Snowflake security principles

### 1.3.1 Encryption

- All data encrypted at rest (AES-256) and in transit (TLS 1.2+). This is end-to-end encryption, in all editions.
- **Hierarchical key model**: root key (HSM) → account master keys → table master keys → file keys.
- **Key rotation**: Snowflake-managed keys are rotated automatically (every 30 days a new key encrypts new data; old keys only decrypt) *(30-day figure well-known, unverified this session)*.
- **Periodic rekeying** (`ALTER ACCOUNT SET PERIODIC_DATA_REKEYING = TRUE`, **Enterprise+**): data encrypted with a key older than 1 year is re-encrypted with a new key, transparently, without downtime. Used for compliance requiring key retirement.
- Client-side encryption for external stages (`ENCRYPTION = (MASTER_KEY = …)`). Internal stage key size `CLIENT_ENCRYPTION_KEY_SIZE` = 128 (default) or 256.

#### Tri-Secret Secure (TSS) — Business Critical+

- Composite master key = Snowflake-managed key + **customer-managed key (CMK)** in the customer's cloud KMS (AWS KMS, Azure Key Vault, Google Cloud KMS).
- **If the customer revokes the CMK, Snowflake can no longer decrypt the data.** This is the "kill switch" requirement.
- **Self-service** flow (no support ticket for activation now):

```sql
-- 1. create CMK in your KMS (same cloud)
SELECT SYSTEM$REGISTER_CMK_INFO( ... );   -- register; emails admins when activation is allowed
-- wait 72 hours
SELECT SYSTEM$GET_CMK_INFO();             -- status
SELECT SYSTEM$GET_CMK_CONFIG( ... );      -- policy JSON to grant Snowflake access in KMS (Azure: tenant_id)
-- 2. authorise Snowflake in the KMS key policy
SELECT SYSTEM$VERIFY_CMK_INFO();          -- connectivity test
SELECT SYSTEM$ACTIVATE_CMK_INFO();        -- activates TSS, starts rekeying (< 1 h, up to 24 h)
SELECT SYSTEM$ACTIVATE_CMK_INFO('REKEY_SAME_CMK');     -- after automatic rotation of the CMK in KMS
SELECT SYSTEM$ACTIVATE_CMK_INFO('UPDATE_PRIVATELINK'); -- change private connectivity to KMS, no rekey
SELECT SYSTEM$DEACTIVATE_CMK_INFO();
SELECT SYSTEM$DEREGISTER_CMK_INFO();
```

- Limits: **one CMK registered at a time**. Changing CMK = register a new one → rekeying. Don't remove access to the old CMK before the "rekeying completed" email. Hybrid tables need Dedicated Storage Mode when TSS is on. A private-connectivity variant of the flow exists for reaching the KMS privately. There's a separate `SYSTEM$ACTIVATE_CMK_INFO_SNOWFLAKE_MANAGED_VOLUME()` for Snowflake-managed Iceberg storage.
- Required roles aren't spelled out on the page. Account administrators get the emails *(assume ACCOUNTADMIN; unverified)*.

Decision guide:

| Requirement | Pick |
|---|---|
| Data encrypted, no key management by us | Default encryption (all editions) |
| Annual re-encryption of old data for compliance | Periodic rekeying (Enterprise+) |
| We must be able to cut off Snowflake's access to our data | Tri-Secret Secure (BC+) |
| CMK auto-rotates in KMS yearly | `SYSTEM$ACTIVATE_CMK_INFO('REKEY_SAME_CMK')` |

### 1.3.2 Network security

#### Network rules vs network policies

- **Network rule** = schema-level object that **groups identifiers** (no allow/deny meaning on its own).
  - `TYPE`: `IPV4`, `IPV6` (AWS only), `AWSVPCEID`, `AZURELINKID`, `GCPPSCID`, `COMPUTE_POOL` (ingress); `HOST_PORT`, `PRIVATE_HOST_PORT` (egress).
  - `MODE`: `INGRESS` (Snowflake service; IPv4 can cover AWS internal stage when enabled), `INTERNAL_STAGE` (AWS, AWSVPCEID only, needs `ENFORCE_NETWORK_RULES_FOR_INTERNAL_STAGES`), `SNOWFLAKE_MANAGED_STORAGE_VOLUME`, `EGRESS` (external network access).
  - Type, mode, name and schema can't be altered, only the value list. Rules replicate with their database.
  - Privilege: `CREATE NETWORK RULE` on schema (ACCOUNTADMIN, SECURITYADMIN and schema owner by default).
  - Snowflake-managed rules in `SNOWFLAKE.NETWORK_SECURITY` (dbt, Power BI, Okta…), kept up to date by Snowflake. Need the `SNOWFLAKE.NETWORK_SECURITY_ADMIN` application role.
- **Network policy** = account-level object that **activates** rules for inbound traffic: `ALLOWED_NETWORK_RULE_LIST`, `BLOCKED_NETWORK_RULE_LIST` (legacy `ALLOWED_IP_LIST`/`BLOCKED_IP_LIST`; don't mix both styles).

```sql
CREATE NETWORK RULE sec.net.corp_vpn  MODE = INGRESS TYPE = IPV4 VALUE_LIST = ('203.0.113.0/24');
CREATE NETWORK RULE sec.net.corp_vpce MODE = INGRESS TYPE = AWSVPCEID VALUE_LIST = ('vpce-0fa383eb170331202');
CREATE NETWORK RULE sec.net.block_all MODE = INGRESS TYPE = IPV4 VALUE_LIST = ('0.0.0.0/0');

-- humans from the VPN range (public IPv4) or via the corporate VPC endpoint
CREATE NETWORK POLICY corp_only
  ALLOWED_NETWORK_RULE_LIST = ('sec.net.corp_vpn', 'sec.net.corp_vpce');

-- private-only: VPCE allowed, all public IPv4 blocked (VPCE rules take precedence over IP rules for private traffic)
CREATE NETWORK POLICY private_only
  ALLOWED_NETWORK_RULE_LIST = ('sec.net.corp_vpce')
  BLOCKED_NETWORK_RULE_LIST = ('sec.net.block_all');

ALTER ACCOUNT SET NETWORK_POLICY = corp_only;                 -- account level
ALTER USER etl_svc SET NETWORK_POLICY = etl_only;             -- user level overrides account
ALTER SECURITY INTEGRATION okta_provisioning SET NETWORK_POLICY = okta_scim_only;  -- integration level overrides both
```

Evaluation rules:
- Precedence of **activation levels**: **security integration > user > account**. Only one policy is active per level.
- Within a policy: if a value is in both allowed and blocked lists, **blocked wins**. Adding any rule of a type to the allowed list implicitly blocks other identifiers of that type.
- **Private endpoint rules (AWSVPCEID/AZURELINKID) take precedence over IPv4/IPv6**: if allowed and the request comes over private connectivity, IP rules are ignored. Private endpoint rules don't affect public traffic, so to block public traffic and allow a VPCE, use two rules.
- Lockout protection: your current IP/endpoint must be allowed and not blocked when you activate the policy.
- Internal stages are protected only with `ENFORCE_NETWORK_RULES_FOR_INTERNAL_STAGES = TRUE` (AWS), and then IP lists are ignored for stages, so recreate them as IPv4 rules. Integration-level policies don't restrict internal stage access.
- Privileges: create policy → SECURITYADMIN+ or global `CREATE NETWORK POLICY`. Activate on account → global `ATTACH POLICY`. User level → OWNERSHIP on user + USAGE on policy.
- `MINS_TO_BYPASS_NETWORK_POLICY` user property: **only Snowflake Support can set it**.
- PATs require a network policy for service users (see 1.3.6).

Note: you don't need `0.0.0.0/0` in the blocked list to restrict IPv4. **An allowed IPv4 rule alone already denies every other IPv4 address.** The docs warn that `0.0.0.0/0` also covers private IPv4 ranges. Use it in the blocked list mainly to shut public access while a private-endpoint rule carries the allowed traffic.

#### External network access (egress)

```sql
CREATE NETWORK RULE sec.net.api_egress MODE = EGRESS TYPE = HOST_PORT VALUE_LIST = ('api.vendor.com:443');
CREATE SECRET sec.secrets.vendor_key TYPE = GENERIC_STRING SECRET_STRING = '...';
CREATE EXTERNAL ACCESS INTEGRATION vendor_eai
  ALLOWED_NETWORK_RULES = (sec.net.api_egress)
  ALLOWED_AUTHENTICATION_SECRETS = (sec.secrets.vendor_key)
  ENABLED = TRUE;

CREATE FUNCTION enrich(x STRING) RETURNS STRING LANGUAGE PYTHON RUNTIME_VERSION = '3.11'
  HANDLER = 'h' EXTERNAL_ACCESS_INTEGRATIONS = (vendor_eai)
  SECRETS = ('key' = sec.secrets.vendor_key) AS $$ ... $$;
```

- Integration: `CREATE INTEGRATION` (account) + USAGE on secrets; creator should own the network rules.
- Function/procedure author: USAGE on the integration, READ on each secret.
- Used by UDFs/procedures, Streamlit (container runtime PyPI), notebooks, SPCS.
- **Private egress** (`TYPE = PRIVATE_HOST_PORT`): BC+, configured by ACCOUNTADMIN, extra charges.
- Egress = external access integration. Ingress = network policy. Don't swap them.

#### Private connectivity (inbound)

- AWS PrivateLink, Azure Private Link, Google Cloud Private Service Connect. **Business Critical+**.
- Covers the Snowflake service, Snowsight, Streamlit, internal stages, Snowflake-managed storage volumes, SPCS, Native Apps, CoWork.
- `SYSTEM$GET_PRIVATELINK_CONFIG()` returns the private URLs. AWS: `SYSTEM$AUTHORIZE_PRIVATELINK` authorises your AWS account *(function name well-known, not re-read this session)*.
- **`SYSTEM$ENFORCE_PRIVATELINK_ACCESS_ONLY()`** (GA Feb 2026): ACCOUNTADMIN only, BC+. Blocks all inbound traffic over the public internet to **Snowflake service endpoints**. Public URL → HTTP 404 "account not found". **Does not** affect public access to internal stage buckets. Revert with `SYSTEM$DISABLE_PRIVATELINK_ACCESS_ONLY()`. Support can lock the revert function.
  - Before enabling: make sure the IdP can reach the **SCIM** endpoint privately and that SaaS tools (BI, ETL) can connect privately. Otherwise they break.
- Granular control (which VPC endpoint IDs) = network rules of type AWSVPCEID/AZURELINKID in a network policy. Blocking private endpoints with rules is not yet supported on Google Cloud.

Decision guide:

| Requirement | Pick |
|---|---|
| Only office IPs may log in | Network policy with IPv4 allow rule |
| Only a specific VPC endpoint may connect | Network rule AWSVPCEID in allowed list |
| No access over the public internet at all, account hidden | PrivateLink + `SYSTEM$ENFORCE_PRIVATELINK_ACCESS_ONLY()` |
| Service user from a fixed IP, humans from VPN | user-level policy for the service user, account-level for others |
| SCIM from Okta must work despite strict account policy | Network policy on the SCIM security integration |
| UDF calls an external REST API | External access integration (EGRESS rule + secret) |
| Internal stage only via VPCE | `ENFORCE_NETWORK_RULES_FOR_INTERNAL_STAGES` + INTERNAL_STAGE rule |

### 1.3.3 Data exfiltration

Controls to combine:

| Control | Level | Blocks |
|---|---|---|
| `PREVENT_UNLOAD_TO_INLINE_URL = TRUE` | user parameter (ACCOUNTADMIN sets; BCR 2025_01) | `COPY INTO 's3://…' CREDENTIALS=(…)` (ad hoc URL in the statement). Named stages are not blocked |
| `REQUIRE_STORAGE_INTEGRATION_FOR_STAGE_CREATION = TRUE` | account | creating external stages without a storage integration (no inline keys) |
| `REQUIRE_STORAGE_INTEGRATION_FOR_STAGE_OPERATION = TRUE` | account | loading/unloading via stages without a storage integration |
| `PREVENT_UNLOAD_TO_INTERNAL_STAGES = TRUE` | user parameter | unloading to internal stages (then GET to a laptop) |
| `STORAGE_ALLOWED_LOCATIONS` on the integration | integration | stages pointing outside approved buckets |
| Network policy + `ENFORCE_NETWORK_RULES_FOR_INTERNAL_STAGES` | account | downloading from internal stages from untrusted networks |
| Private connectivity + privatelink-only | account | any public access |
| External access integration allow-list | integration | UDFs calling arbitrary hosts |
| Managed access schemas, sharing restrictions, `REVOKE` IMPORTED/CREATE SHARE | schema/account | owners sharing data on their own |
| Projection/aggregation/join policies | object | partners exporting raw values from shared data |

Typical scenario: *"Prevent users from copying data to their personal S3 buckets."* → `PREVENT_UNLOAD_TO_INLINE_URL` + `REQUIRE_STORAGE_INTEGRATION_FOR_STAGE_CREATION`/`…_OPERATION` + storage integration with `STORAGE_ALLOWED_LOCATIONS` limited to corporate buckets.

### 1.3.4 User, role and grant provisioning (SCIM)

- SCIM 2.0: the IdP (Okta, Microsoft Entra ID, custom) creates/updates/disables **users** and pushes **groups as roles**.
- Snowflake side:

```sql
USE ROLE ACCOUNTADMIN;
CREATE ROLE IF NOT EXISTS okta_provisioner;
GRANT CREATE USER ON ACCOUNT TO ROLE okta_provisioner;
GRANT CREATE ROLE ON ACCOUNT TO ROLE okta_provisioner;
GRANT ROLE okta_provisioner TO ROLE accountadmin;
CREATE OR REPLACE SECURITY INTEGRATION okta_provisioning
  TYPE = SCIM
  SCIM_CLIENT = 'OKTA'                   -- 'AZURE' for Entra ID, 'GENERIC' for custom
  RUN_AS_ROLE = 'OKTA_PROVISIONER';      -- AAD_PROVISIONER / GENERIC_SCIM_PROVISIONER
SELECT SYSTEM$GENERATE_SCIM_ACCESS_TOKEN('OKTA_PROVISIONING');  -- bearer token for the IdP (6-month validity, unverified)
ALTER SECURITY INTEGRATION okta_provisioning SET NETWORK_POLICY = okta_ips;  -- overrides account policy for SCIM
```

- **The SCIM role must own** users/roles created from the IdP, otherwise updates don't sync. Existing users can be brought in by transferring ownership. **Manually created roles can't be taken over** (Okta).
- SCIM provisions users and role membership. **Object privileges are still granted in Snowflake** (to the SCIM-created roles, typically by granting access roles to them).
- Okta doesn't support nested AD groups. Rate limit 500 concurrent requests per SCIM endpoint (HTTP 429). Use hyphens, not underscores, in the account URL. `SYNC_PASSWORD` on the integration controls password sync.
- Audit: `REST_EVENT_HISTORY`.
- Privatelink-only enforcement breaks SCIM unless the IdP reaches the endpoint privately.

### 1.3.5 Authentication overview and security integrations

| Method | For | Object |
|---|---|---|
| Password + MFA | humans | user (TYPE=PERSON) |
| SAML2 SSO (federated) | humans via Okta, Entra ID, ADFS, custom | `SECURITY INTEGRATION TYPE = SAML2` |
| OIDC SSO | humans via OIDC IdP | security integration / auth policy `OIDC` |
| Snowflake OAuth | partner apps (Tableau, custom) acting for a user | `TYPE = OAUTH` |
| External OAuth | IdP-issued tokens (Entra, Okta, PingFederate) | `TYPE = EXTERNAL_OAUTH` |
| Key pair | service users, connectors | `ALTER USER … ADD KEY PAIR` / `RSA_PUBLIC_KEY` |
| Workload Identity Federation | workloads on AWS/Azure/GCP/K8s/GitHub Actions | `WORKLOAD_IDENTITY` on a SERVICE user |
| Programmatic access token | REST APIs, tools that need a "password" | `ALTER USER … ADD PAT` |

**User types**: `PERSON` (humans; password+MFA or SSO), `SERVICE` (no password, no MFA; key pair/OAuth/WIF/PAT), `LEGACY_SERVICE` (password allowed temporarily, being removed), `SERVICE_AGENT` (agents; PATs without network policy).
Single-factor password deprecation: Phase 1 (Sep 2025–Jan 2026) MFA for Snowsight password logins. Phase 2 (May–Jul 2026) new humans need strong auth, no new LEGACY_SERVICE. **Phase 3 (from Aug 2026, rolling)**: humans can't use a password alone anywhere, non-humans can't use passwords at all, and LEGACY_SERVICE users are migrated to SERVICE.

#### Federated authentication / SSO (SAML2)

```sql
CREATE SECURITY INTEGRATION entra_sso
  TYPE = SAML2
  ENABLED = TRUE
  SAML2_ISSUER = 'https://sts.windows.net/<tenant>/'
  SAML2_SSO_URL = 'https://login.microsoftonline.com/<tenant>/saml2'
  SAML2_PROVIDER = 'Custom'            -- OKTA | ADFS | Custom
  SAML2_X509_CERT = 'MIIC...'
  SAML2_SP_INITIATED_LOGIN_PAGE_LABEL = 'Entra SSO'
  SAML2_ENABLE_SP_INITIATED = TRUE
  SAML2_SNOWFLAKE_ACS_URL = 'https://myorg-prod.snowflakecomputing.com/fed/login'
  SAML2_SNOWFLAKE_ISSUER_URL = 'https://myorg-prod.snowflakecomputing.com';
-- or METADATA_URL = '<IdP metadata URL>' instead of the IdP parameters
-- multiple IdPs: ALLOWED_USER_DOMAINS / ALLOWED_EMAIL_PATTERNS, or an authentication policy SECURITY_INTEGRATIONS list
```

- `CREATE INTEGRATION` privilege (ACCOUNTADMIN by default).
- The user's `LOGIN_NAME` (or email) must match the SAML NameID.
- SSO does not provision users. Pair with SCIM.
- MFA for SSO users is the IdP's job by default. To force Snowflake MFA as well: auth policy `MFA_POLICY = (ENFORCE_MFA_ON_EXTERNAL_AUTHENTICATION = 'ALL')`.
- `ALLOW_ID_TOKEN` (account) caches the SSO connection token in the client OS keystore to reduce browser pop-ups.
- Privileged roles blocked in OAuth by default: `OAUTH_ADD_PRIVILEGED_ROLES_TO_BLOCKED_LIST` / `EXTERNAL_OAUTH_ADD_PRIVILEGED_ROLES_TO_BLOCKED_LIST` (default TRUE) block ACCOUNTADMIN, SECURITYADMIN, ORGADMIN as the OAuth session role.

#### MFA

- Methods: **passkeys (recommended)**, TOTP authenticator apps, Duo. `MFA_POLICY = (ALLOWED_METHODS = ('PASSKEY','TOTP'))` limits them.
- New accounts (after the 2024_08 bundle) require password-based human users to enroll.
- `ALLOW_CLIENT_MFA_CACHING = TRUE` (account): token cached up to 4 h in the OS keystore, for drivers/CLI.
- Admin: `ALTER USER … ENROLL MFA`, `ALTER USER … SET MINS_TO_BYPASS_MFA = 10`, `ALTER USER … REMOVE MFA METHOD <name>`.
- ACCOUNTADMIN users: MFA required by best practice.

#### Key-pair authentication and rotation

- RSA ≥ 2048 bits, PKCS#8 PEM, private key encrypted with AES-256-CBC recommended (3DES not). ECDSA only in the Python driver.
- Privilege: OWNERSHIP or **MODIFY PROGRAMMATIC AUTHENTICATION METHODS** on the user.
- **Named key pairs** (recommended now) support role restriction and expiry:

```sql
ALTER USER etl_svc ADD KEY PAIR k2026 PUBLIC_KEY = 'MIIBIjANBgkqh...';
ALTER USER etl_svc ROTATE KEY PAIR k2026 PUBLIC_KEY = 'MIIBIjANBgkqh...new...';
-- old key valid 24 h by default; EXPIRE_ROTATED_KEY_PAIR_AFTER_HOURS = 0 expires it immediately
```
  (Exact clause order for ROLE_RESTRICTION / expiry *unverified*.)
- **Classic rotation with two slots**: `RSA_PUBLIC_KEY` and `RSA_PUBLIC_KEY_2` (max 2 keys). Set the new key in the free slot, switch clients, then `UNSET` the old one. Zero downtime.

```sql
ALTER USER etl_svc SET RSA_PUBLIC_KEY_2 = 'MIIBIjANBgkqh...new...';
-- switch clients to the new private key
ALTER USER etl_svc UNSET RSA_PUBLIC_KEY;
DESC USER etl_svc;   -- RSA_PUBLIC_KEY_FP / RSA_PUBLIC_KEY_2_FP fingerprints
```

#### Workload Identity Federation (WIF)

- Workloads authenticate with their **cloud-native identity** (AWS IAM role, Azure managed identity, GCP service account, any OIDC issuer: Kubernetes EKS/AKS/GKE, GitHub Actions, GitLab, SPIFFE). **No long-lived secrets** (no passwords, keys or PATs to store/rotate).
- On `TYPE = SERVICE` (or `SERVICE_AGENT`) users. Privilege: OWNERSHIP or MODIFY PROGRAMMATIC AUTHENTICATION METHODS.

```sql
CREATE USER aws_lambda_svc
  TYPE = SERVICE
  WORKLOAD_IDENTITY = (TYPE = AWS ARN = 'arn:aws:iam::123456789012:role/etl-lambda')
  DEFAULT_ROLE = etl_role;

CREATE USER gha_deploy
  TYPE = SERVICE
  WORKLOAD_IDENTITY = (TYPE = OIDC
                       ISSUER = 'https://token.actions.githubusercontent.com'
                       SUBJECT = 'repo:acme/dbt:ref:refs/heads/main');
```
- Driver: `authenticator='WORKLOAD_IDENTITY'`, `workload_identity_provider='AWS'|'AZURE'|'GCP'|'OIDC'`.
- Limits: up to 10 workload identities per user. ID token must have `iat`. Azure sovereign clouds not supported.
- Restrict with auth policy `WORKLOAD_IDENTITY_POLICY = (ALLOWED_PROVIDERS = (AWS), ALLOWED_AWS_ACCOUNTS = ('123456789012'))`.

#### Programmatic access tokens (PATs)

```sql
ALTER USER bi_svc ADD PROGRAMMATIC ACCESS TOKEN tableau_pat
  ROLE_RESTRICTION = 'BI_READER'
  DAYS_TO_EXPIRY = 30;                    -- secret shown once
ALTER USER bi_svc ROTATE PROGRAMMATIC ACCESS TOKEN tableau_pat EXPIRE_ROTATED_TOKEN_AFTER_HOURS = 24;
ALTER USER bi_svc REMOVE PROGRAMMATIC ACCESS TOKEN tableau_pat;
```

- Default expiry **15 days**, max **365** (admins can lower via `PAT_POLICY`). Can't extend expiry; revoke and recreate.
- Up to **15 tokens per user** (disabled ones count, expired don't).
- Used as bearer token for REST/SQL API, SCIM, SPCS, Horizon Catalog endpoint, or **as the password** in drivers, BI tools, CLI.
- **Network policy requirement**: SERVICE users can only generate/use a PAT if they are subject to a network policy. PERSON users can generate without, but need a network policy to authenticate with it. SERVICE_AGENT users don't need one. Controlled by `PAT_POLICY = (NETWORK_POLICY_EVALUATION = ENFORCED_REQUIRED | ENFORCED_NOT_REQUIRED | NOT_ENFORCED)`.
- `ROLE_RESTRICTION` is required by default for service users (`REQUIRE_ROLE_RESTRICTION_FOR_SERVICE_USERS = TRUE`). `BLOCKED_ROLES_LIST` prevents tokens restricted to ACCOUNTADMIN etc.
- Managing tokens of another user or service user: OWNERSHIP or MODIFY PROGRAMMATIC AUTHENTICATION METHODS.

#### Authentication policies

```sql
CREATE AUTHENTICATION POLICY sec.pol.humans_sso
  AUTHENTICATION_METHODS = ('SAML')
  SECURITY_INTEGRATIONS = ('ENTRA_SSO')
  CLIENT_TYPES = ('SNOWFLAKE_UI', 'DRIVERS')
  MFA_ENROLLMENT = 'REQUIRED'
  MFA_POLICY = (ALLOWED_METHODS = ('PASSKEY','TOTP'), ENFORCE_MFA_ON_EXTERNAL_AUTHENTICATION = 'NONE');

CREATE AUTHENTICATION POLICY sec.pol.services
  AUTHENTICATION_METHODS = ('KEYPAIR', 'WORKLOAD_IDENTITY', 'PROGRAMMATIC_ACCESS_TOKEN')
  CLIENT_TYPES = ('DRIVERS', 'SNOWFLAKE_CLI')
  PAT_POLICY = (MAX_EXPIRY_IN_DAYS = 90, NETWORK_POLICY_EVALUATION = ENFORCED_REQUIRED)
  WORKLOAD_IDENTITY_POLICY = (ALLOWED_PROVIDERS = (AWS));

ALTER ACCOUNT SET AUTHENTICATION POLICY sec.pol.humans_sso;
ALTER ACCOUNT SET AUTHENTICATION POLICY sec.pol.services FOR ALL SERVICE USERS;  -- user-type targeting (clause form per docs overview; exact syntax unverified)
ALTER USER break_glass_admin SET AUTHENTICATION POLICY sec.pol.admin_password_mfa;  -- user level overrides account
```

- Properties: `AUTHENTICATION_METHODS` (`ALL`, `SAML`, `OIDC`, `PASSWORD`, `OAUTH`, `KEYPAIR`, `PROGRAMMATIC_ACCESS_TOKEN`, `WORKLOAD_IDENTITY`), `CLIENT_TYPES` (`ALL`, `SNOWFLAKE_UI`, `DRIVERS`, `SNOWFLAKE_CLI`, `SNOWSQL`), `CLIENT_POLICY` (minimum driver versions), `SECURITY_INTEGRATIONS`, `MFA_ENROLLMENT` (`REQUIRED`, `REQUIRED_PASSWORD_ONLY`, `OPTIONAL`), `MFA_POLICY`, `PAT_POLICY`, `WORKLOAD_IDENTITY_POLICY`.
- **User-level policy overrides account-level.** One per level. Can target `FOR ALL SERVICE USERS` / person users.
- Login evaluation order: **network policy → authentication policy → password policy (local auth only) → session policy**.
- `CLIENT_TYPES` is best-effort and **not a security boundary**. It doesn't restrict REST APIs. If `MFA_ENROLLMENT = REQUIRED`, `CLIENT_TYPES` must include `SNOWFLAKE_UI` (enrollment happens in Snowsight).
- Privileges: `CREATE AUTHENTICATION POLICY` on schema; `APPLY AUTHENTICATION POLICY` on account (or SECURITYADMIN) to attach.
- Best practice: keep a permissive "break glass" policy on a couple of admin users to avoid lockout.

Decision guide (authentication):

| Scenario | Pick |
|---|---|
| Employees log in via corporate IdP, auto (de)provisioning | SAML2/OIDC SSO + SCIM |
| Airflow on EC2/EKS, no secrets allowed | WIF (TYPE=AWS or OIDC) |
| GitHub Actions deploys with dbt/Snowflake CLI | WIF OIDC (issuer token.actions.githubusercontent.com) |
| Legacy tool only supports username/password | PAT as password (+ network policy, role restriction) |
| Kafka connector / on-prem ETL needing a long-lived credential | Key pair (named key pair, rotate with grace period) |
| Rotate keys without downtime | second key slot / ROTATE KEY PAIR |
| Force passkeys only | auth policy `MFA_POLICY = (ALLOWED_METHODS = ('PASSKEY'))` |
| Service users must never log in to Snowsight | auth policy for service users with `CLIENT_TYPES` excluding SNOWFLAKE_UI (best-effort) + TYPE=SERVICE |
| Different IdP for contractors | second SAML integration + auth policy `SECURITY_INTEGRATIONS` on those users / ALLOWED_EMAIL_PATTERNS |

---

## Checklist and common traps

Parameters and accounts
- [ ] Precedence: session > user > account. Table > schema > database > account. Most specific wins.
- [ ] `NETWORK_POLICY` is the only one ACCOUNTADMIN/SECURITYADMIN sets at both account and user level. The user policy **replaces** (doesn't merge with) the account policy.
- [ ] `PREVENT_UNLOAD_TO_INLINE_URL` is user-level and only ACCOUNTADMIN sets it. The `REQUIRE_STORAGE_INTEGRATION_*` parameters are account-level.
- [ ] Organization account: one per org, Enterprise+, GLOBALORGADMIN, premium ORGANIZATION_USAGE views, account lifecycle. ORGADMIN is being phased out.
- [ ] Multi-account when you need a different edition, region, network/auth controls or admin separation. Otherwise use logical isolation in one account.

RBAC/UBAC/DAC
- [ ] CREATE comes only from the **primary** role. Other privileges can come from secondary roles.
- [ ] Direct user grants work only with secondary roles **ALL**. CREATE/OWNERSHIP can't go to users. No future grants to users.
- [ ] Database roles can't be activated. Grant to account roles. Account roles can't be granted to database roles. Use them for sharing subsets.
- [ ] Functional vs access roles is a convention, not a feature.
- [ ] Custom roles roll up to SYSADMIN, otherwise even ACCOUNTADMIN can't manage their objects.
- [ ] Managed access schema: only schema owner or MANAGE GRANTS can grant. Streamlit USAGE isn't auto-granted there.
- [ ] Use `IS_ROLE_IN_SESSION` in policies (hierarchy + secondary). It returns NULL in shares, so use `CURRENT_ACCOUNT()` / database roles there.
- [ ] Streamlit = owner's rights. Container runtime needs compute pool USAGE. EMBED isn't implied by OWNERSHIP.
- [ ] Shared Workspaces: schema objects with READ/WRITE/OWNERSHIP. Private workspaces live in the personal database. File access ≠ data access.

Governance
- [ ] **Masking policies cannot be attached to system tags.** Map classification → own tags (`column_tag_map`) → tag-based masking.
- [ ] Classification profile (auto) vs SYSTEM$CLASSIFY (on demand). Profile on DB/schema (schema overrides DB). About 1 h delay.
- [ ] Direct column masking beats tag-based masking. One masking policy per data type per tag.
- [ ] Row access before masking. A column can't be in both signatures.
- [ ] Aggregation = min group size (remainder group). Projection = can filter/join but not output. Join = must join, optional allowed keys.
- [ ] Editions: masking/RAP/tags-masking/classification/DMFs/privacy policies/rekeying → Enterprise. TSS/PrivateLink/PHI/PCI/failover → BC.
- [ ] Secure views hide the definition and disable leaking optimizations. Slower. Required for sharing views.

Data quality
- [ ] DMF schedule is per table (all DMFs on that table share it). `TRIGGER_ON_CHANGES` saves cost. Only scheduled runs are billed (serverless).
- [ ] Anomaly detection = `ANOMALY_DETECTION = TRUE` on ROW_COUNT/FRESHNESS DMFs. Volume and freshness only.
- [ ] DMFs not on hybrid tables, streams, shared objects or reader accounts. 50,000 associations per account.
- [ ] Data profile in Snowsight = zero setup but uses a warehouse.

Security
- [ ] TSS self-service: REGISTER → wait 72 h → GET_CMK_CONFIG → authorise in KMS → VERIFY → ACTIVATE. One CMK at a time. `REKEY_SAME_CMK` after auto-rotation. Revoking the CMK = Snowflake can't read data.
- [ ] Periodic rekeying (Enterprise) ≠ automatic key rotation (all editions) ≠ TSS (BC).
- [ ] Network policy levels: integration > user > account. Blocked beats allowed. VPCE rules beat IP rules for private traffic.
- [ ] Internal stage protection needs `ENFORCE_NETWORK_RULES_FOR_INTERNAL_STAGES`.
- [ ] `SYSTEM$ENFORCE_PRIVATELINK_ACCESS_ONLY()` = ACCOUNTADMIN, BC, service endpoints only (not stage buckets). Can break SCIM/SaaS tools.
- [ ] External access integration = egress (UDF → internet). Network policy = ingress.
- [ ] SCIM role must own the users/roles. Manually created roles aren't managed. Put a network policy on the SCIM integration.
- [ ] Auth policy: user overrides account. `CLIENT_TYPES` is not a security boundary. Order: network → authentication → password → session policy.
- [ ] PAT: 15-day default, 365 max, 15 per user, network policy required for SERVICE users, role restriction. WIF = no secrets at all.
- [ ] Key pair: 2 slots (`RSA_PUBLIC_KEY`, `RSA_PUBLIC_KEY_2`) or named key pairs with `ROTATE KEY PAIR` (24 h grace).
- [ ] Phase 3 of password deprecation (from Aug 2026): humans can't use a password alone, service users can't use passwords at all.

Unverified points
- Default `DEFAULT_SECONDARY_ROLES = ('ALL')` for new users.
- Schema-level future grants override database-level future grants (long-standing rule, not re-read this session).
- 30-day automatic key rotation interval; SCIM token validity 6 months; `SYSTEM$AUTHORIZE_PRIVATELINK` name.
- Exact clause syntax of `ALTER ACCOUNT SET AUTHENTICATION POLICY … FOR ALL SERVICE USERS` and of named key pair options.
- Restricted caller's rights details; Workspaces replication details.

---

## Sources

Verified on docs.snowflake.com, 22 Dec 2026:
- Parameters: https://docs.snowflake.com/en/sql-reference/parameters
- Account identifiers: https://docs.snowflake.com/en/user-guide/admin-account-identifier
- Organization accounts: https://docs.snowflake.com/en/user-guide/organization-accounts
- Overview of access control (DAC/RBAC/UBAC, system roles, secondary roles): https://docs.snowflake.com/en/user-guide/security-access-control-overview
- Access control best practices: https://docs.snowflake.com/en/user-guide/security-access-control-considerations
- GRANT … TO USER: https://docs.snowflake.com/en/sql-reference/sql/grant-privilege-user
- USE SECONDARY ROLES: https://docs.snowflake.com/en/sql-reference/sql/use-secondary-roles
- IS_ROLE_IN_SESSION: https://docs.snowflake.com/en/sql-reference/functions/is_role_in_session
- Streamlit privileges: https://docs.snowflake.com/en/developer-guide/streamlit/object-management/privileges
- Shared workspaces: https://docs.snowflake.com/en/user-guide/ui-snowsight/workspaces-shared
- Secure views: https://docs.snowflake.com/en/user-guide/views-secure
- Tag-based masking: https://docs.snowflake.com/en/user-guide/tag-based-masking-policies
- Aggregation policies: https://docs.snowflake.com/en/user-guide/aggregation-policies
- Projection policies: https://docs.snowflake.com/en/user-guide/projection-policies
- Join policies: https://docs.snowflake.com/en/user-guide/join-policies
- Automatic classification / profiles: https://docs.snowflake.com/en/user-guide/classify-auto
- SYSTEM$CLASSIFY: https://docs.snowflake.com/en/sql-reference/stored-procedures/system_classify
- Editions: https://docs.snowflake.com/en/user-guide/intro-editions
- Data quality intro: https://docs.snowflake.com/en/user-guide/data-quality-intro
- Working with DMFs: https://docs.snowflake.com/en/user-guide/data-quality-working
- DMF access control: https://docs.snowflake.com/en/user-guide/data-quality-access-control
- Anomaly detection: https://docs.snowflake.com/en/user-guide/data-quality-anomaly
- Data profiling: https://docs.snowflake.com/en/user-guide/data-quality-profile
- Tri-Secret Secure: https://docs.snowflake.com/en/user-guide/security-encryption-tss
- TSS self-service: https://docs.snowflake.com/en/user-guide/security-encryption-tss-self-serve
- SYSTEM$ACTIVATE_CMK_INFO: https://docs.snowflake.com/en/sql-reference/functions/system_activate_cmk_info
- Network rules: https://docs.snowflake.com/en/user-guide/network-rules
- Network policies: https://docs.snowflake.com/en/user-guide/network-policies
- External network access: https://docs.snowflake.com/en/developer-guide/external-network-access/creating-using-external-network-access
- Private connectivity (inbound): https://docs.snowflake.com/en/user-guide/private-connectivity-inbound
- SYSTEM$ENFORCE_PRIVATELINK_ACCESS_ONLY: https://docs.snowflake.com/en/sql-reference/functions/system_enforce_privatelink_access_only
- Enforcement of privatelink-only access: https://docs.snowflake.com/en/user-guide/security-disable-public-access-privatelink
- PREVENT_UNLOAD_* change (BCR 2025_01): https://docs.snowflake.com/release-notes/bcr-bundles/2025_01/bcr-1841
- SCIM overview: https://docs.snowflake.com/en/user-guide/scim-intro
- Okta SCIM: https://docs.snowflake.com/en/user-guide/scim-okta
- SAML2 security integration: https://docs.snowflake.com/en/sql-reference/sql/create-security-integration-saml2
- Authentication policies: https://docs.snowflake.com/en/user-guide/authentication-policies
- CREATE AUTHENTICATION POLICY: https://docs.snowflake.com/en/sql-reference/sql/create-authentication-policy
- MFA: https://docs.snowflake.com/en/user-guide/security-mfa
- Single-factor password deprecation: https://docs.snowflake.com/en/user-guide/security-mfa-rollout
- Key-pair auth and rotation: https://docs.snowflake.com/en/user-guide/key-pair-auth
- Workload identity federation: https://docs.snowflake.com/en/user-guide/workload-identity-federation
- Programmatic access tokens: https://docs.snowflake.com/en/user-guide/programmatic-access-tokens
