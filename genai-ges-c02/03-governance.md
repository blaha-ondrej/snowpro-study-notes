# 3.0 Snowflake Gen AI Governance (29 %)

> Documentation state as of 17 Dec 2026, verified on docs.snowflake.com. The study guide is from April 2026, and some things have moved since then (allowlist deprecated, new views, per-user quotas, Cortex AI Guardrails). Each such item carries a note **"before vs. today"**. Anything that could not be verified is marked *(unverified)*.

Contents:
- [3.1 Model access controls](#31-model-access-controls) — allowlist, model RBAC, cross-region, Cortex Guard, AI Guardrails, AI_REDACT, REST API auth
- [3.2 RBAC](#32-rbac--grant-and-revoke) — database roles, account privileges, object privileges, owner's vs caller's rights
- [3.3 Costs](#33-costs--management-monitoring-optimization) — how each service is billed, ACCOUNT_USAGE views, budgets, quotas, tags
- [3.4 AI Observability](#34-ai-observability) — TruLens, metrics, event table, privileges
- [Checklist and common traps](#checklist-and-common-traps)

---

## 3.1 Model access controls

### 3.1.1 Two layers of model access control

Snowflake has two mechanisms to restrict **which LLMs** someone may call. Note: this is **in addition to** the feature privileges (CORTEX_USER / USE AI FUNCTIONS). Model access does not replace feature privileges.

| | `CORTEX_MODELS_ALLOWLIST` (legacy) | Model RBAC (`SNOWFLAKE.MODELS`) |
|---|---|---|
| Level | account parameter | model objects + application roles |
| Who sets it | only **ACCOUNTADMIN** (`ALTER ACCOUNT`) | whoever can grant application roles (ACCOUNTADMIN) |
| Granularity | whole account, same for everyone | per role |
| Values | `'All'`, `'None'`, or a comma-separated list of models | `GRANT APPLICATION ROLE SNOWFLAKE."CORTEX-MODEL-ROLE-<MODEL>"` |
| Status | deprecated: since August 2026 it can only be changed to `'None'`, removed later in 2026 | recommended approach |

#### CORTEX_MODELS_ALLOWLIST

```sql
USE ROLE ACCOUNTADMIN;

-- all models (default)
ALTER ACCOUNT SET CORTEX_MODELS_ALLOWLIST = 'All';

-- only selected models; names are case-sensitive and LOWERCASE
ALTER ACCOUNT SET CORTEX_MODELS_ALLOWLIST = 'mistral-large2,llama3.1-70b';

-- nothing via the allowlist; access only via RBAC grants
ALTER ACCOUNT SET CORTEX_MODELS_ALLOWLIST = 'None';

SHOW PARAMETERS LIKE 'CORTEX_MODELS_ALLOWLIST' IN ACCOUNT;
```

Gotchas:
- Account level only: cannot be set per user or per session.
- Model names in lowercase (`'llama3.1-70b'`, not `'LLAMA3.1-70B'`).
- `'None'` **does not block** RBAC grants: whoever has the model role can call the model.

#### Model RBAC: objects in SNOWFLAKE.MODELS

- The schema `SNOWFLAKE.MODELS` contains objects representing Cortex models.
- For each model there is an application role `CORTEX-MODEL-ROLE-<MODEL>`, plus `CORTEX-MODEL-ROLE-ALL` (all current and future models).
- The schema is refreshed daily by the managed task `SNOWFLAKE.MODELS.CORTEX_BASE_MODELS_REFRESH_TASK` (cannot be changed). Manually: `CALL SNOWFLAKE.MODELS.CORTEX_BASE_MODELS_REFRESH();` (does not create duplicates). Occasional FAILED runs in TASK_HISTORY can be ignored.

```sql
USE ROLE ACCOUNTADMIN;

-- populate / refresh model objects and application roles
CALL SNOWFLAKE.MODELS.CORTEX_BASE_MODELS_REFRESH();

SHOW CORTEX BASE MODELS;                       -- available models (per docs)
SHOW APPLICATION ROLES IN APPLICATION SNOWFLAKE;  -- CORTEX-MODEL-ROLE-*

-- role DATA_SCIENTIST may use only llama3.1-70b
GRANT APPLICATION ROLE SNOWFLAKE."CORTEX-MODEL-ROLE-LLAMA3.1-70B" TO ROLE data_scientist;

-- role AI_POWER may use all models, including future ones
GRANT APPLICATION ROLE SNOWFLAKE."CORTEX-MODEL-ROLE-ALL" TO ROLE ai_power;

-- call via the model object (fully qualified identifier, quoted, case-sensitive)
SELECT AI_COMPLETE('SNOWFLAKE.MODELS."LLAMA3.1-70B"', 'Summarize: ...');
-- or a plain name, which resolves into SNOWFLAKE.MODELS
SELECT AI_COMPLETE('llama3.1-70b', 'Summarize: ...');
```

**Default bootstrap (trap!)**: accounts with allowlist `'All'` (including new ones) get a grant of `CORTEX-MODEL-ROLE-ALL` → application role `SNOWFLAKE.PUBLIC` → which flows into account role `PUBLIC`. A plain `REVOKE ... FROM ROLE PUBLIC` **will not remove** it. Correct way:

```sql
-- remove everyone's access to all models via PUBLIC
CALL SNOWFLAKE.LOCAL.REVOKE_FROM_PUBLIC_APPLICATION_ROLE('APP_ROLE', 'CORTEX-MODEL-ROLE-ALL');
-- restore
CALL SNOWFLAKE.LOCAL.GRANT_TO_PUBLIC_APPLICATION_ROLE('APP_ROLE', 'CORTEX-MODEL-ROLE-ALL');
-- audit
SHOW GRANTS TO APPLICATION ROLE SNOWFLAKE.PUBLIC;
```

#### How the allowlist and RBAC interact

1. Cortex first looks up the model object in `SNOWFLAKE.MODELS`.
2. Access is allowed if **the role has USAGE on the model object (RBAC)** **OR** the model is in the allowlist (or the allowlist = `'All'`).
3. Denied only when **both** checks fail.

Consequence: if you really want to enforce RBAC, set the allowlist to `'None'` (otherwise `'All'` lets everyone through) and remove the bootstrap grant from PUBLIC.

Other points:
- **ACCOUNTADMIN always has access to all models.** Test restrictions with a different role and `USE SECONDARY ROLES NONE;` (secondary roles count).
- Model access ≠ guarantee the model will run: an error can also come from cross-region, legacy or end-of-life models.
- Affected features: AI_COMPLETE, AI_CLASSIFY, AI_FILTER, AI_AGG, AI_SUMMARIZE_AGG, AI_TRANSCRIBE, AI_EXTRACT, AI_SENTIMENT, AI_TRANSLATE, AI_PARSE_DOCUMENT, AI_REDACT, Cortex REST API, AI Gateway, Cortex Playground, CoCo (Cortex Code), Cortex Agents, Snowflake CoWork (Intelligence).
- REST API / AI Gateway: a grant change takes effect **only after up to 5 minutes**; AI functions sooner.
- The CoCo model picker shows only models available to the current role.
- Native apps have their own role hierarchy: grant the model role to the application, not to the consumer's PUBLIC.

**Scenarios:**
- *Compliance wants nobody to use models other than Snowflake-hosted open-source ones, except the DS team, which may use Claude.* → allowlist `'None'`, remove `CORTEX-MODEL-ROLE-ALL` from `SNOWFLAKE.PUBLIC`, grant `CORTEX-MODEL-ROLE-LLAMA...` to role `ANALYST`, grant `CORTEX-MODEL-ROLE-CLAUDE-...` to role `DS`.
- *Admin set the allowlist to `'mistral-large2'`, but a user with role X still calls llama.* → role X has an RBAC grant on llama (OR logic).
- *ACCOUNTADMIN tests the restriction and everything works.* → ACCOUNTADMIN always has everything; test with another role.

### 3.1.2 Cross-region inference

Parameter `CORTEX_ENABLED_CROSS_REGION`:

| Property | Value |
|---|---|
| Level | **account** only (not user, not session) |
| Who | only **ACCOUNTADMIN** via `ALTER ACCOUNT`; **not ORGADMIN** |
| Values – disabled | `'DISABLED'` (home region only) |
| Global | `'ANY_REGION'` |
| Per cloud | `'AWS_GLOBAL'`, `'AZURE_GLOBAL'`, `'GCP_GLOBAL'` |
| Regional | `'AWS_US'`, `'AWS_EU'`, `'AWS_APJ'`, `'AWS_JP'`, `'AWS_AU'`, `'AWS_IN'`, `'AWS_KR'`, `'AWS_UK'`, `'AWS_CA'`, `'AZURE_US'`, `'AZURE_EU'`, `'GCP_US'`; can be combined with commas |
| Default | **before vs. today:** historically `DISABLED`. Today: new organizations after 9 Mar 2026 → `ANY_REGION`; other commercial accounts got a same-cloud geography (e.g. `AWS_US`, `AZURE_EU`) – BCR 2026_06. Always check `SHOW PARAMETERS`. |

```sql
USE ROLE ACCOUNTADMIN;
ALTER ACCOUNT SET CORTEX_ENABLED_CROSS_REGION = 'ANY_REGION';
ALTER ACCOUNT SET CORTEX_ENABLED_CROSS_REGION = 'AWS_EU';          -- EU data residency
ALTER ACCOUNT SET CORTEX_ENABLED_CROSS_REGION = 'AWS_US,AZURE_US';  -- combination
ALTER ACCOUNT SET CORTEX_ENABLED_CROSS_REGION = 'DISABLED';
SHOW PARAMETERS LIKE 'CORTEX_ENABLED_CROSS_REGION' IN ACCOUNT;
```

Key facts:
- **Data stays in the home region.** Only the inference payload (prompt + response) goes to the processing region, **transiently**, and it **is not persisted there**.
- Within the same cloud over the private backbone, between clouds over the internet with **mTLS**; always encrypted.
- **Billed in the requesting (home) region**, credits per the home region; **no egress charges**.
- **Latency** depends on infrastructure and network; recommendation: test your use case.
- `DISABLED` = only models deployed in the region → frontier models are sometimes unavailable (typical question: "model is not available in the region" → enable cross-region).
- Cortex Search cross-region is not supported in all regions.
- **Gov regions – before vs. today:** older docs said "not supported in gov regions". Today: US Commercial Gov and FedRAMP High/DoD set `AWS_US` (FIPS endpoints), processing stays in the US; DoD is isolated.
- You can find the inference region e.g. in `CORTEX_REST_API_USAGE_HISTORY.INFERENCE_REGION` and in `CORTEX_AGENT_USAGE_HISTORY.METADATA:inference_region`.

**Scenarios:**
- *An EU bank wants Claude, but data must not leave the EU.* → `'AWS_EU'` (or `'AZURE_EU'`), not `ANY_REGION`.
- *An account in a region where model X is not available gets a "model unavailable" error.* → enable cross-region (ACCOUNTADMIN).
- *Who pays the credits when a request from eu-central-1 is processed in us-west-2?* → billed in eu-central-1 (requesting region).

### 3.1.3 Data and content security

#### Data and training
- Snowflake **does not train models on Customer Data** (explicitly for Cortex Analyst and for Cortex in general).
- LLMs run inside the **Snowflake service perimeter**; data does not leave the Snowflake governance boundary (exception: cross-region payload, see above).
- Cortex Analyst uses **semantic model metadata** to generate SQL; the SQL then runs in your warehouse. In multi-turn conversations it has no access to the results of previous queries.

#### Cortex Guard (option in AI_COMPLETE)
- Enabled with `guardrails: TRUE` in the `model_parameters` (options) of `AI_COMPLETE` / `SNOWFLAKE.CORTEX.COMPLETE`. Default `FALSE`.
- Built on **Meta Llama Guard 3** (at GA in 2024 it was Llama Guard 2).
- Filters the **model's response** (output) – violent crimes, hate, sexual content, self-harm, etc. – by evaluating it before it is returned to the application.
- When triggered it returns text like *"Response filtered by Cortex Guard"* *(unverified – not found in current docs; the docs only say unsafe responses "are filtered before being returned")*.
- **Cost:** on top of AI_COMPLETE, Cortex Guard bills **compute based on the number of input tokens it processes** (= the AI_COMPLETE output it checks). With `show_details`, the usage object contains `guardrail_tokens`.

```sql
SELECT AI_COMPLETE(
  model => 'mistral-large2',
  prompt => 'Write a reply to the customer: ...',
  model_parameters => {'temperature': 0, 'max_tokens': 500, 'guardrails': TRUE}
);
```

Other AI_COMPLETE `model_parameters`: `temperature` 0–1 (default 0), `top_p` 0–1, `max_tokens` (default 4096), `guardrails` (default FALSE); also `response_format` (JSON schema) and `show_details`.

#### Cortex AI Guardrails (separate, newer feature)
- Protection against **prompt injection and jailbreak** (including indirect injection in tool outputs) for **CoCo, Snowflake CoWork and Cortex Agents** (not the REST API, not AI_COMPLETE).
- Configured via the `AI_SETTINGS` parameter (YAML), ACCOUNTADMIN only.
- Modes `BLOCK` (default) and `LOG` (log only); value in uppercase.
- Requirements: Enterprise+, commercial account (not Gov/VPS/Sovereign), cross-region enabled.
- Cost: per scanned tokens; LOG is billed the same as BLOCK. View `CORTEX_AI_GUARDRAILS_USAGE_HISTORY` (column `GUARDRAILS_SIGNAL`).

```sql
ALTER ACCOUNT SET AI_SETTINGS = $$
  guardrails:
    advanced_prompt_injection:
      - enabled: true
        mode: LOG
$$;
SHOW PARAMETERS LIKE 'AI_SETTINGS' IN ACCOUNT;
ALTER ACCOUNT UNSET AI_SETTINGS;

SELECT * FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_AI_GUARDRAILS_USAGE_HISTORY
WHERE GUARDRAILS_SIGNAL = TRUE
  AND USAGE_TIME >= DATEADD('hour', -72, CURRENT_TIMESTAMP());
```

| | Cortex Guard | Cortex AI Guardrails |
|---|---|---|
| Protects against | harmful/unsafe LLM **output** | prompt injection / jailbreak in **input and tool outputs** |
| Where | AI_COMPLETE / COMPLETE | CoCo, CoWork, Agents |
| Enabling | `guardrails: TRUE` per call | `AI_SETTINGS` on the account |
| Model | Llama Guard 3 | (internal) |
| Billing | input tokens processed by the guard, on top of AI_COMPLETE | per scanned tokens (BLOCK and LOG alike) |

#### AI_REDACT
```sql
AI_REDACT( <input> [, <categories> ] [, <return_error_details> ] [, <mode> ] )
```
- Categories: `NAME`, `EMAIL`, `PHONE_NUMBER`, `DATE_OF_BIRTH`, `GENDER`, `AGE`, `ADDRESS`, `NATIONAL_ID` (US SSN), `PASSPORT` (US/UK/CA), `TAX_IDENTIFIER`, `PAYMENT_CARD_DATA`, `DRIVERS_LICENSE`, `IP_ADDRESS`. Without `categories` → all. Invalid category → error.
- `mode`: `'redact'` (default, returns VARCHAR with `[NAME]` etc.) or `'detect'` (OBJECT with `spans`: category, start, end, text).
- Limits: input+output **4,096 tokens**, output 1,024 → split long texts with `SPLIT_TEXT_RECURSIVE_CHARACTER`. Works best for English, US PII (+ some UK/CA). Best-effort, may miss PII.
- Cost: input + output tokens. The role needs CORTEX_USER.

```sql
SELECT AI_REDACT('My name is John Smith, email john@acme.com');
-- My name is [NAME], email [EMAIL]

SELECT AI_REDACT(ticket_text, ['NAME','EMAIL']) FROM support_tickets;
SELECT AI_REDACT(ticket_text, mode => 'detect') FROM support_tickets;

-- pipeline: redact first, analyze afterwards
INSERT INTO tickets_clean
SELECT id, AI_REDACT(ticket_text) FROM support_tickets;
SELECT id, AI_SENTIMENT(text_redacted) FROM tickets_clean;
```

Other data protection tools (combine them): masking policies and row access policies on source tables (they also apply to data going into AI functions, because AI functions read via SQL in the role's context), `SYSTEM$CLASSIFY` / sensitive data classification.

#### Hallucinations and bias
- **RAG** (Cortex Search) → answer grounded in context; measure **groundedness** and **context relevance** (TruLens).
- `temperature: 0` for deterministic answers; structured output (`response_format`).
- Prompt: "answer only from the context, otherwise say you don't know".
- Cortex Analyst: **verified queries** (VQR), a well-described semantic model, custom instructions.
- A larger / stronger model or fine-tuning for the domain.
- LLM-as-a-judge evaluation (AI Observability), human review of outputs; Cortex Guard for harmful content.

### 3.1.4 REST API authentication

The Cortex REST API (`/api/v2/cortex/inference:complete`, `/api/v2/cortex/agent:run`, Analyst `/api/v2/cortex/analyst/message`, Search `.../cortex-search-services/<name>:query`) supports:

| Method | `X-Snowflake-Authorization-Token-Type` |
|---|---|
| Key-pair (JWT) | `KEYPAIR_JWT` |
| OAuth | `OAUTH` |
| Programmatic access token (PAT) | `PROGRAMMATIC_ACCESS_TOKEN` |
| Workload identity federation | `WORKLOAD_IDENTITY_FEDERATION` |

- Always `Authorization: Bearer <token>`. The type header is **optional**; without it Snowflake infers the type from the token.
- Request role: header `X-Snowflake-Role` (otherwise the user's default role).
- **JWT:** `iss` = `<ACCOUNT>.<USER>.SHA256:<fingerprint>` (uppercase), `sub` = `<ACCOUNT>.<USER>`; valid for **max 1 hour** regardless of `exp`. Fingerprint from `DESCRIBE USER` → `RSA_PUBLIC_KEY_FP`. Generate: `snow connection generate-jwt --user JDOE --account TEST --private-key-file=rsa_key.p8`.
- **PAT:**
  - `ALTER USER <u> ADD PROGRAMMATIC ACCESS TOKEN <name> ROLE_RESTRICTION = '<role>' DAYS_TO_EXPIRY = 30;`
  - The secret is shown **only once** (column `token_secret`).
  - Default expiry 15 days, max 365 (can be lowered with `MAX_EXPIRY_IN_DAYS`).
  - **Network policy:** a SERVICE user must be subject to a network policy to both generate and use a PAT. A PERSON user can generate a token without a policy, but **must be subject to a network policy to authenticate with it** (temporary bypass `MINS_TO_BYPASS_NETWORK_POLICY_REQUIREMENT`). SERVICE_AGENT does not need a policy.
  - `ROLE_RESTRICTION` is mandatory for service users; a role-restricted PAT **does not activate secondary roles**.
  - Max 15 tokens per user. The authentication policy must allow `'PROGRAMMATIC_ACCESS_TOKEN'` in `AUTHENTICATION_METHODS`.

```bash
curl -X POST "https://<org>-<account>.snowflakecomputing.com/api/v2/cortex/inference:complete" \
  -H "Authorization: Bearer $PAT" \
  -H "X-Snowflake-Authorization-Token-Type: PROGRAMMATIC_ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"model":"mistral-large2","messages":[{"role":"user","content":"Hello"}]}'
```

```sql
CREATE NETWORK POLICY cortex_api_np ALLOWED_IP_LIST = ('203.0.113.0/24');
ALTER USER svc_cortex SET NETWORK_POLICY = cortex_api_np;
ALTER USER svc_cortex ADD PAT cortex_app ROLE_RESTRICTION = 'CORTEX_APP_ROLE' DAYS_TO_EXPIRY = 90;
```

---

## 3.2 RBAC – grant and revoke

### 3.2.1 Database roles in the SNOWFLAKE database

| Database role | What it grants | Granted to PUBLIC by default? |
|---|---|---|
| `SNOWFLAKE.CORTEX_USER` | all "Covered AI Features": AI functions, Search, Agents, Analyst, Fine-tuning usage, CoWork, Knowledge Extensions, AI Observability | **yes** |
| `SNOWFLAKE.AI_FUNCTIONS_USER` | only **scalar** AI functions (not AI_AGG / AI_SUMMARIZE_AGG); not Agents/Analyst/Search/Fine-tuning | no |
| `SNOWFLAKE.CORTEX_EMBED_USER` | AI_EMBED, EMBED_TEXT_768/1024, creating a Search service with managed embeddings | no |
| `SNOWFLAKE.CORTEX_ANALYST_USER` | **only** Cortex Analyst | no |
| `SNOWFLAKE.CORTEX_AGENT_USER` | Cortex Agents, Snowflake CoWork (Intelligence), CoCo; not other AI features nor Analyst | no |
| `SNOWFLAKE.COPILOT_USER` | Snowflake Copilot | **yes** |

Rules:
- **Database roles cannot be granted directly to a user** → always via an account role.
- Managed by ACCOUNTADMIN.
- Revoking from PUBLIC is not enough if the role is also granted elsewhere (revoke it there too).
- Revoking from PUBLIC **does not stop ACCOUNTADMIN** (it can grant it back).

```sql
USE ROLE ACCOUNTADMIN;

-- opt-out: remove from everyone
REVOKE DATABASE ROLE SNOWFLAKE.CORTEX_USER  FROM ROLE PUBLIC;
REVOKE DATABASE ROLE SNOWFLAKE.COPILOT_USER FROM ROLE PUBLIC;

-- add selectively
CREATE ROLE cortex_user_role;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_USER TO ROLE cortex_user_role;
GRANT ROLE cortex_user_role TO USER jnovak;

GRANT DATABASE ROLE SNOWFLAKE.CORTEX_ANALYST_USER TO ROLE bi_users;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_AGENT_USER   TO ROLE si_users;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_EMBED_USER   TO ROLE search_builders;
GRANT DATABASE ROLE SNOWFLAKE.AI_FUNCTIONS_USER   TO ROLE etl_role;

SHOW GRANTS OF DATABASE ROLE SNOWFLAKE.CORTEX_USER;
SHOW GRANTS TO ROLE PUBLIC;
```

Trap: `REVOKE IMPORTED PRIVILEGES ON DATABASE SNOWFLAKE FROM ROLE PUBLIC` also cuts off Cortex, but **it also breaks ACCOUNT_USAGE** and more – not the recommended approach.

### 3.2.2 Account privilege USE AI FUNCTIONS (newer layer)

- To call an AI function you need **both**: `USE AI FUNCTIONS` (account) **and** `CORTEX_USER` or `AI_FUNCTIONS_USER`.
- `USE AI FUNCTIONS` is **granted to PUBLIC by default**. Managed only by ACCOUNTADMIN.
- Per-function variant `USE AI FUNCTION <name>` (e.g. `AI_COMPLETE`) – OR with the blanket privilege.
- Whoever has `USE AI FUNCTIONS` without CORTEX_USER can still call AI_AGG and AI_SUMMARIZE_AGG.
- Does not apply to AI functions in Native Apps.

```sql
REVOKE USE AI FUNCTIONS ON ACCOUNT FROM ROLE PUBLIC;

CREATE ROLE ai_complete_only;
GRANT USE AI FUNCTION AI_COMPLETE ON ACCOUNT TO ROLE ai_complete_only;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_USER TO ROLE ai_complete_only;
```

Restricted caller's rights (SPCS / procedures `EXECUTE AS RESTRICTED CALLER`):
```sql
GRANT CALLER USE AI FUNCTIONS ON ACCOUNT TO ROLE <service_owner_role>;
GRANT CALLER DATABASE ROLE SNOWFLAKE.CORTEX_USER TO ROLE <service_owner_role>;
```

### 3.2.3 Object privileges per feature

#### Cortex Search
| Action | Privileges |
|---|---|
| Create | `CREATE CORTEX SEARCH SERVICE` on the schema, `SELECT` on source tables/views, `USAGE` on the warehouse, + `CORTEX_USER` or `CORTEX_EMBED_USER` (with user-provided embeddings the embed role is not needed) |
| Query | `USAGE` on the service + `USAGE` on database and schema |
| Suspend/resume indexing/serving, refresh, target lag, warehouse | `OPERATE` |
| Other property changes | `OWNERSHIP` |
| Tag | `APPLY` (tag) |
| Request logs (`GET_AI_OBSERVABILITY_EVENTS`) | `MONITOR` |

**Owner's rights:** a Search service searches with the **owner's** rights. Whoever has USAGE on the service sees **all indexed data**, even without SELECT on the source table. → For different groups create **different services** or filter via `ATTRIBUTES` / a filter in the query. A row access policy on the source is not evaluated for the caller when querying the service.

```sql
GRANT CREATE CORTEX SEARCH SERVICE ON SCHEMA kb.docs TO ROLE search_admin;
GRANT USAGE ON DATABASE kb TO ROLE support_agent;
GRANT USAGE ON SCHEMA kb.docs TO ROLE support_agent;
GRANT USAGE ON CORTEX SEARCH SERVICE kb.docs.manuals_search TO ROLE support_agent;
REVOKE USAGE ON CORTEX SEARCH SERVICE kb.docs.manuals_search FROM ROLE support_agent;
```

#### Cortex Analyst
- Role: `CORTEX_USER` or `CORTEX_ANALYST_USER`.
- Semantic **view**: `SELECT` on the semantic view (to query it through Analyst; `REFERENCES` allows seeing the definition/`DESCRIBE`) *(SELECT vs REFERENCES distinction for semantic views from the CREATE SEMANTIC VIEW reference page – unverified in this session)*; + `SELECT` on the underlying tables.
- Semantic model **YAML on a stage**: `READ` (or WRITE) on the stage, `SELECT` on tables, `USAGE` on Cortex Search services used in the model.
- Disabling: `ALTER ACCOUNT SET ENABLE_CORTEX_ANALYST = FALSE;` (default TRUE; blocks even ACCOUNTADMIN, which can however turn it back on).
- Analyst generates SQL that runs **with the calling role's privileges** in its warehouse → masking/row access policies apply.

```sql
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_ANALYST_USER TO ROLE sales_analyst;
GRANT SELECT ON SEMANTIC VIEW sales.sem.revenue_sv TO ROLE sales_analyst;
GRANT SELECT ON ALL TABLES IN SCHEMA sales.core TO ROLE sales_analyst;
GRANT READ ON STAGE sales.sem.models TO ROLE sales_analyst;   -- YAML only
```

#### Cortex Agents
| Privilege | Object | Purpose |
|---|---|---|
| `CREATE AGENT` | schema | create an agent |
| `USAGE` | agent | call the agent (+ USAGE on DB and schema + privileges on tools) |
| `MODIFY` | agent | change / drop / restore (restore + CREATE AGENT) |
| `MONITOR` | agent | see threads, logs, traces |
| `OWNERSHIP` | agent | creator, transferable |
| `USAGE` | warehouse | tools run SQL |

- Role: `CORTEX_USER` or `CORTEX_AGENT_USER`.
- Tools: Search → USAGE on the service; Analyst → semantic view/tables; custom tool (UDF/procedure) → USAGE.
- **Tools run with the caller's roles** (active primary + secondary roles), not with the agent owner's rights. Exception: a procedure used as a custom tool runs per its definition (owner's / caller's rights). A Search service inside an agent still searches with owner's rights.
- Missing privilege on a tool: default `accept` → only a warning (the run continues with the tools the role can access); `orchestration.tool_not_accessible = reject` → the run fails.
- `DEFAULT_SECONDARY_ROLES = ('ALL')` → all of the user's roles are active; a role-restricted PAT does not activate secondary roles.

```sql
GRANT CREATE AGENT ON SCHEMA ai.agents TO ROLE agent_dev;
GRANT USAGE ON AGENT ai.agents.sales_agent TO ROLE sales_team;
GRANT MONITOR ON AGENT ai.agents.sales_agent TO ROLE ai_ops;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_AGENT_USER TO ROLE sales_team;
```

#### Snowflake Intelligence (CoWork)
- Account-level object `SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT` (only one per account). Created with `CREATE SNOWFLAKE INTELLIGENCE ON ACCOUNT` (ACCOUNTADMIN has it by default).
- `USAGE` on the object → see the list of agents; `MODIFY` → add/remove agents, settings.
- The user needs USAGE on the agent (+ DB, schema) and privileges on its tools (Search USAGE, SELECT on tables, READ on the stage for citations, USAGE on the semantic view, custom tool).
- Visibility: object exists → you see only the added agents; object missing/empty → all agents you have access to.
- Older model: schema `SNOWFLAKE_INTELLIGENCE.AGENTS` (deprecated).
- Users can be restricted to Intelligence only: `ALTER USER u SET ALLOWED_INTERFACES = (SNOWFLAKE_INTELLIGENCE);`

```sql
GRANT CREATE SNOWFLAKE INTELLIGENCE ON ACCOUNT TO ROLE ai_admin;
CREATE SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT;
GRANT USAGE ON SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT TO ROLE PUBLIC;
ALTER SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT ADD AGENT ai.agents.sales_agent;
```

#### Fine-tuning
- `CREATE MODEL` (or OWNERSHIP) on the schema, USAGE on the DB with training data, CORTEX_USER to call FINETUNE. Other roles need USAGE on the model.
- Opt-out: `REVOKE CREATE MODEL ON SCHEMA s FROM ROLE r;`
- Deprecation of Cortex Fine-tuning planned for Q1 2027 (replaced by Cortex Training).

#### Model Registry (custom models) served from SPCS
- Deploying a registered model as an online inference service (`create_service(...)`) needs `USAGE` or `OWNERSHIP` on the compute pool, OWNER or `READ` on the model, and `BIND SERVICE ENDPOINT` on the account to create a public endpoint (`ingress_enabled=True`).
- Calling it from outside Snowflake: `SHOW ENDPOINTS` → `ingress_url` (`<unique-service-id>-<account-id>.snowflakecomputing.app`), HTTPS request with e.g. a PAT (`Authorization: Snowflake Token="<pat>"`). By default only the service owner can call the endpoint; other roles need the service role `ALL_ENDPOINTS_USAGE`.

### 3.2.4 Minimum privileges table

| Feature | Database role | Account priv. | Object privileges |
|---|---|---|---|
| AI_COMPLETE and scalar AI functions | CORTEX_USER or AI_FUNCTIONS_USER | USE AI FUNCTIONS (or USE AI FUNCTION X) | warehouse USAGE, SELECT on data, model access |
| AI_AGG, AI_SUMMARIZE_AGG | CORTEX_USER (AI_FUNCTIONS_USER is not enough) – or just USE AI FUNCTIONS | USE AI FUNCTIONS | — |
| AI_EMBED | CORTEX_USER or CORTEX_EMBED_USER | USE AI FUNCTIONS | — |
| Create Cortex Search | CORTEX_USER or CORTEX_EMBED_USER | — | CREATE CORTEX SEARCH SERVICE (schema), SELECT on source, USAGE warehouse |
| Query Cortex Search | — *(not stated in docs)* | — | USAGE on service + DB + schema |
| Cortex Analyst | CORTEX_USER or CORTEX_ANALYST_USER | ENABLE_CORTEX_ANALYST = TRUE | SELECT on semantic view + tables / READ on stage |
| Create an agent | CORTEX_USER or CORTEX_AGENT_USER | — | CREATE AGENT (schema) |
| Call an agent | CORTEX_USER or CORTEX_AGENT_USER | — | USAGE on agent + DB + schema + tools + warehouse |
| Snowflake Intelligence | CORTEX_USER or CORTEX_AGENT_USER | (CREATE SNOWFLAKE INTELLIGENCE for the admin) | USAGE on the SI object + agent |
| Fine-tuning | CORTEX_USER | — | CREATE MODEL on schema, USAGE on DB |
| Model Registry service (SPCS) | — | BIND SERVICE ENDPOINT (public endpoint) | USAGE/OWNERSHIP compute pool, OWNER/READ model; callers: service role ALL_ENDPOINTS_USAGE |
| AI Observability (TruLens) | CORTEX_USER | EXECUTE TASK, USE AI FUNCTIONS | CREATE EXTERNAL AGENT, CREATE TASK (schema), USAGE on External Agent |
| Copilot | COPILOT_USER | — | — |

---

## 3.3 Costs – management, monitoring, optimization

### 3.3.1 How each service is billed (cheat sheet)

| Service | Billing unit | What else you pay | Usage view |
|---|---|---|---|
| **Cortex Agents** | **orchestration tokens** (planning, tool selection, response generation) | **plus every tool it calls**: Cortex Analyst (tokens inside an agent), Cortex Search (index size × time serving), **warehouse** for SQL execution and custom tools, AI functions called by analytical search; web search, code execution, MCP connectors and skills can add cost | `CORTEX_AGENT_USAGE_HISTORY` (TOKEN_CREDITS, CREDITS_GRANULAR, METADATA: ai_functions_credits, sql_query_credits) |
| **Cortex Analyst** (direct / REST) | **per message** – only successful (HTTP 200) responses | warehouse for the generated SQL. Inside an agent: billed per token | `CORTEX_ANALYST_USAGE_HISTORY` |
| **Cortex Search** | **serving**: credits per GB/month of uncompressed indexed data while the service is serving (even with zero queries) | **embedding tokens** for new/changed rows; **warehouse** for refreshes (nothing if no changes); storage; cloud services | `CORTEX_SEARCH_DAILY_USAGE_HISTORY`, `CORTEX_SEARCH_SERVING_USAGE_HISTORY` |
| **AI functions** (AI_COMPLETE, AI_CLASSIFY, AI_FILTER, AI_AGG, AI_TRANSLATE, AI_SENTIMENT, AI_REDACT…) | **input + output tokens** (credits per 1M tokens, per model); embeddings (AI_EMBED, AI_SIMILARITY) **input only**; AI_TRANSCRIBE 50 tokens/second of audio | **warehouse** always on top; Cortex Guard input tokens if `guardrails: TRUE` | `CORTEX_AI_FUNCTIONS_USAGE_HISTORY` |
| **Document processing** | **AI_PARSE_DOCUMENT: per page**; **AI_EXTRACT: tokens** (one document page = 970 input tokens; `responseFormat` counts as input) | warehouse | `CORTEX_AI_FUNCTIONS_USAGE_HISTORY` (formerly `CORTEX_DOCUMENT_PROCESSING_USAGE_HISTORY`) |
| **Model Registry** (custom models) | standard consumption: **storage** of model artifacts/metadata, **warehouse compute** for creating models/versions and for warehouse-based inference (model methods in SQL/Python), serverless ops on model objects, copying files between stages | if served from SPCS: **compute pool** credits for the inference service, **including image build time** (optional cheaper `image_build_compute_pool`) | `MODEL_SERVING_USAGE_HISTORY` (attribution of warehouse + SPCS usage to models; the actual charge is on the compute pool) |
| **SPCS** (model serving, custom LLMs) | **compute pool** credits by instance family × time; billed in IDLE, ACTIVE, STOPPING, RESIZING – not STARTING or SUSPENDED | storage (image repository, stages), data transfer | `SNOWPARK_CONTAINER_SERVICES_HISTORY` |
| **Fine-tuning** | **trained tokens = input tokens × number of epochs** | inference of the fine-tuned model per tokens; model storage | `CORTEX_FINE_TUNING_USAGE_HISTORY` |

#### Full billing detail

| Service | What is billed | Watch out |
|---|---|---|
| Text-generating AI functions (AI_COMPLETE, AI_CLASSIFY, AI_FILTER, AI_AGG, AI_SUMMARIZE_AGG, AI_TRANSLATE, SUMMARIZE…) | **input + output tokens** (credits / 1M tokens by model) | functions add their own prompt → more tokens billed than your text; AI_CLASSIFY labels/descriptions/examples are input **for every row** |
| AI_EMBED, AI_SIMILARITY, EMBED_TEXT_* | **input tokens only** | |
| Cortex Guard | compute based on **input tokens** processed (= AI_COMPLETE output), on top of AI_COMPLETE | |
| AI_PARSE_DOCUMENT | **per page** | |
| AI_EXTRACT | input + output; `responseFormat` is input; a document page = 970 input tokens | |
| AI_REDACT | input + output | |
| AI_TRANSCRIBE / audio | 50 tokens / second | |
| AI_COUNT_TOKENS | only the function's compute, no token charges | |
| Warehouse | **always on top** – the query runs in a warehouse | recommendation: **no larger than MEDIUM**, larger won't be faster |
| Cortex Search | (1) **serving** credits per **GB/month of uncompressed indexed data** while the service is serving; (2) **embedding tokens** on insert/update; (3) **warehouse** for refresh (nothing when no changes); (4) storage; (5) cloud services (above the 10 % rule) | SUSPEND SERVING / AUTO_SUSPEND, longer TARGET_LAG |
| Cortex Analyst | **per message** (only successful HTTP 200) | tokens matter only when called via Agents; SQL in the warehouse on top |
| Cortex Agents | **orchestration tokens** + tool costs (Analyst, Search, warehouse for SQL/custom tools, web search…) | orchestration budget on the agent |
| Fine-tuning | trained tokens = **input tokens × number of epochs**; inference of the fine-tuned model per tokens; storage | |
| Provisioned Throughput | reserved **PTUs** for **1 month**, you pay regardless of usage | view CORTEX_PROVISIONED_THROUGHPUT_USAGE_HISTORY (PTU_COUNT, PTU_CREDITS) |
| Model Registry | storage + warehouse compute (create, inference) + serverless ops; SPCS compute pool for services incl. image build | MODEL_SERVING_USAGE_HISTORY |
| SPCS (custom models) | **compute pool** credits (by instance family and run time) + storage + egress | suspend compute pool / AUTO_SUSPEND_SECS |
| REST API | tokens by model | granularity in CORTEX_REST_API_USAGE_HISTORY |
| Cross-region | billed in the requesting region, no egress | |

Search estimate (from docs): serving 6.3 credits / GB / month; 10 M rows × 768 dims → approx. 256.5 credits/month. Embedding: 10 M rows × 500 tokens × 0.05 credits / 1M = approx. 250 credits for the initial refresh.

### 3.3.2 ACCOUNT_USAGE views

| View | What | Note |
|---|---|---|
| `METERING_HISTORY` / `METERING_DAILY_HISTORY` | summary by `SERVICE_TYPE` (`AI_SERVICES`, newly also `AI_FUNCTIONS`, `CORTEX_AGENTS`, `CORTEX_CODE_CLI`, `CORTEX_CODE_SNOWSIGHT`, `SNOWPARK_CONTAINER_SERVICES`) | latency up to **180 min** |
| `CORTEX_AI_FUNCTIONS_USAGE_HISTORY` | **main** view for AI functions (since 5 Jan 2026): START_TIME, END_TIME, FUNCTION_NAME, MODEL_NAME, QUERY_ID, WAREHOUSE_ID, ROLE_NAMES, QUERY_TAG, USER_ID, METRICS (input/output tokens or pages), CREDITS (excluding warehouse), IS_COMPLETED | hourly windows, updated ~2 min, SLA 5 min, 365 days |
| `CORTEX_AISQL_USAGE_HISTORY` | AI functions (except AI_EXTRACT) since 21 Nov 2025 | deprecation 15 Jan 2027 |
| `CORTEX_FUNCTIONS_USAGE_HISTORY` | hourly aggregates per function + model (FUNCTION_NAME, MODEL_NAME, TOKENS, TOKEN_CREDITS, WAREHOUSE_ID) | data ends 21 Nov 2025, deprecated; **previously the main view** |
| `CORTEX_FUNCTIONS_QUERY_USAGE_HISTORY` | per QUERY_ID (+ model) | same; multiple models in one query → multiple rows |
| `CORTEX_SEARCH_DAILY_USAGE_HISTORY` | USAGE_DATE, DATABASE/SCHEMA/SERVICE_NAME, SERVICE_ID, CONSUMPTION_TYPE (`SERVING`, `EMBED_TEXT_TOKENS`, `BATCH`), CREDITS, MODEL_NAME, TOKENS | daily; warehouse refresh is **not** here |
| `CORTEX_SEARCH_SERVING_USAGE_HISTORY` | hourly serving credits per service | |
| `CORTEX_ANALYST_USAGE_HISTORY` | START_TIME, END_TIME, REQUEST_COUNT, CREDITS, USERNAME | hourly aggregates |
| `CORTEX_AGENT_USAGE_HISTORY` | USER_ID/NAME, USER_TAGS, REQUEST_ID, PARENT_REQUEST_ID, AGENT_*, AGENT_TAGS, TOKEN_CREDITS, TOKENS, TOKENS_GRANULAR, CREDITS_GRANULAR, METADATA (role, interface, ai_functions_credits, sql_query_credits, inference_region) | latency up to 1 h, sql credits up to 8 h |
| `SNOWFLAKE_INTELLIGENCE_USAGE_HISTORY` / `SNOWFLAKE_COWORK_USAGE_HISTORY` | Intelligence/CoWork | |
| `CORTEX_REST_API_USAGE_HISTORY` | START/END_TIME, REQUEST_ID, MODEL_NAME, TOKENS, TOKENS_GRANULAR, USER_ID, INFERENCE_REGION | 365 days |
| `CORTEX_PROVISIONED_THROUGHPUT_USAGE_HISTORY` | PTU_COUNT, PTU_CREDITS, interval | |
| `CORTEX_DOCUMENT_PROCESSING_USAGE_HISTORY` | AI_PARSE_DOCUMENT / AI_EXTRACT (pages, credits) | now in CORTEX_AI_FUNCTIONS_USAGE_HISTORY, deprecated |
| `CORTEX_FINE_TUNING_USAGE_HISTORY` | training jobs (tokens, credits) | |
| `CORTEX_AI_GUARDRAILS_USAGE_HISTORY` | AI Guardrails scans | since 4/2026 |
| `MODEL_SERVING_USAGE_HISTORY` | estimated credits attributed to models (warehouse + SPCS) | attribution, not a standalone charge |

Double counting: Search embeddings are in `CORTEX_SEARCH_*` **and** in `CORTEX_AI_FUNCTIONS_USAGE_HISTORY` → subtract them when summing.

```sql
-- 1) How much AI costs us in total per day (summary)
SELECT usage_date, service_type, SUM(credits_used) AS credits
FROM SNOWFLAKE.ACCOUNT_USAGE.METERING_DAILY_HISTORY
WHERE service_type IN ('AI_SERVICES','AI_FUNCTIONS','CORTEX_AGENTS')
  AND usage_date >= DATEADD('day', -30, CURRENT_DATE())
GROUP BY 1,2 ORDER BY 1 DESC;

-- 2) AI functions: top users and models, tokens from METRICS
WITH calls AS (
  SELECT h.*,
         (SELECT SUM(m.value:value::NUMBER)
            FROM TABLE(FLATTEN(input => h.metrics)) m
           WHERE m.value:key:unit::STRING = 'tokens') AS tokens
  FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_AI_FUNCTIONS_USAGE_HISTORY h
  WHERE h.start_time >= DATEADD('day', -30, CURRENT_TIMESTAMP())
)
SELECT u.name AS user_name, c.function_name, c.model_name,
       SUM(c.credits) AS credits, SUM(c.tokens) AS tokens
FROM calls c
LEFT JOIN SNOWFLAKE.ACCOUNT_USAGE.USERS u ON u.user_id = c.user_id
GROUP BY 1,2,3 ORDER BY credits DESC;
```
*METRICS is an array `[{"key":{"metric":"input","unit":"tokens"},"value":17}, ...]`; for AI_PARSE_DOCUMENT `unit = "pages"`. If the correlated subquery with FLATTEN fails, do the FLATTEN in a separate CTE and sum credits separately (FLATTEN multiplies rows). USER_ID is VARCHAR in the view and NUMBER in USERS – cast if needed.*

```sql
-- 3) Total cost of a query = AI credits + warehouse (via QUERY_ID)
SELECT h.query_id, SUM(h.credits) AS ai_credits,
       MAX(q.credits_attributed_compute) AS wh_credits
FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_AI_FUNCTIONS_USAGE_HISTORY h
JOIN SNOWFLAKE.ACCOUNT_USAGE.QUERY_ATTRIBUTION_HISTORY q ON q.query_id = h.query_id
GROUP BY 1 ORDER BY ai_credits DESC LIMIT 20;

-- 4) Attribution via QUERY_TAG (set it in the pipeline)
ALTER SESSION SET QUERY_TAG = 'team=marketing;pipeline=reviews';
SELECT query_tag, SUM(credits) FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_AI_FUNCTIONS_USAGE_HISTORY
GROUP BY 1;

-- 5) Cortex Search by consumption type
SELECT service_name, consumption_type, SUM(credits) AS credits
FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_SEARCH_DAILY_USAGE_HISTORY
WHERE usage_date >= DATEADD('day', -30, CURRENT_DATE())
GROUP BY 1,2 ORDER BY 3 DESC;

-- 6) Analyst per user
SELECT username, SUM(request_count) msgs, SUM(credits) credits
FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_ANALYST_USAGE_HISTORY
GROUP BY 1 ORDER BY credits DESC;

-- 7) Agents by agent tag
SELECT agent_name, t.value:tag_value::STRING AS cost_center, SUM(token_credits) credits
FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_AGENT_USAGE_HISTORY,
     LATERAL FLATTEN(input => agent_tags, OUTER => TRUE) t
GROUP BY 1,2;
```
*(Key `tag_value` in AGENT_TAGS – structure "level, database, schema, name, value"; exact key name unverified.)*

### 3.3.3 Cost control

| Tool | Covers AI? | Note |
|---|---|---|
| **Resource monitor** | **NO** | warehouses only; "You can't use a resource monitor to track spending associated with serverless features and AI services." |
| **Budget** (account / custom) | yes | monthly limit, notifications, custom actions (procedure, e.g. REVOKE ROLE); evaluation up to 8 h (low latency ~2 h) |
| **Resource budget** (tag on an object) | Agents, CoWork, Search | tag-based attribution |
| **Shared resource budget** | AI functions, Agents, CoCo, CoWork, AI Gateway | tagged users → teams / cost centers |
| **Per-user quota** | AI FUNCTION, CORTEX AGENT, SNOWFLAKE COWORK, SNOWFLAKE COCO, AI GATEWAY (+ WAREHOUSE) | object `SNOWFLAKE.CORE.QUOTA`, daily/weekly/monthly limit, **BLOCK** within minutes, limits per user (not pooled); does not support Analyst and Fine-tuning |
| Agent orchestration budget | Agents | token/time limit of a single run |
| `ENABLE_CORTEX_ANALYST = FALSE` | Analyst | disabling |
| Alerts on usage views | yes | e.g. Slack notifications |

```sql
-- Resource budget for an agent via a tag
CREATE TAG cost_mgmt_db.tags.cost_center ALLOWED_VALUES 'org-level';
ALTER AGENT my_agent SET TAG cost_mgmt_db.tags.cost_center = 'org-level';
CREATE SNOWFLAKE.CORE.BUDGET my_budget();
CALL my_budget!SET_SPENDING_LIMIT(10000);
CALL my_budget!SET_RESOURCE_TAGS(
  [[(SELECT SYSTEM$REFERENCE('TAG','cost_mgmt_db.tags.cost_center','SESSION','applybudget')), 'org-level']],
  'UNION');
CALL my_budget!SET_NOTIFICATION_THRESHOLD(80);

-- Tag on a Search service
ALTER CORTEX SEARCH SERVICE kb.docs.manuals_search SET TAG cost_mgmt_db.tags.cost_center = 'support';

-- Per-user quota (created by a role with SNOWFLAKE.QUOTA_CREATOR + CREATE SNOWFLAKE.CORE.QUOTA on the schema)
CALL my_quota!ADD_SHARED_RESOURCE('AI FUNCTION');
CALL my_quota!ADD_SHARED_RESOURCE('CORTEX AGENT', (SELECT SYSTEM$REFERENCE('CORTEX AGENT','myagent')));
```
*I did not find the full syntax of `CREATE SNOWFLAKE.CORE.QUOTA` and setting the limit in the docs (page "Create a quota") – unverified.*

Before vs. today: previously a "per-user limit" was only a sample pattern (an hourly task that revokes a role when the limit is exceeded, a monthly task that grants it back; required revoking CORTEX_USER from PUBLIC). Per-user quotas as an object are newer.

### 3.3.4 Optimization

- **Smaller model** if sufficient (llama3.1-8b / mistral-7b vs. large models) – credits/1M tokens differ by orders of magnitude.
- **Shorter prompts**, no unnecessary context; for AI_CLASSIFY few categories and short descriptions (billed for every row).
- Limit output with `max_tokens`.
- **AI_COUNT_TOKENS** to estimate input tokens before a large batch run (does not estimate output).
- Task-specific functions (AI_SENTIMENT, AI_CLASSIFY) instead of generic AI_COMPLETE.
- **Warehouse ≤ MEDIUM** – larger won't be faster, only more expensive. For Search refresh a dedicated warehouse (MEDIUM is usually enough, no gain above LARGE).
- Process only new rows (**streams + tasks**), don't repeat duplicate calls (store the result in a table).
- Search: longer `TARGET_LAG`, `SUSPEND INDEXING` when there are no changes, `SUSPEND SERVING` / `AUTO_SUSPEND` (min. 1800 s) when idle, smaller embedding model / fewer indexed columns, smaller index (only needed columns).
- SPCS: `AUTO_SUSPEND_SECS`, `MIN_NODES`/`MAX_NODES`, suspend the compute pool; for model serving suspend the service/pool when not used, build images on a cheaper `image_build_compute_pool`, use batch jobs (`run_batch`) that wind down compute after finishing.
- Provisioned Throughput only for stable high load (you pay for unused capacity too).

```sql
SELECT AI_COUNT_TOKENS('ai_complete', 'llama3.1-70b', review_text) AS tokens FROM reviews LIMIT 10;
SELECT SUM(AI_COUNT_TOKENS('ai_sentiment', review_text)) FROM reviews;
ALTER CORTEX SEARCH SERVICE kb.docs.manuals_search SET TARGET_LAG = '1 day';
ALTER CORTEX SEARCH SERVICE kb.docs.manuals_search SUSPEND SERVING;
ALTER CORTEX SEARCH SERVICE kb.docs.manuals_search SET AUTO_SUSPEND = 3600;
ALTER COMPUTE POOL my_pool SUSPEND;
```
*(Exact argument form of AI_COUNT_TOKENS – `(function_name, [model], text)` – check in the reference; here per 02a.)*

---

## 3.4 AI Observability

### 3.4.1 What it is
A set of features for monitoring, evaluating and tracing AI applications:
- **Tracing**: records inputs, outputs, intermediate steps (spans), latency, tokens/cost.
- **Evaluations**: batch evaluation on a dataset using **LLM-as-a-judge**.
- **Comparisons**: compare runs (e.g. two prompts / models / app versions) over the **same dataset** in Snowsight: *AI & ML » Evaluations* → select runs → **Compare**.
- **Logging** to the event table `SNOWFLAKE.LOCAL.AI_OBSERVABILITY_EVENTS`.

What logs where:
| Source | Traces | Usage |
|---|---|---|
| Cortex Agents, CoWork | automatically to `AI_OBSERVABILITY_EVENTS` (threads, turns, spans; Snowsight Observability tab) | CORTEX_AGENT_USAGE_HISTORY |
| Cortex Search | only with `REQUEST_LOGGING = TRUE`; reading requires `MONITOR` | CORTEX_SEARCH_* |
| Cortex Analyst directly | `SNOWFLAKE.LOCAL.CORTEX_ANALYST_REQUESTS_RAW` | CORTEX_ANALYST_USAGE_HISTORY |
| AI functions (AI_COMPLETE…) | **no traces** | CORTEX_AI_FUNCTIONS_USAGE_HISTORY |
| REST API | no traces | CORTEX_REST_API_USAGE_HISTORY |
| Custom app (TruLens) | External Agent → `AI_OBSERVABILITY_EVENTS` | AI_COMPLETE judge = AI function |

Do cost reporting from ACCOUNT_USAGE, not from the event table (trace delivery is best effort).

### 3.4.2 TruLens: instrumentation and registration

Packages: `trulens-core`, `trulens-connectors-snowflake`, `trulens-providers-cortex` (≥ 2.1.2). A Python application, registered as an **External Agent** object (metadata only; traces and scores in the event table).

Span types (`SpanAttributes.SpanType`):
- `RECORD_ROOT` – input/output of the whole application: `RECORD_ROOT.INPUT`, `RECORD_ROOT.OUTPUT`, `RECORD_ROOT.GROUND_TRUTH_OUTPUT`
- `RETRIEVAL` – retriever: `RETRIEVAL.QUERY_TEXT`, `RETRIEVAL.RETRIEVED_CONTEXTS`
- `GENERATION` – LLM call (no mappable attributes)

```python
import os
os.environ["TRULENS_OTEL_TRACING"] = "1"   # (per the tutorial; unverified in this session)

from snowflake.snowpark import Session
from trulens.core.otel.instrument import instrument
from trulens.otel.semconv.trace import SpanAttributes
from trulens.connectors.snowflake import SnowflakeConnector
from trulens.apps.app import TruApp
from trulens.core.run import RunConfig

session = Session.builder.configs(conn_params).create()

class RAG:
    @instrument(span_type=SpanAttributes.SpanType.RETRIEVAL,
                attributes={SpanAttributes.RETRIEVAL.QUERY_TEXT: "query",
                            SpanAttributes.RETRIEVAL.RETRIEVED_CONTEXTS: "return"})
    def retrieve_context(self, query: str) -> list:
        ...  # Cortex Search

    @instrument(span_type=SpanAttributes.SpanType.GENERATION)
    def generate_completion(self, query: str, context: list) -> str:
        ...  # AI_COMPLETE

    @instrument(span_type=SpanAttributes.SpanType.RECORD_ROOT,
                attributes={SpanAttributes.RECORD_ROOT.INPUT: "query",
                            SpanAttributes.RECORD_ROOT.OUTPUT: "return"})
    def query(self, query: str) -> str:
        ctx = self.retrieve_context(query)
        return self.generate_completion(query, ctx)

connector = SnowflakeConnector(snowpark_session=session)
tru_app = TruApp(RAG(), app_name="support_rag", app_version="v1_mistral",
                 connector=connector)   # creates an External Agent

run = tru_app.add_run(run_config=RunConfig(
    run_name="run_2026_12_17",
    dataset_name="golden_questions",
    source_type="TABLE",                 # or "DATAFRAME"
    dataset_spec={"RECORD_ROOT.INPUT": "QUESTION",
                  "RECORD_ROOT.GROUND_TRUTH_OUTPUT": "EXPECTED_ANSWER"},
    llm_judge_name="mistral-large2"))    # default llama3.1-70b

run.start()                              # blocks until invocation completes
run.get_status()                         # INVOCATION_COMPLETED / _PARTIALLY_COMPLETED
run.compute_metrics(metrics=["context_relevance", "groundedness",
                             "answer_relevance", "correctness", "coherence"])
```

### 3.4.3 Metrics (LLM-as-a-judge, score 0–1)

| Metric | Question | Inputs | Ground truth? |
|---|---|---|---|
| **Context relevance** | Is the retrieved context relevant to the query? (retriever quality) | RETRIEVAL.QUERY_TEXT, RETRIEVED_CONTEXTS | no |
| **Groundedness** | Is the answer supported by the context? (hallucination) | RETRIEVED_CONTEXTS, RECORD_ROOT.OUTPUT | no |
| **Answer relevance** | Does the answer address the question? | RECORD_ROOT.INPUT, OUTPUT | no |
| **Correctness** | Does it match the expected answer? | INPUT, GROUND_TRUTH_OUTPUT, OUTPUT | **yes** |
| **Coherence** | Is the answer logically consistent? | OUTPUT | no |
| Cost, latency | AI_COMPLETE tokens, span times | — | — |

Rules: `compute_metrics` is asynchronous; a metric cannot be recomputed for the same run. Default judge `llama3.1-70b`. `run.delete()` deletes only metadata, traces remain.

RAG triad = context relevance + groundedness + answer relevance.

### 3.4.4 AI Observability privileges
- `SNOWFLAKE.CORTEX_USER` database role
- `CREATE EXTERNAL AGENT` on the schema (app registration)
- `USAGE` on the External Agent (create and execute runs)
- `CREATE TASK` on the schema + `EXECUTE TASK` (account)
- `USE AI FUNCTIONS` (or `USE AI FUNCTION AI_COMPLETE`) – to compute metrics (PUBLIC by default)
- `OWNERSHIP` on the External Agent – modify/drop
- `READ UNREDACTED AI OBSERVABILITY EVENTS TABLE` – full MCP tool inputs/outputs
- `MONITOR` on an External Agent **does not apply** (it applies to Search services and agents)
- Application role `AI_OBSERVABILITY_EVENTS_LOOKUP` *(unverified: not found in the current reference; older preview docs listed it for reading the event table)*.

Reading data: table functions `GET_AI_OBSERVABILITY_EVENTS` (for `CORTEX AGENT`, `EXTERNAL AGENT`, `CORTEX SEARCH SERVICE`), `GET_AI_OBSERVABILITY_LOGS` (run logs).

Limits: calls through the Snowflake-managed MCP server are not written to the event table; ingested data cannot be modified; External Agent names share a namespace with models in the schema.

### 3.4.5 Monitoring agents in Snowsight
- *AI & ML » Agents » <agent> » Monitoring / Observability*: threads, turns, trace of each step (planning, tool calls, SQL, responses), tokens, latency, user feedback. Requires `MONITOR` on the agent.
- Evaluations tab: batch evaluation of agents on a dataset.

---

## Checklist and common traps

- [ ] `CORTEX_USER` is **granted to PUBLIC by default**; `CORTEX_ANALYST_USER`, `CORTEX_AGENT_USER`, `CORTEX_EMBED_USER`, `AI_FUNCTIONS_USER` **are not**. `COPILOT_USER` is in PUBLIC.
- [ ] Database roles **cannot be granted to a user** – only to a role. Syntax `GRANT DATABASE ROLE SNOWFLAKE.X TO ROLE r` / `REVOKE DATABASE ROLE SNOWFLAKE.X FROM ROLE PUBLIC`.
- [ ] Revoking from PUBLIC is not enough when the role is granted elsewhere; it does not stop ACCOUNTADMIN.
- [ ] `CORTEX_MODELS_ALLOWLIST`: `'All'` / `'None'` / lowercase list; ACCOUNTADMIN only, account only.
- [ ] Allowlist **OR** RBAC → `'None'` + model role = allowed.
- [ ] Bootstrap `CORTEX-MODEL-ROLE-ALL` via `SNOWFLAKE.PUBLIC` – remove it with the procedure `SNOWFLAKE.LOCAL.REVOKE_FROM_PUBLIC_APPLICATION_ROLE`.
- [ ] ACCOUNTADMIN always has all models; secondary roles count.
- [ ] Cross-region: ACCOUNTADMIN only (not ORGADMIN), account only; data is not persisted; billed in the requesting region; no egress; latency; `DISABLED` = local models only.
- [ ] Cortex Guard = `guardrails: TRUE`, Llama Guard 3, filters the **output**, bills input tokens on top. Don't confuse with Cortex AI Guardrails (prompt injection, AI_SETTINGS).
- [ ] AI_REDACT categories, `mode => 'detect'`, 4,096-token limit → chunk.
- [ ] REST API: JWT (max 1 h), OAuth, PAT (network policy!), header `X-Snowflake-Authorization-Token-Type`.
- [ ] Search = **owner's rights** → whoever has USAGE sees everything indexed. Agent tools = **caller's** roles.
- [ ] Querying Search = USAGE on service + DB + schema. Creating = CREATE CORTEX SEARCH SERVICE + SELECT + warehouse USAGE + CORTEX_USER/EMBED_USER.
- [ ] Agent: CREATE AGENT (schema), USAGE (agent), MONITOR (trace), MODIFY.
- [ ] Intelligence: `CREATE SNOWFLAKE INTELLIGENCE ON ACCOUNT`, object `SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT`, `ADD AGENT`.
- [ ] Resource monitors **do not cover AI** → budgets / quotas.
- [ ] Warehouse for AI functions ≤ MEDIUM; larger won't be faster.
- [ ] Search pays for serving even without queries (while serving) → SUSPEND SERVING / AUTO_SUSPEND.
- [ ] Analyst per **message** (HTTP 200), not per token (except when called via Agents).
- [ ] Embed functions = input tokens only; generative = input + output; PARSE_DOCUMENT = per page.
- [ ] Fine-tuning = input tokens × epochs.
- [ ] METERING_DAILY_HISTORY `SERVICE_TYPE = 'AI_SERVICES'`; latency up to 3 h.
- [ ] Usage views: AI functions → CORTEX_AI_FUNCTIONS_USAGE_HISTORY (today), CORTEX_FUNCTIONS_USAGE_HISTORY / _QUERY_ (older); REST API granularity only in CORTEX_REST_API_USAGE_HISTORY.
- [ ] TruLens: RECORD_ROOT / RETRIEVAL / GENERATION; correctness is the only one needing ground truth; default judge llama3.1-70b; event table `SNOWFLAKE.LOCAL.AI_OBSERVABILITY_EVENTS`; CREATE EXTERNAL AGENT.

### Contradictions and ambiguities in the docs
1. **Cortex Analyst default**: the opt-out page says "Cortex Analyst is opt-in and not accessible to users by default", but `ENABLE_CORTEX_ANALYST` defaults to TRUE and CORTEX_USER (in PUBLIC) covers Analyst. Disabling = `ENABLE_CORTEX_ANALYST = FALSE`.
2. **Default CORTEX_ENABLED_CROSS_REGION** changed in 2026 (older materials: `DISABLED`).
3. **Gov regions** – older materials "cross-region not supported", today's docs `AWS_US` with FIPS.
4. **Agents and Analyst pricing**: the Agents page says "Cortex Analyst is charged per token", the Analyst page says "per message, tokens only via Agents" – consistent reading: standalone per message, inside an agent per token.
5. Search warehouse: CREATE reference "no larger than MEDIUM", cost page "no gain above LARGE, MEDIUM is often enough".
6. Model Registry costs: the registry overview lists storage, stage copies, serverless ops and warehouse compute but not SPCS; compute pool / image build costs are documented on the SPCS model serving pages.

## Links
- Model access control: https://docs.snowflake.com/en/user-guide/snowflake-cortex/governance-and-availability/model-access-control
- AI function privileges: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql-privileges-and-access
- Opt-out: https://docs.snowflake.com/en/user-guide/snowflake-cortex/opting-out
- Cross-region: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cross-region-inference
- AI_COMPLETE (guardrails): https://docs.snowflake.com/en/sql-reference/functions/ai_complete-single-string
- Cortex AI Guardrails: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-ai-guardrails
- AI_REDACT: https://docs.snowflake.com/en/sql-reference/functions/ai_redact
- REST API auth: https://docs.snowflake.com/en/developer-guide/snowflake-rest-api/authentication
- PAT: https://docs.snowflake.com/en/user-guide/programmatic-access-tokens
- Agents (incl. cost): https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents
- Agents access: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-setup
- Intelligence access: https://docs.snowflake.com/en/user-guide/snowflake-cortex/snowflake-intelligence/deploy-agents
- Analyst: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst
- Search query/owner's rights: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-search/query-cortex-search-service
- CREATE / ALTER CORTEX SEARCH: https://docs.snowflake.com/en/sql-reference/sql/create-cortex-search , https://docs.snowflake.com/en/sql-reference/sql/alter-cortex-search
- Search costs: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-search/cortex-search-costs
- AI functions cost: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql-cost
- AI cost governance: https://docs.snowflake.com/en/user-guide/snowflake-cortex/governance-and-availability/ai-cost-management-and-governance
- Per-user quotas: https://docs.snowflake.com/en/user-guide/budgets/per-user-quotas
- Agent resource budgets: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-resource-budgets
- Resource monitors: https://docs.snowflake.com/en/user-guide/resource-monitors
- Views: https://docs.snowflake.com/en/sql-reference/account-usage/cortex_ai_functions_usage_history , .../cortex_agent_usage_history , .../cortex_search_daily_usage_history , .../cortex_analyst_usage_history , .../cortex_rest_api_usage_history , .../metering_daily_history , .../model_serving_usage_history
- Model Registry overview (costs): https://docs.snowflake.com/en/developer-guide/snowflake-ml/model-registry/overview
- Model serving on SPCS (REST, ingress, image build): https://docs.snowflake.com/en/developer-guide/snowflake-ml/model-registry/container
- SPCS costs: https://docs.snowflake.com/en/developer-guide/snowpark-container-services/accounts-orgs-usage-views
- Fine-tuning: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-finetuning
- AI Observability: https://docs.snowflake.com/en/user-guide/snowflake-cortex/ai-observability , https://docs.snowflake.com/en/user-guide/snowflake-cortex/ai-observability/reference , https://docs.snowflake.com/en/user-guide/snowflake-cortex/ai-observability/evaluate-applications-trulens
