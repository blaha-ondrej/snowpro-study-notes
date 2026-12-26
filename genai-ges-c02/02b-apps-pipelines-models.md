# 2.3–2.5 Chat Apps, AI Pipelines and Third-party Models (GES-C02)

> Domain 2.0 (38 %), second half. Covers objectives **2.3 Build or interact with interfaces to chat with data**, **2.4 Apply Cortex functions in data pipelines**, **2.5 Run third-party models in Snowflake**.
> Verified against docs.snowflake.com as of 17 Dec 2026. Anything that could not be verified is marked **(unverified)**.
> Related material: product overview `01-overview.md`, AI function reference `02a-ai-functions.md`, RBAC/cost/observability `03-governance.md`, AI_PARSE_DOCUMENT/AI_EXTRACT in depth `04-document-processing.md`.

---

## Contents

1. [2.3 Interfaces for chatting with data](#23-interfaces-for-chatting-with-data)
   - 1.1 Interface map – what to choose when
   - 1.2 Privileges for chat apps
   - 1.3 Multi-turn chat and the messages array
   - 1.4 Cortex from Streamlit in Snowflake (Complete, Search, Analyst)
   - 1.5 Cortex Agents (CREATE AGENT, agent:run, threads, DATA_AGENT_RUN)
   - 1.6 Snowflake Intelligence / Snowflake CoWork
2. [2.4 Cortex functions in data pipelines](#24-cortex-functions-in-data-pipelines)
3. [2.5 Third-party models: SPCS and Model Registry](#25-third-party-models-spcs-and-model-registry)
4. [Checklist and common traps](#checklist-and-common-traps)
5. [Documentation links](#documentation-links)

---

# 2.3 Interfaces for chatting with data

## 1.1 Interface map – what to choose when

| Customer need | Solution | Why |
|---|---|---|
| Business users want "ChatGPT over company data" without building a UI | **Snowflake Intelligence** (now **Snowflake CoWork**) + Cortex Agent | Ready-made UI at ai.snowflake.com, the agent combines Analyst + Search, user's RBAC applies |
| Internal app with a custom UI inside Snowflake | **Streamlit in Snowflake (SiS)** + `snowflake.cortex` / Cortex Search Python API / Cortex Analyst REST | Runs in Snowflake, auth via the session, no tokens |
| External app (web, Slack, Teams) | **REST API**: `agent:run`, Cortex Analyst `/message`, Cortex Search `:query` | Auth via PAT / key-pair JWT / OAuth |
| Only text-to-SQL over structured data | **Cortex Analyst** (semantic view) | Precise SQL, verified queries |
| Only questions over documents (RAG) | **Cortex Search** + AI_COMPLETE | Hybrid (vector + keyword) search |
| Structured + unstructured data + custom actions | **Cortex Agents** | Tool orchestration (plan → tool use → reflect) |
| Calling an agent from SQL (batch, task, tests) | `SNOWFLAKE.CORTEX.DATA_AGENT_RUN` | Non-streaming JSON result |

**Key shift in GES-C02:** Snowflake recommends moving from the direct Cortex Analyst API to **Cortex Agents** ("Snowflake recommends transitioning to Cortex Agents"). The "SiS + Analyst REST" pattern still works, but new designs typically lead to an agent.

## 1.2 Privileges for chat apps

| What | Required privileges |
|---|---|
| Call AI functions (AI_COMPLETE…) | DB role `SNOWFLAKE.CORTEX_USER` **or** `SNOWFLAKE.AI_FUNCTIONS_USER`; newly also the account privilege **USE AI FUNCTIONS** (docs "Cortex AI Functions" overview) |
| Cortex Analyst | `SNOWFLAKE.CORTEX_USER` or `SNOWFLAKE.CORTEX_ANALYST_USER`; SELECT on the tables in the semantic view/model; READ/WRITE on the stage with the YAML (if the model is on a stage); USAGE on Cortex Search services referenced in the model |
| Cortex Search (query) | USAGE on the Cortex Search service + USAGE on its database and schema |
| Cortex Agent – calling | `SNOWFLAKE.CORTEX_USER` or `SNOWFLAKE.CORTEX_AGENT_USER`; USAGE on the agent; privileges on the tools' objects (SELECT on the semantic view's tables, USAGE on the search service, USAGE on the custom tool's procedure/UDF, READ on the stage for citations) |
| Create an agent | CREATE AGENT on the schema (a temporary agent doesn't need it); OWNERSHIP for CREATE OR REPLACE |
| See an agent in Snowflake Intelligence | USAGE on the agent's DB + schema, USAGE on the agent; agent added to the `SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT` object (if the object exists) |
| Streamlit app | CREATE STREAMLIT on the schema, USAGE on the warehouse; the app runs with **owner's rights** (privileges of the app owner's role) |

Traps:
- `CORTEX_USER` is granted to the **PUBLIC** role by default. To restrict: `REVOKE DATABASE ROLE SNOWFLAKE.CORTEX_USER FROM ROLE PUBLIC;` and then grant to specific roles.
- A database role cannot be granted directly to a user – always via an account role.
- `CORTEX_AGENT_USER` gives access only to the Agents API (incl. CoWork and CoCo), not to other Cortex functions.
- The agent runs with the privileges of the **calling role** (REST: header `X-Snowflake-Role`, otherwise the default role) → RBAC and masking policies apply.
- **Permission error on an underlying object:** docs "Access control and authentication": "Because the agent uses the caller's session roles, those roles also need privileges on the objects used by the agent's tools." USAGE on the agent (+ its DB and schema) is **not enough** for the tools to run. Checklist for the calling role: USAGE on the **warehouse** configured for each tool; Analyst tool → USAGE on the database, schema and tables referenced by the semantic view; Search tool → USAGE on the **Cortex Search service** + its DB and schema; custom tool → USAGE on the **function/procedure** (a procedure keeps its owner's/caller's rights); READ on the stage for search citations; a referenced agent (`agent_toolset`) → USAGE, otherwise silently skipped. With `tool_not_accessible: accept` (default) the run continues without the inaccessible tool.

```sql
-- Narrow setup: analysts may use only Analyst, sales only agents
REVOKE DATABASE ROLE SNOWFLAKE.CORTEX_USER FROM ROLE PUBLIC;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_ANALYST_USER TO ROLE analyst_role;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_AGENT_USER   TO ROLE sales_role;

GRANT USAGE ON DATABASE sales_db TO ROLE sales_role;
GRANT USAGE ON SCHEMA sales_db.ai TO ROLE sales_role;
GRANT USAGE ON AGENT sales_db.ai.sales_agent TO ROLE sales_role;
GRANT USAGE ON CORTEX SEARCH SERVICE sales_db.ai.contracts_search TO ROLE sales_role;
GRANT SELECT ON ALL TABLES IN SCHEMA sales_db.mart TO ROLE sales_role;
GRANT SELECT ON SEMANTIC VIEW sales_db.mart.sales_sv TO ROLE sales_role;  -- (grant syntax on a semantic view: unverified; docs say "USAGE on the semantic view or model" for the agent)
```

## 1.3 Multi-turn chat and the messages array

An LLM is **stateless**. Every request must carry the whole history you want the model to "remember". Consequences:
- Cost grows with every turn (the whole history = input tokens again).
- The history must fit into the model's **context window** → trim it (last N turns), summarize older turns, or count tokens with `AI_COUNT_TOKENS`.

### COMPLETE / AI_COMPLETE with history (SQL)

```sql
SELECT SNOWFLAKE.CORTEX.COMPLETE(
  'claude-3-5-sonnet',
  [
    {'role': 'system',    'content': 'You are a sales analysis assistant. Answer briefly.'},
    {'role': 'user',      'content': 'What is the difference between margin and markup?'},
    {'role': 'assistant', 'content': 'Margin is profit / price, markup is profit / cost.'},
    {'role': 'user',      'content': 'Give me an example for price 120 and cost 100.'}
  ],
  {'temperature': 0.2, 'max_tokens': 300, 'guardrails': TRUE}
) AS resp;
```

Array rules (per the COMPLETE docs):
- `system` – optional, **only one**, **must be first**.
- `user` – must follow system or assistant.
- `assistant` – must follow user.
- The conversation array is used only with the third `options` argument (even an empty `{}`).

Options (COMPLETE):

| Key | Values | Default |
|---|---|---|
| `temperature` | 0–1 | 0 |
| `top_p` | 0–1 | 0 (alternative to temperature) |
| `max_tokens` | integer | 4096, max 8192 |
| `guardrails` | TRUE/FALSE | FALSE (Cortex Guard filters unsafe output) |
| `response_format` | JSON schema as a SQL OBJECT | – (structured output) |

Output with `options` (without response_format) is a JSON string: `choices[0].messages`, `created`, `model`, `usage.{prompt_tokens, completion_tokens, total_tokens}`. Without options = a plain string.

**Legacy vs new:** `SNOWFLAKE.CORTEX.COMPLETE` is marked in the docs as "for backward compatibility"; the canonical function is **AI_COMPLETE** (in AI_COMPLETE the parameters are called `model_parameters`, details in `02a`). Legacy COMPLETE is expected to be deprecated by the end of 2026.

### Cortex Analyst multi-turn

- Roles in `messages`: **`user`** (questions, text only) and **`analyst`** (previous answers with text and SQL). The last message must be `user`.
- Analyst **has no access to the results of previous SQL** – only to the text/SQL of the history.
- Long conversations and frequent topic changes → misinterpretation; recommendation: reset the conversation.
- Analyst rephrases a follow-up question into a standalone one.

### Cortex Agents multi-turn

Two options:
1. The client sends the whole history in `messages` (stateless).
2. **Threads** – the server keeps the context: create a thread, send `thread_id` + `parent_message_id` (first message `0`, then the `message_id` of the **last successful assistant** message from the `metadata` event). Each request then carries only one new user message.

## 1.4 Cortex from Streamlit in Snowflake (SiS)

### Runtime – important trap
- SiS has a **warehouse runtime** and a **container runtime**.
- Cortex Agents docs: "Cortex Agents APIs are not supported from within a Streamlit in Snowflake (SiS) application" in the **warehouse runtime** → use the **container runtime**.
- Cortex Analyst docs: "SiS does not currently support streaming" (the Analyst streaming demo uses local Streamlit).

### Python API in `snowflake.cortex` (package `snowflake-ml-python`)
- Functions: `complete`, `extract_answer`, `sentiment`, `summarize`, `translate` (+ `CompleteOptions`). Older 1.x versions used PascalCase (`Complete`, `Summarize`…), 2.x uses snake_case.
- `complete(model, prompt, options=None, session=None, stream=False, ...)` – `stream=True` returns a generator of strings (text deltas). Returns: `str | Iterator[str] | Column`.
- **Trap:** the chat-style (multi-message) form of COMPLETE **is not supported** in Snowflake ML Python or Snow CLI (docs "Programmatic use"). For history in Python, either call SQL via `session.sql(...)` or put the history into a single prompt.
- Snowpark DataFrame functions in `snowflake.snowpark.functions`: `ai_complete`, `ai_classify`, `ai_filter`, `ai_agg`, `ai_similarity`, `ai_summarize_agg` (+ `prompt`).

```python
from snowflake.cortex import complete, CompleteOptions
opts = CompleteOptions({'max_tokens': 300, 'temperature': 0.2})
print(complete("llama3.1-8b", "Summarize the benefits of Snowflake in one sentence.", options=opts))
```

```python
# Snowpark DataFrame – AI functions over columns (runs in the warehouse, in batch)
from snowflake.snowpark.functions import ai_classify, ai_filter, ai_agg, prompt, col
df = session.table("support.tickets")
df2 = df.with_column("cat", ai_classify(col("body"), ["billing", "bug", "feature"])) \
        .filter(ai_filter(prompt("Is this ticket angry? {0}", col("body"))))
summary = df.group_by("product").agg(ai_agg(col("body"), "Summarize the main complaints.").alias("summary"))
```

### Cortex Search from Python (`snowflake.core`)

```python
from snowflake.core import Root
root = Root(session)
svc = root.databases["KB"].schemas["DOCS"].cortex_search_services["MANUALS_SEARCH"]
resp = svc.search(
    query="how to reset password",
    columns=["chunk", "relative_path"],
    filter={"@and": [{"@eq": {"lang": "cs"}}, {"@gte": {"updated_at": "2025-01-01"}}]},
    limit=5,
)
results = resp.results       # list of dicts with the columns from `columns`
```

- Filters: `@eq`, `@contains` (array contains), `@gte`, `@lte`, `@and`, `@or`, `@not`, `@primarykey`. You can filter only on columns listed in `ATTRIBUTES`.
- `limit` default **10**, max **1000**.
- SQL test: `SNOWFLAKE.CORTEX.SEARCH_PREVIEW('<service>', '<json>')` – string literals only, meant for testing, not for applications.
- REST: `POST /api/v2/databases/<db>/schemas/<schema>/cortex-search-services/<service>:query`.

### Cortex Analyst from SiS via `_snowflake.send_snow_api_request`

Arguments per the Snowflake quickstart (no official function reference found in the docs → the order is taken from the quickstart): `method, path, headers, params, body, request_guid, timeout_ms`.

```python
import json, _snowflake
import streamlit as st

SEMANTIC_VIEW = "SALES_DB.MART.SALES_SV"

def ask_analyst(messages: list) -> dict:
    body = {"messages": messages, "semantic_view": SEMANTIC_VIEW}
    resp = _snowflake.send_snow_api_request(
        "POST", "/api/v2/cortex/analyst/message",
        {}, {}, body, None, 50000)          # timeout in ms
    content = json.loads(resp["content"])
    if resp["status"] >= 400:
        raise RuntimeError(f"{resp['status']}: {content}")
    return content
```

Cortex Analyst request body `/api/v2/cortex/analyst/message`:
- `messages[]` – `role` (`user` / `analyst`), `content[]` with `type: "text"` and `text`.
- **Exactly one of:** `semantic_model_file` (`@db.schema.stage/model.yaml`), `semantic_model` (YAML as a string), `semantic_view` (`DB.SCHEMA.SV`), `semantic_models` (array – Analyst picks the most suitable one).
- `stream` (bool) – SSE events `status`, `message.content.delta`, `error`, `warnings`, `response_metadata`, `done`.
- Response: `message.content[]` of types `text`, `sql` (`statement`, `confidence.verified_query_used`), `suggestions` (only when no SQL was produced, never together with `sql`); `request_id`, `warnings`.
- Feedback: `POST /api/v2/cortex/analyst/feedback` with `request_id`, `positive` (bool), optionally `feedback_message`.
- **Analyst only generates SQL, it does not run it** → the app must run it itself (`session.sql(statement)`) with its role's privileges.

### Skeleton of a Streamlit chat app (SiS, Complete + RAG via Cortex Search)

```python
import json
import streamlit as st
from snowflake.snowpark.context import get_active_session
from snowflake.core import Root

session = get_active_session()                         # no credentials in SiS
svc = Root(session).databases["KB"].schemas["DOCS"].cortex_search_services["MANUALS_SEARCH"]
MODEL, MAX_TURNS = "claude-3-5-sonnet", 6

st.title("Chat with manuals")
if "messages" not in st.session_state:
    st.session_state.messages = []                    # [{"role": "user"/"assistant", "content": ...}]
if st.button("New conversation"):
    st.session_state.messages = []

for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])

if question := st.chat_input("What do you want to ask?"):
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    # 1) retrieval
    hits = svc.search(query=question, columns=["chunk", "relative_path"], limit=5).results
    context = "\n\n".join(f"[{h['relative_path']}] {h['chunk']}" for h in hits)

    # 2) history: only the last MAX_TURNS messages (context window + cost)
    history = st.session_state.messages[-MAX_TURNS:]
    msgs = [{"role": "system",
             "content": "Answer only from the context. If you don't know the answer, say so.\n\nCONTEXT:\n" + context}]
    msgs += history

    # 3) AI_COMPLETE/COMPLETE with a messages array via SQL (the chat form is not available in snowflake.cortex Python)
    row = session.sql(
        "SELECT SNOWFLAKE.CORTEX.COMPLETE(?, PARSE_JSON(?), {'temperature': 0, 'max_tokens': 800}) AS r",
        params=[MODEL, json.dumps(msgs)]).collect()[0]
    answer = json.loads(row["R"])["choices"][0]["messages"]

    st.session_state.messages.append({"role": "assistant", "content": answer})
    with st.chat_message("assistant"):
        st.markdown(answer)
```

Note: binding `PARSE_JSON(?)` into the COMPLETE argument is a practical pattern; test it in SiS on your version (unverified in the docs as an official example).

Scenarios:
- **Customer wants the chatbot to remember context** → store the history in `st.session_state` and send it in `messages`; for agents use threads.
- **Answers degrade after 20 turns / "prompt too long" error** → trim/summarize the history, watch tokens with `AI_COUNT_TOKENS`.
- **A user sees data in the app they have no rights to** → SiS runs with owner's rights → have the app owned by a role with minimal privileges, or use an agent/REST with the user's privileges.

## 1.5 Cortex Agents

### Concept
Agent = model + instructions + orchestration + tools. Loop **plan → tool use → reflect → response**. Objects: **agent** (schema-level object), **thread** (persistent conversation), **run** (one `agent:run` request).

Tools:
- `cortex_analyst_text_to_sql` – structured data via a semantic view.
- `cortex_search` – unstructured data.
- `generic` – custom tool (stored procedure / UDF; must return a single value, a table procedure fails with error 370001; custom tool result max 32 KB).
- Code execution (Python sandbox), **Data to Chart** (on by default), web search (enable at account level), MCP connectors, agent skills.

### CREATE AGENT

```sql
CREATE OR REPLACE AGENT sales_db.ai.sales_agent
  COMMENT = 'Sales agent'
  PROFILE = '{"display_name": "Sales assistant", "color": "blue"}'
  FROM SPECIFICATION
  $$
  models:
    orchestration: auto          # recommended: Cortex picks the best available model

  orchestration:
    budget:
      seconds: 60
      tokens: 16000

  instructions:
    response: 'Answer in English, format numbers with a thousands separator.'
    orchestration: 'Use SalesAnalyst for numbers and trends, ContractsSearch for contract terms.'
    sample_questions:
      - question: 'What was revenue by region in Q3?'

  tools:
    - tool_spec:
        type: 'cortex_analyst_text_to_sql'
        name: 'SalesAnalyst'
        description: 'Revenue, margin, orders by day, product and region.'
    - tool_spec:
        type: 'cortex_search'
        name: 'ContractsSearch'
        description: 'Texts of contracts and terms and conditions.'
    - tool_spec:
        type: 'generic'
        name: 'CustomerCredit'
        description: 'Returns the customer credit limit by ID.'
        input_schema:
          type: 'object'
          properties:
            customer_id:
              type: 'string'
              description: 'Customer ID'
          required: ['customer_id']

  tool_resources:
    SalesAnalyst:
      semantic_view: 'SALES_DB.MART.SALES_SV'
      execution_environment:
        type: 'warehouse'
        warehouse: 'AGENT_WH'
    ContractsSearch:
      search_service: 'SALES_DB.AI.CONTRACTS_SEARCH'
      max_results: 5
      title_column: 'TITLE'
      id_column: 'RELATIVE_PATH'
    CustomerCredit:
      type: 'procedure'                 # (shape of tool_resources for generic: unverified in docs)
      identifier: 'SALES_DB.AI.GET_CREDIT'
      execution_environment:
        type: 'warehouse'
        warehouse: 'AGENT_WH'
  $$;
```

Parameters and rules:
- Top-level spec keys: `models`, `orchestration`, `instructions`, `tools`, `tool_resources`, `sandbox_config`, `mcp_servers`.
- **Keys in `tool_resources` must match the tool's `name`.**
- `cortex_search` resources: `search_service`, `max_results`, `filter`, `title_column`, `id_column`, `stage_path`, `relative_path_column`.
- `cortex_analyst_text_to_sql` resources: `semantic_view` (+ `execution_environment` with a warehouse).
- `orchestration.tool_not_accessible`: `accept` (default) | `reject` | `legacy` – what to do when the calling role has no access to a tool. Only at the top-level `orchestration`.
- `orchestration.budget`: `seconds`, `tokens` – cap per run.
- Max specification size **100,000 bytes**. A successful CREATE ≠ valid tools → test it.
- `OR REPLACE` + `IF NOT EXISTS` cannot be combined; `COPY GRANTS` only with `OR REPLACE` (copies explicit grants, not future grants).
- `TEMPORARY` agent: bound to the session, doesn't need CREATE AGENT, takes precedence over a permanent agent with the same name.
- `SECURE` agent: only the owner role sees the full spec (DESCRIBE, GET_DDL).
- Alternative: `CREATE AGENT ... FROM @stage` – the root must contain `agent_spec.yaml`.
- `sandbox_config` requires the account parameter `CORTEX_AGENT_SANDBOX_DEFAULT_ON = TRUE`, otherwise error 399511.

### REST `agent:run`

| Endpoint | Use |
|---|---|
| `POST /api/v2/databases/{db}/schemas/{schema}/agents/{name}:run` | call an existing agent object – **cannot** override `models`, `instructions`, `orchestration` |
| `POST /api/v2/cortex/agent:run` | without an object – the whole configuration (models, instructions, orchestration, tools, tool_resources) in the body |
| `GET /api/v2/cortex/agent/runs/{run_id}` / `POST .../cancel` | stream / cancel a run |

Body: `messages`, `thread_id`, `parent_message_id`, `stream` (default true = SSE), `background`, `tool_choice` (`type`: `auto` / `required` / `tool` + `name`), `client_metadata`.
Headers: `Authorization: Bearer <token>`, `Content-Type: application/json`, `Accept: text/event-stream` (stream) or `application/json`; role via `X-Snowflake-Role`.

SSE events (remember the names):
- status/reasoning: `response.status`, `response.thinking`, `response.thinking.delta`
- text: `response.text`, `response.text.delta`, `response.text.annotation` (citations)
- tools: `response.tool_use`, `response.tool_result`, `response.tool_result.status`, `response.tool_result.analyst.delta`
- outputs: `response.table`, `response.chart`, `response.map`
- other: `response.warning`, `response` (the whole aggregated output, usually last), `error`, `metadata` (message_id for `parent_message_id`)
- end: `done` with data `[DONE]` (not JSON). The client should ignore unknown events.

Limits: synchronous run timeout **15 min**; `background: true` (requires a thread) up to **6 h**. Rate limit **1000 req/min per account** (burst 500), shared by all agents.

```bash
curl -N -X POST "https://<account>.snowflakecomputing.com/api/v2/databases/SALES_DB/schemas/AI/agents/SALES_AGENT:run" \
  -H "Authorization: Bearer $PAT" \
  -H "X-Snowflake-Role: SALES_ROLE" \
  -H "Content-Type: application/json" -H "Accept: text/event-stream" \
  -d '{"thread_id": 123456, "parent_message_id": 0,
       "messages":[{"role":"user","content":[{"type":"text","text":"Revenue by region for Q3?"}]}]}'
```

### Threads
- Create a thread (Threads REST API, `POST /api/v2/cortex/threads` – exact path **(unverified)** on the threads page, it links to the REST reference), you get a `thread_id`.
- First message: `parent_message_id = 0`, exactly one user message in `messages`.
- Next: `parent_message_id` = `message_id` of the last successful **assistant** message (from the `metadata` event). An older ID = a fork of the conversation.
- `GET /api/v2/cortex/threads/<thread_id>` – list messages (`page_size`, `last_message_id`).
- Retention: deleted after **180 days** without updates or **365 days** from creation.

### DATA_AGENT_RUN (SQL)

```sql
SELECT TRY_PARSE_JSON(
  SNOWFLAKE.CORTEX.DATA_AGENT_RUN(
    'SALES_DB.AI.SALES_AGENT',
    $${"messages":[{"role":"user","content":[{"type":"text","text":"Top 5 customers by margin?"}]}]}$$
  )) AS resp;
```
- Signature: `DATA_AGENT_RUN('<db.schema.agent>[!<version>]', <request_body_string> [, <create_thread_if_not_present BOOLEAN, default FALSE>])`.
- Returns a JSON **string** (→ `TRY_PARSE_JSON`), the aggregated result; `stream: true` → error.
- The docs recommend the streaming REST API for applications. There is also `SNOWFLAKE.CORTEX.AGENT_RUN` (no agent object, configuration in the body) – details **(unverified)**.

### Agent costs (details in `03`)
Orchestration = tokens; Analyst = tokens; Search = index size + serving; custom tools = warehouse; web search/MCP extra. Controls: `orchestration.budget`, resource budgets, per-user quotas.

Scenarios:
- **"Customer wants one assistant for DWH numbers and PDF contracts"** → Cortex Agent with `cortex_analyst_text_to_sql` + `cortex_search`.
- **"The agent should be able to create a Jira ticket"** → `generic` custom tool (procedure with an external access integration).
- **"A user without rights to HR tables must not get an error; the agent should answer without that tool"** → `tool_not_accessible` (default `accept`), RBAC of the calling role.
- **"We want to call the agent from a nightly task and store the result in a table"** → `DATA_AGENT_RUN` in a task.

## 1.6 Snowflake Intelligence (= Snowflake CoWork)

- Ready-made conversational UI (ai.snowflake.com, Snowsight AI & ML → Agents) on top of **Cortex Agents**. Renamed to **Snowflake CoWork** at Summit 6/2026; the docs have both URLs (`.../snowflake-intelligence/...` and `.../snowflake-cowork/...`).
- **New visibility model:** account-level object **`SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT`** (max **one** per account).

```sql
-- creation (or automatically the first time settings are opened in Snowsight)
CREATE SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT;
SHOW SNOWFLAKE INTELLIGENCES;

-- the agent is NOT added automatically
ALTER SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT ADD AGENT sales_db.ai.sales_agent;
ALTER SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT DROP AGENT sales_db.ai.sales_agent;

-- privileges
GRANT CREATE SNOWFLAKE INTELLIGENCE ON ACCOUNT TO ROLE ai_admin;              -- ACCOUNTADMIN has it by default
GRANT USAGE  ON SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT TO ROLE PUBLIC;   -- see the list of agents
GRANT MODIFY ON SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT TO ROLE ai_admin; -- add/remove agents
```

**Who sees which agent:**
- **Object exists** → the UI shows only agents **added to the object** (and on which the user has USAGE + USAGE on the DB/schema). Other agents only via a direct link/Snowsight.
- **Object does not exist** → the user sees **all agents they have access to**.
- **Legacy:** agents in the `SNOWFLAKE_INTELLIGENCE.AGENTS` schema – the pattern is **deprecated** but works; migration = `ADD AGENT SNOWFLAKE_INTELLIGENCE.AGENTS.<name>`. Older questions (GES-C01 era) ask exactly about `SNOWFLAKE_INTELLIGENCE.AGENTS` – know both.
- To add an agent: a privilege on the object (the docs mention ALTER in one section and MODIFY in the grant table) + USAGE on the agent.

More facts:
- The session starts with the user's **default role and default warehouse** → set them for all invited users.
- Queries run with the user's credentials → RBAC + masking apply.
- File upload < 50 MB, max 5 files; Deep Research up to 10 min; document generation requires the code execution tool; agent memory is controlled by `ENABLE_AGENT_MEMORY` (default TRUE; FALSE on the account overrides TRUE on the user); memory does not apply to direct Agent API calls.

Scenarios:
- **"We created an agent, but users don't see it in Snowflake Intelligence"** → the agent is not added to `SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT`, or USAGE on the agent/DB/schema is missing, or they lack USAGE on the SI object.
- **"A user sees the agent, but the query fails with an error over the data"** → missing SELECT on the semantic view's tables / USAGE on the search service / default warehouse.

---

# 2.4 Cortex functions in data pipelines

## 2.1 Principles
- AI functions are optimized for **throughput** (batches), not latency. For interactive low latency → REST API.
- Cost = **tokens** (input + output for generative functions; input only for embed/similarity) + warehouse. AI_CLASSIFY labels/descriptions/examples are billed **for every row**. AI_EXTRACT = **970 tokens per page**. AI_COUNT_TOKENS is compute only, no tokens.
- **Warehouse max MEDIUM** – larger doesn't speed things up, it only costs more.
- Monitoring: `CORTEX_FUNCTIONS_USAGE_HISTORY`, `CORTEX_FUNCTIONS_QUERY_USAGE_HISTORY`, `METERING_DAILY_HISTORY` with `SERVICE_TYPE = 'AI_SERVICES'`.
- Process only new data (streams / incremental DT), never the whole table again.

## 2.2 Error handling
- **AI_COMPLETE, AI_CLASSIFY (new version):** when it cannot process an input, it returns **NULL** and the query continues (rows with errors don't stop a multirow query). Last optional argument `return_error_details => TRUE` → OBJECT `{value, error}`.
- **TRY_COMPLETE** (`SNOWFLAKE.CORTEX.TRY_COMPLETE`) – legacy variant of COMPLETE that returns NULL instead of an error (details in `02a`).
- **AI_EXTRACT:** with cross-region inference a document error goes into the `error` field and the statement continues; **without CRI the whole statement fails**.
- Pattern: store the result in a VARIANT, send error rows (`IS NULL` / `error IS NOT NULL`) to a "dead letter" table and reprocess.

## 2.3 Streams + tasks (classic pattern)

```sql
-- source
CREATE OR REPLACE TABLE support.raw_reviews (id INT, lang STRING, review STRING, created_at TIMESTAMP_NTZ);
CREATE OR REPLACE STREAM support.raw_reviews_stream ON TABLE support.raw_reviews APPEND_ONLY = TRUE;

CREATE OR REPLACE TABLE support.reviews_enriched (
  id INT, review_en STRING, category VARIANT, summary STRING,
  embedding VECTOR(FLOAT, 1024), ai_error STRING, processed_at TIMESTAMP_NTZ);
```

Task (processes only new rows from the stream, with error handling):

```sql
CREATE OR REPLACE TASK support.enrich_reviews
  WAREHOUSE = ai_wh_m                       -- max MEDIUM
  SCHEDULE = '15 MINUTE'
  WHEN SYSTEM$STREAM_HAS_DATA('support.raw_reviews_stream')   -- with no data the task doesn't run = no cost
AS
INSERT INTO support.reviews_enriched (id, review_en, category, summary, embedding, ai_error, processed_at)
WITH src AS (
  SELECT id, AI_TRANSLATE(review, '', 'en') AS review_en   -- '' = auto-detect the source language
  FROM support.raw_reviews_stream
  WHERE METADATA$ACTION = 'INSERT'
), gen AS (
  SELECT id, review_en,
         AI_CLASSIFY(review_en, ['delivery','quality','price','support']) AS category,
         AI_COMPLETE(model  => 'llama3.1-8b',
                     prompt => 'Summarize this review in one sentence: ' || review_en,
                     return_error_details => TRUE) AS summary_obj
                     -- named args cannot be mixed with positional ones; check the exact argument name in the ai_complete docs (unverified)
  FROM src
)
SELECT id, review_en, category,
       summary_obj:value::STRING,
       AI_EMBED('snowflake-arctic-embed-l-v2.0', review_en),
       summary_obj:error::STRING,
       CURRENT_TIMESTAMP()
FROM gen;

ALTER TASK support.enrich_reviews RESUME;   -- the task is SUSPENDED after creation
```

Exam points:
- A stream advances (offset) only when consumed in a **DML transaction** (INSERT…SELECT FROM stream). A plain SELECT doesn't advance it.
- `WHEN SYSTEM$STREAM_HAS_DATA(...)` → the task is skipped without starting the warehouse.
- A task after `CREATE` is **suspended** → `ALTER TASK ... RESUME`.
- Serverless task: omit `WAREHOUSE` (`USER_TASK_MANAGED_INITIAL_WAREHOUSE_SIZE`).
- Task privileges (docs "Introduction to tasks"): the task owner role needs the account-level **EXECUTE TASK** ("Required to run any tasks the role owns") and, for serverless tasks, **EXECUTE MANAGED TASK**; plus USAGE on the DB, schema and (user-managed) warehouse. Suspending/resuming a task someone else owns requires **OPERATE** on the task.
- Aggregation across rows: `AI_AGG(expr, 'instruction')` / `AI_SUMMARIZE_AGG(expr)` – no context window limit (internally map-reduce).

## 2.4 Dynamic tables with AI functions
- Since **September 2025**: Cortex AI functions (incl. LLM) are supported in the SELECT clause of dynamic tables in **incremental** refresh mode.
- If the definition contains a construct not supported for incremental, Snowflake chooses **full refresh** = AI is called for all rows on every refresh → expensive.
- Recommended pattern from the docs "Use AI functions in dynamic tables": **`REFRESH_MODE = CUSTOM_INCREMENTAL`** for the table that calls AI (called only for new keys and rows with changed AI input; a change of a non-AI column = update without a call). A downstream table with `REFRESH_MODE = INCREMENTAL` only parses the VARIANT.
- `CREATE OR REPLACE` discards stored results → the next refresh calls AI for **all** rows. To change the prompt/model use `CREATE OR ALTER` (affects only new/changed rows).
- Store the AI result as **VARIANT** (the column type cannot be changed later). dbt cannot do custom incremental DTs. GA/preview status of CUSTOM_INCREMENTAL **(unverified)**.

```sql
CREATE OR REPLACE DYNAMIC TABLE support.ticket_class
  TARGET_LAG = '1 hour'
  WAREHOUSE = ai_wh_m
  REFRESH_MODE = INCREMENTAL
AS
SELECT ticket_id,
       ticket_text,
       AI_CLASSIFY(ticket_text, ['billing','bug','feature']):labels[0]::STRING AS category
FROM support.raw_tickets;
-- Check the actual mode: SHOW DYNAMIC TABLES → refresh_mode (+ refresh_mode_reason)
```

## 2.5 Files on a stage: directory table + stream + AI

```sql
CREATE OR REPLACE STAGE docs.invoices_stage
  ENCRYPTION = (TYPE = 'SNOWFLAKE_SSE')          -- server-side encryption: required for GET_PRESIGNED_URL and AI over files
  DIRECTORY  = (ENABLE = TRUE);                  -- (AUTO_REFRESH for an external stage with notifications)

CREATE OR REPLACE STREAM docs.invoices_stream ON STAGE docs.invoices_stage;
-- after PUT/upload to an internal stage: ALTER STAGE docs.invoices_stage REFRESH;  (if there is no auto refresh)

CREATE OR REPLACE TABLE docs.invoices_extracted (relative_path STRING, data VARIANT, parsed VARIANT, loaded_at TIMESTAMP_NTZ);

CREATE OR REPLACE TASK docs.extract_invoices
  WAREHOUSE = ai_wh_m
  SCHEDULE = '5 MINUTE'
  WHEN SYSTEM$STREAM_HAS_DATA('docs.invoices_stream')
AS
INSERT INTO docs.invoices_extracted
SELECT relative_path,
       AI_EXTRACT(
         file => TO_FILE('@docs.invoices_stage', relative_path),
         responseFormat => {'invoice_no': 'What is the invoice number?',
                            'total': 'What is the total amount including VAT?',
                            'supplier': 'Who is the supplier?'}),
       AI_PARSE_DOCUMENT(TO_FILE('@docs.invoices_stage', relative_path), {'mode': 'LAYOUT'}),
       CURRENT_TIMESTAMP()
FROM docs.invoices_stream
WHERE METADATA$ACTION = 'INSERT';
```

- A stream on a stage tracks the **directory table** (columns `relative_path`, `size`, `last_modified`, `md5`, `etag`, `file_url` + `METADATA$ACTION`).
- `TO_FILE('@stage', 'relative/path')` or `TO_FILE(file_url)` → type **FILE**. Traps: stage with a trailing slash (`'@mystage/'`) → "Remote file … was not found"; FILE cannot be used in GROUP BY/ORDER BY; not in `INSERT … VALUES` (use `INSERT … SELECT`).
- AI_EXTRACT output: JSON with `response` and `error`; limits: < 100 MB, 100 entity questions (table = 10), pages 125 without CRI / 1000 with CRI.

### GET_PRESIGNED_URL
```sql
SELECT GET_PRESIGNED_URL(@docs.invoices_stage, relative_path, 3600) AS url
FROM DIRECTORY(@docs.invoices_stage);
```
- Signature: `GET_PRESIGNED_URL(@<stage>, '<relative_path>' [, <expiration_seconds>])`.
- Default expiration **3600 s**; max **604800 s (7 days)**, but only **3600 s** for stages with an AWS IAM role (`AWS_ROLE`) and Fabric OneLake.
- Privileges: **READ** on an internal stage, **USAGE** on an external one.
- Requires **server-side encryption** on the stage. Corrupted files from an internal stage → check `ENCRYPTION = (TYPE = 'SNOWFLAKE_SSE')`.
- A URL is generated even for a **non-existent file** (the browser then shows `NoSuchKey`).
- Azure: only via a storage integration (not a SAS token).
- Use: link to the source document in a chat app/citation, handing a file to an external service. Alternatives: `BUILD_SCOPED_FILE_URL` (24 h, only for the calling role, ideal for UDFs), `BUILD_STAGE_FILE_URL` (permanent, requires privileges on the stage).

## 2.6 Chunking pipeline for Cortex Search (RAG)

```sql
-- 1) parse PDF → text
CREATE OR REPLACE TABLE kb.docs_raw AS
SELECT relative_path,
       AI_PARSE_DOCUMENT(TO_FILE('@kb.manuals', relative_path), {'mode': 'LAYOUT'}):content::STRING AS content
FROM DIRECTORY(@kb.manuals);

-- 2) chunking
CREATE OR REPLACE TABLE kb.docs_chunks AS
SELECT d.relative_path, c.index AS chunk_no, c.value::STRING AS chunk, 'cs' AS lang
FROM kb.docs_raw d,
     LATERAL FLATTEN(input => SNOWFLAKE.CORTEX.SPLIT_TEXT_RECURSIVE_CHARACTER(
         d.content, 'markdown', 1500, 200)) c;

-- 3) search service (the service handles embeddings itself)
CREATE OR REPLACE CORTEX SEARCH SERVICE kb.manuals_search
  ON chunk
  ATTRIBUTES lang, relative_path
  WAREHOUSE = ai_wh_m
  TARGET_LAG = '1 hour'
  EMBEDDING_MODEL = 'snowflake-arctic-embed-l-v2.0'
AS SELECT chunk, lang, relative_path, chunk_no FROM kb.docs_chunks;
```

`SPLIT_TEXT_RECURSIVE_CHARACTER(text, format, chunk_size [, overlap] [, separators])`:
- `format`: `'none'` (only your separators) or `'markdown'` (additionally headings, code blocks, tables).
- `chunk_size` (> 0) = **characters**, not tokens. `overlap` < `chunk_size`, default no overlap.
- `separators` default: `["\n\n", "\n", " ", ""]` – the last one should be `""` so that splitting is always possible.
- Returns an ARRAY → `LATERAL FLATTEN`.
- Alternative: `SPLIT_TEXT_MARKDOWN_HEADER` (splits by headers, keeps them in metadata).
- The Cortex Search docs recommend chunks of roughly up to ~512 tokens for the best retrieval (details in `02a`).

## 2.7 Pipeline scenarios
- **"50,000 reviews arrive every day, we want category and sentiment as cheaply as possible"** → stream + task with `WHEN SYSTEM$STREAM_HAS_DATA`, warehouse ≤ MEDIUM, small model, AI_CLASSIFY instead of AI_COMPLETE (no extra output tokens), short labels.
- **"Reviews in 12 languages, analysts want English"** → `AI_TRANSLATE(text, '', 'en')`.
- **"A manager wants a monthly summary of thousands of complaints per product"** → `AI_AGG` / `AI_SUMMARIZE_AGG` with GROUP BY (not AI_COMPLETE over LISTAGG – hits the context window).
- **"Invoices land in a stage, we want fields extracted automatically"** → directory table + stream on the stage + task with AI_EXTRACT(TO_FILE()).
- **"A dynamic table with AI_COMPLETE is extremely expensive"** → it falls back to FULL refresh (check `refresh_mode_reason`), or it was `CREATE OR REPLACE`d → use CUSTOM_INCREMENTAL / incremental.
- **"The pipeline fails because of one corrupted PDF"** → AI_EXTRACT without CRI fails the statement; enable CRI or pre-filter; with AI_COMPLETE use NULL + `return_error_details`.
- **"A task calling a Snowpark Python UDF fails the next day with 'function does not exist'"** → the UDF was registered as temporary (session-scoped); register it with `is_permanent=True` + `stage_location` (docs "Creating UDFs for DataFrames in Python").

---

# 2.5 Third-party models: SPCS and Model Registry

## 3.1 What when
| Need | Solution |
|---|---|
| Ready-made LLMs (Claude, Llama, Mistral, Arctic…) | Cortex AI functions – no infrastructure |
| Custom/open-source model from Hugging Face, your own scikit/XGBoost | **Model Registry** (`log_model`) → inference in a warehouse or SPCS |
| Large model on GPU, real-time REST endpoint | Model Registry + `create_service` on an **SPCS GPU compute pool** |
| Any container (your own LLM server vLLM, web app, API) | **Snowpark Container Services** manually (image repo + compute pool + service) |
| Model as "AI_COMPLETE" | BYOM: AI_COMPLETE with the SPCS service name as `model` (open preview) |

## 3.2 Snowpark Container Services end-to-end

### Step 1: Image repository
```sql
USE ROLE spcs_admin;
CREATE DATABASE IF NOT EXISTS ml_db; CREATE SCHEMA IF NOT EXISTS ml_db.serving;
CREATE IMAGE REPOSITORY IF NOT EXISTS ml_db.serving.llm_repo;
SHOW IMAGE REPOSITORIES IN SCHEMA ml_db.serving;    -- column repository_url
SHOW IMAGES IN IMAGE REPOSITORY ml_db.serving.llm_repo;
```
- Privileges: **CREATE IMAGE REPOSITORY** on the schema; **READ** = pull/list, **WRITE** = push (+ READ), OWNERSHIP = like WRITE; SERVICE READ/WRITE for services (model serving).
- Registry hostname: `<orgname>-<acctname>.registry.snowflakecomputing.com` (underscores in the account name → hyphens).
- Repository URL: `<registry-hostname>/<db>/<schema>/<repo>` (lowercase).
- Individual images **cannot be dropped** – only the whole repo. Privileges only at the repo level.
- Max layer size: 160 GiB (AWS), 195 GiB (Azure).

### Step 2: Docker build, tag, push
```bash
# the image must match the compute pool architecture (typically linux/amd64; GEN_ARM_* pools also exist)
docker build --platform linux/amd64 -t my_llm:v1 .

# login – recommended via Snowflake CLI (docker login with a password doesn't work without an MFA exception; otherwise use a PAT as the password)
snow spcs image-registry login
#   alternative: docker login <orgname>-<acctname>.registry.snowflakecomputing.com -u <user>   (password = PAT)

docker tag my_llm:v1 myorg-myacct.registry.snowflakecomputing.com/ml_db/serving/llm_repo/my_llm:v1
docker push        myorg-myacct.registry.snowflakecomputing.com/ml_db/serving/llm_repo/my_llm:v1
```
In the specification the image is referenced **without the hostname**: `/ml_db/serving/llm_repo/my_llm:v1`.

### Step 3: Compute pool
```sql
CREATE COMPUTE POOL IF NOT EXISTS llm_gpu_pool
  MIN_NODES = 1
  MAX_NODES = 2
  INSTANCE_FAMILY = GPU_NV_S          -- 1× NVIDIA A10G 24 GB (AWS)
  AUTO_RESUME = TRUE                  -- default TRUE
  INITIALLY_SUSPENDED = FALSE         -- default FALSE
  AUTO_SUSPEND_SECS = 600             -- default 3600; 0 = never
  COMMENT = 'LLM inference';
DESCRIBE COMPUTE POOL llm_gpu_pool;
SHOW COMPUTE POOL INSTANCE FAMILIES;  -- what is available in the region
ALTER COMPUTE POOL llm_gpu_pool SUSPEND;   -- suspends services (job services run to completion)
ALTER COMPUTE POOL llm_gpu_pool STOP ALL;  -- stops all services incl. jobs
```
- Required: `MIN_NODES` (> 0), `MAX_NODES`, `INSTANCE_FAMILY`. Name unique in the **account** (account-level object).
- Privilege: **CREATE COMPUTE POOL ON ACCOUNT**; for services **USAGE** on the pool (OPERATE/MONITOR/MODIFY for management).
- More: `PLACEMENT_GROUP`, `BACKUP_INSTANCE_FAMILIES` (fallback when capacity is short), `FOR APPLICATION`, `TAG`.
- States: `IDLE`, `ACTIVE`, `SUSPENDED`, `STARTING`, `STOPPING`, `RESIZING`. You pay for running nodes (even IDLE).
- Instance families (AWS selection):

| Family | vCPU | RAM GiB | GPU |
|---|---|---|---|
| `CPU_X64_XS` / `_S` / `_M` / `_SL` / `_L` (previous generation) | 1 / 3 / 6 / 14 / 28 | 6 / 13 / 28 / 58 / 116 | – |
| `HIGHMEM_X64_S` / `_M` / `_L` (previous gen.) | 6 / 28 / 124 | 58 / 240 / 984 | – |
| `GEN_X64_G2_*`, `GEN_ARM_G1_*`, `MEM_X64_G2_*` (new generation) | by size | | – |
| `GPU_NV_S` | 6 | 28 | 1× A10G (24 GB) |
| `GPU_NV_M` | 44 | 178 | 4× A10G (96 GB) |
| `GPU_NV_L` | 92 | 1112 | 8× A100 (320 GB) |
| `GPU_L40S_G1_*`, `GPU_R4K_G1_*`, `GPU_R6K_G1_*` | | | L40S / RTX PRO 4500 / 6000 |

Azure and GCP have their own lists (e.g. `GPU_NV_XS` on Azure, `GPU_GCP_NV_L4_*` on GCP – **(unverified)** in this session, see the instance-families pages).

### Step 4: Service specification (YAML)
```yaml
spec:
  containers:
  - name: llm
    image: /ml_db/serving/llm_repo/my_llm:v1
    env:
      MODEL_DIR: /models
      HF_HOME: /cache
    command: ["python3", "serve.py"]        # overrides ENTRYPOINT
    args: ["--port", "8000"]                # overrides CMD
    resources:
      requests:
        memory: 20Gi
        nvidia.com/gpu: 1
      limits:
        memory: 24Gi
        nvidia.com/gpu: 1                   # GPU: both request and limit
    readinessProbe:
      port: 8000
      path: /health
    volumeMounts:
    - name: models
      mountPath: /models
    - name: cache
      mountPath: /cache
    secrets:
    - snowflakeSecret:
        objectName: ml_db.serving.hf_token
      envVarName: HF_TOKEN
      secretKeyRef: secret_string
  endpoints:
  - name: api
    port: 8000
    public: true                            # ingress from the internet (Snowflake auth); requires BIND SERVICE ENDPOINT
    protocol: HTTP                          # HTTP (default) | TCP
  volumes:
  - name: models
    source: stage
    stageConfig:
      name: '@ml_db.serving.model_stage'
  - name: cache
    source: memory                          # RAM; size required
    size: 4Gi
  logExporters:
    eventTableConfig:
      logLevel: INFO                        # INFO (default) | ERROR | NONE
serviceRoles:
- name: api_users
  endpoints:
  - api
```

Specification – rules:
- `spec.containers` is required; in a container only `name` and `image` are required.
- Volumes: `local` (shared within an instance), `memory` (RAM, **size required**), `block` (**size required**, `Gi`), `stage` (`stageConfig.name`; the old form `source: "@stage"` is deprecated but appears in older materials/questions). `uid`/`gid` only for a stage volume (non-root container).
- Endpoint: `port` or `portRange` (portRange only TCP + `public: false`). `public` default **false**. `corsSettings` only for public, `*` not allowed.
- `readinessProbe`/`livenessProbe`: `port` + `path`.
- `secrets`: Snowflake SECRET object → env var (`envVarName`, `secretKeyRef`: `username` / `password` / `secret_string`) or file (`directoryPath`).
- Containers **have no internet access** without an external access integration.

### Step 5: Service (long-running) vs job
```sql
-- spec from a stage
CREATE SERVICE ml_db.serving.llm_service
  IN COMPUTE POOL llm_gpu_pool
  FROM @ml_db.serving.specs SPECIFICATION_FILE = 'llm_spec.yaml'
  MIN_INSTANCES = 1
  MAX_INSTANCES = 2
  EXTERNAL_ACCESS_INTEGRATIONS = (HF_ACCESS_INTEGRATION)   -- egress (e.g. download from Hugging Face)
  QUERY_WAREHOUSE = ai_wh_s
  COMMENT = 'vLLM server';

-- or inline: FROM SPECIFICATION $$ spec: ... $$

-- batch job (runs to completion and ends)
EXECUTE JOB SERVICE
  IN COMPUTE POOL llm_gpu_pool
  NAME = ml_db.serving.batch_embed_job
  ASYNC = TRUE                          -- default FALSE = waits for completion
  REPLICAS = 2                          -- default 1
  FROM @ml_db.serving.specs SPECIFICATION_FILE = 'job_spec.yaml';
```

| | CREATE SERVICE | EXECUTE JOB SERVICE |
|---|---|---|
| Lifetime | runs until you stop it (`ALTER SERVICE … SUSPEND` / DROP) | ends when all containers exit |
| Scaling | `MIN_INSTANCES` (default 1), `MAX_INSTANCES` (default = MIN), `MIN_READY_INSTANCES` | `REPLICAS` |
| Use | API, endpoints, service functions, web app | batch inference, training, ETL |
| Metadata | until DROP | 30 days (DESCRIBE/SHOW SERVICES) |
| Synchronicity | – | sync by default; `ASYNC = TRUE` + `SYSTEM$WAIT_FOR_SERVICES` |

- Order in CREATE SERVICE: compute pool → specification → other properties. In EXECUTE JOB SERVICE: compute pool → properties → specification (per the docs).
- CREATE SERVICE has no `OR REPLACE` → DROP first, or upgrade via `ALTER SERVICE … FROM SPECIFICATION …` (rolling upgrade).
- `AUTO_SUSPEND_SECS` on a service defaults to **0** (off), preview; not supported for job services and services with public endpoints. `AUTO_RESUME` default TRUE.
- Spec template: `SPECIFICATION_TEMPLATE[_FILE]` + required `USING (key => value)`.

**Service privileges:** CREATE SERVICE on the schema, USAGE on the compute pool, READ on the stage with the spec, READ on the image repo, **BIND SERVICE ENDPOINT ON ACCOUNT** (only for public endpoints), USAGE on the external access integration.

```sql
GRANT CREATE COMPUTE POOL ON ACCOUNT TO ROLE spcs_admin;
GRANT BIND SERVICE ENDPOINT ON ACCOUNT TO ROLE spcs_admin;
GRANT USAGE, MONITOR ON COMPUTE POOL llm_gpu_pool TO ROLE spcs_admin;
GRANT USAGE ON INTEGRATION hf_access_integration TO ROLE spcs_admin;
```

External access integration (egress):
```sql
CREATE OR REPLACE NETWORK RULE ml_db.serving.hf_rule
  MODE = EGRESS TYPE = HOST_PORT
  VALUE_LIST = ('huggingface.co', 'cdn-lfs.huggingface.co');
CREATE OR REPLACE EXTERNAL ACCESS INTEGRATION hf_access_integration
  ALLOWED_NETWORK_RULES = (ml_db.serving.hf_rule)
  ENABLED = TRUE;
```

### Step 6: Monitoring, endpoints, service function
```sql
SHOW SERVICES IN COMPUTE POOL llm_gpu_pool;
DESCRIBE SERVICE ml_db.serving.llm_service;
SHOW SERVICE CONTAINERS IN SERVICE ml_db.serving.llm_service;   -- container status (replacement for SYSTEM$GET_SERVICE_STATUS)
SHOW SERVICE INSTANCES IN SERVICE ml_db.serving.llm_service;
SHOW ENDPOINTS IN SERVICE ml_db.serving.llm_service;            -- ingress_url of the public endpoint
SELECT SYSTEM$GET_SERVICE_STATUS('ml_db.serving.llm_service');  -- older function, in old questions (status READY/PENDING/FAILED…)
SELECT SYSTEM$GET_SERVICE_LOGS('ml_db.serving.llm_service', 0, 'llm', 100);
--     signature: (service_name, instance_id from 0, container_name [, last N lines] [, retrieve_previous_logs])
--     requires MONITOR on the service; without N returns up to 100 KB; TRUE = logs from the previous (crashed) container

-- service function = SQL UDF calling the endpoint
CREATE FUNCTION ml_db.serving.llm_generate(prompt VARCHAR)
  RETURNS VARCHAR
  SERVICE = ml_db.serving.llm_service
  ENDPOINT = api
  AS '/generate';
ALTER FUNCTION ml_db.serving.llm_generate(VARCHAR) SET MAX_BATCH_ROWS = 16;

SELECT ml_db.serving.llm_generate(question) FROM support.questions;

-- access
GRANT SERVICE ROLE ml_db.serving.llm_service!all_endpoints_usage TO ROLE func_owner;  -- the function owner needs the service role
GRANT SERVICE ROLE ml_db.serving.llm_service!api_users TO ROLE app_users;            -- role from serviceRoles in the spec
GRANT USAGE ON FUNCTION ml_db.serving.llm_generate(VARCHAR) TO ROLE analysts;
```
- A service function sends batches of rows as JSON `{"data": [[row_index, arg1, ...], ...]}`, the container returns the same structure (format as for external functions). Tuning: `MAX_BATCH_ROWS`, `MAX_BATCH_RETRIES`, `ON_BATCH_FAILURE`, `BATCH_TIMEOUT_SECS`.
- Public endpoint: Snowflake authentication (OAuth/PAT); Snowflake adds the header `Sf-Context-Current-User`.
- Persistent logs → **event table** (`logExporters`); local logs disappear when the node is reclaimed.

## 3.3 Model Registry (`snowflake-ml-python`)

### Logging a model
```python
from snowflake.ml.registry import Registry
reg = Registry(session=session, database_name="ML_DB", schema_name="REGISTRY")

mv = reg.log_model(
    model=clf,                              # required
    model_name="churn_xgb",                 # required
    version_name="v1",                      # optional – otherwise auto-generated
    sample_input_data=X_train.head(100),    # or signatures=… (for most types one of them is needed)
    conda_dependencies=["xgboost"],         # or pip_requirements=[...]
    target_platforms=["WAREHOUSE", "SNOWPARK_CONTAINER_SERVICES"],
    metrics={"auc": 0.91},
    comment="Churn model Q4",
    options={"relax_version": True},
)
```
- Only **`model`** and **`model_name`** are required. The name + version combination must be unique in the schema.
- `target_platforms`: `"WAREHOUSE"`, `"SNOWPARK_CONTAINER_SERVICES"` or both. Default: in Container Runtime `["SNOWPARK_CONTAINER_SERVICES"]`, elsewhere both. **Partitioned models only WAREHOUSE.**
- `pip_requirements` → typically SPCS only (the warehouse uses the Snowflake conda channel; SPCS uses conda-forge), `artifact_repository_map` for a private PyPI.
- Other arguments: `python_version`, `task`, `code_paths`, `user_files` …
- Supported types: scikit-learn, XGBoost, LightGBM, CatBoost, Prophet, PyTorch, TensorFlow, Keras, **Hugging Face pipelines**, Sentence Transformers, **MLflow pyfunc**, Snowpark ML modeling, **CustomModel**.
- Privileges: **CREATE MODEL** on the schema (or schema ownership). **USAGE** on the model = warehouse inference without access to internals; **READ** = SPCS inference + metadata; only the owner can download artifacts.
- **Cost components (docs "Cost considerations"):** "standard Snowflake consumption-based costs" – **storage** of model artifacts, metadata and functions; **copying files** between stages; **serverless** model object operations (Snowsight UI, SQL, Python); **warehouse compute** for model/version creation and for calling model methods. SPCS serving additionally runs on (and is billed by) the compute pool; inference credits per model are visible in `MODEL_SERVING_USAGE_HISTORY` (warehouse or SPCS).

### Versions and aliases
```python
m = reg.get_model("churn_xgb")
m.show_versions()
m.default = "v2"                      # default version
mv = m.version("v2")                  # or m.default
```
System aliases: `DEFAULT`, `FIRST` (oldest), `LAST` (newest); custom alias via `ALTER MODEL … VERSION … SET ALIAS = …`.

### Inference
```python
# warehouse (default) – runs in the current session's warehouse, Snowpark DF is lazy
preds = mv.run(test_df, function_name="predict")
mv.show_functions()                   # available methods (predict, predict_proba, __call__ …)
```
```sql
-- SQL in the warehouse
SELECT MODEL(ml_db.registry.churn_xgb)!predict(* ) FROM features;             -- default version
SELECT MODEL(ml_db.registry.churn_xgb, v1)!predict(tenure, spend) FROM features;  -- specific version (version syntax: unverified)
SHOW FUNCTIONS IN MODEL ml_db.registry.churn_xgb VERSION v1;
```

### Deploy to SPCS (create_service)
```python
mv.create_service(
    service_name="churn_svc",                    # unique
    service_compute_pool="ML_GPU_POOL",          # must exist (or SYSTEM_COMPUTE_POOL_GPU / _CPU)
    ingress_enabled=True,                        # required to call REST from outside
    gpu_requests="1",                            # string; GPU for a CPU-only model (sklearn) → image build fails
    max_instances=2,
    # image_build_compute_pool="CPU_POOL", num_workers=..., cpu_requests=..., memory_requests=...
)
mv.list_services()                               # inference_endpoint, internal_endpoint
preds = mv.run(test_df, function_name="predict", service_name="churn_svc")
```
```sql
SELECT churn_svc!predict(tenure, spend) FROM features;          -- service!method
-- as a batch job: EXECUTE INFERENCE JOB SERVICE … (SQL equivalent of run_batch)
```
- The image is built automatically (by default on the same pool; `image_build_compute_pool` for a cheaper build). Calling `create_service` again does not rebuild the image.
- REST: path = method name (`predict_proba` → `/predict-proba`), auth `Authorization: Snowflake Token="<PAT>"`, payload `dataframe_split` / `dataframe_records`; unauthorized → 404.
- Models from Snowpark ML modeling classes cannot run on GPU.
- Online inference is recommended for low latency, user-facing apps, autoscaling.

### Calling a registered model from OUTSIDE Snowflake
Docs "Model serving in Snowpark Container Services":
1. Deploy the version as an SPCS inference service with **`ingress_enabled=True`** ("required to be True to call online inference from outside of Snowflake"); creating a public endpoint requires **BIND SERVICE ENDPOINT** on the account, plus USAGE on the compute pool and OWNER/READ on the model.
2. Get the URL: `SHOW ENDPOINTS IN SERVICE …` → `ingress_url` (`<unique-service-id>-<account-id>.snowflakecomputing.app`; PrivateLink: `privatelink_ingress_url`), or `mv.list_services()` → `inference_endpoint`.
3. `POST https://<ingress_url>/<method>` (underscores → hyphens), header `Authorization: Snowflake Token="<PAT>"`, `Content-Type: application/json`, body `dataframe_split` (recommended: `index`, `columns`, `data`) or `dataframe_records`.
4. By default only the service owner can call it → grant the service role `ALL_ENDPOINTS_USAGE` to other roles. Any authorization failure (bad token, missing route/grant) returns **404**.
- Contrast: from inside Snowflake (or from any client over a SQL connection) you call `MODEL(m)!predict(...)` (warehouse) or `service!predict(...)` (SPCS) – that is SQL, not an HTTP endpoint. A model deployed only for WAREHOUSE has no REST endpoint.

### Hugging Face
```python
from snowflake.ml.model.models import huggingface
model = huggingface.TransformersPipeline(task="text-classification", model="ProsusAI/finbert")
mv = reg.log_model(model, model_name="finbert", version_name="v1")     # without downloading locally

# or an in-memory pipeline
import transformers
pipe = transformers.pipeline(task="text-generation", model="bigscience/bloom-560m", max_new_tokens=100)
mv = reg.log_model(pipe, model_name="bloom", version_name="v560m")
```
- The signature is inferred only for supported tasks (otherwise `signatures=`); `sample_input_data` is ignored; task names are case-sensitive.
- `cuda_version` default 12.4 (None = no GPU deployment). A warehouse has no GPU → large models go to SPCS (or a Snowpark-optimized WH).
- The notebook needs an external access integration to the HF hosts.

### CustomModel
```python
import pandas as pd
from snowflake.ml.model import custom_model

class Ensemble(custom_model.CustomModel):
    def __init__(self, context: custom_model.ModelContext) -> None:
        super().__init__(context)

    @custom_model.inference_api
    def predict(self, input: pd.DataFrame) -> pd.DataFrame:
        a = self.context.model_ref("m1").predict(input)     # models via the context, not as an attribute
        return pd.DataFrame({"output": a})

ctx = custom_model.ModelContext(m1=xgb_model)                # keyword args; artifacts: artifacts={"cfg": "path"} (unverified)
mv = reg.log_model(Ensemble(ctx), model_name="ensemble", version_name="v1",
                   conda_dependencies=["xgboost"], sample_input_data=X.head(10))
```
- Methods with `@custom_model.inference_api`, pandas DataFrame input/output, must handle **multiple rows** (server-side batching).
- Inference parameters are keyword-only (after `*`), typed, with a default. `code_paths` for helper modules. `@custom_model.partitioned_inference_api` for partitioned models (WAREHOUSE only).
- MLflow: `log_model` with an MLflow pyfunc model (type `mlflow.pyfunc.PyFuncModel`).

Scenarios:
- **"Customer has their own fine-tuned Llama on HF and wants to call it from SQL"** → log the HF pipeline into the registry → `create_service` on a GPU pool → `SELECT svc!__call__(...)` / service function. Alternative: SPCS with a vLLM container + service function.
- **"Data science team has an XGBoost model and wants cheap nightly batch scoring"** → `target_platforms=["WAREHOUSE"]`, `MODEL(...)!predict` in a task.
- **"The model needs to download weights from the internet"** → external access integration on the service.
- **"The service is in PENDING state"** → the compute pool has no capacity/nodes (MAX_NODES), GPU request larger than the node, image with the wrong architecture → `SHOW SERVICE CONTAINERS`, `SYSTEM$GET_SERVICE_LOGS`.
- **"The endpoint is not reachable from outside"** → `public: true` missing, BIND SERVICE ENDPOINT missing, the user doesn't have the service role.
- **"Customer wants an external web app to call the registered model over HTTPS"** → `create_service(..., ingress_enabled=True)` → `ingress_url` from `SHOW ENDPOINTS` → POST to `/<method>` with a PAT.

---

# Checklist and common traps

**2.3 Chat**
- [ ] Distinguish: SiS app vs Snowflake Intelligence vs REST; Analyst (text-to-SQL) vs Search (RAG) vs Agent (orchestration of both).
- [ ] Messages array: `system` max 1 and first; `user`/`assistant` alternate; history is sent in full (stateless), cost grows.
- [ ] Cortex Analyst roles are `user` and **`analyst`** (not assistant). Analyst doesn't see results of previous SQL. It doesn't run SQL.
- [ ] Analyst request: one of `semantic_view` / `semantic_model_file` / `semantic_model` / `semantic_models`.
- [ ] `_snowflake.send_snow_api_request("POST", "/api/v2/cortex/analyst/message", {}, {}, body, None, timeout_ms)`.
- [ ] Cortex Agents API doesn't work in the SiS **warehouse runtime** → container runtime.
- [ ] Chat (multi-message) COMPLETE is not possible via `snowflake.cortex` Python or Snow CLI.
- [ ] Cortex Search Python: `Root(session).databases[..].schemas[..].cortex_search_services[..].search(query, columns, filter, limit)`; limit default 10, max 1000; SEARCH_PREVIEW for testing only.
- [ ] Agent spec: `models.orchestration`, `instructions.response/orchestration/sample_questions`, `tools[].tool_spec.type` ∈ {`cortex_analyst_text_to_sql`, `cortex_search`, `generic`}, `tool_resources` key = tool name.
- [ ] agent:run: two endpoints; with an object you cannot override models/instructions/orchestration; SSE events `response.text.delta`, `response.tool_use`, `response.tool_result`, `response.chart`, `response.table`, `metadata`, `done`.
- [ ] Threads: `parent_message_id = 0` at the start, then the ID of the last **assistant** message.
- [ ] Snowflake Intelligence: `SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT`, `ADD AGENT`, USAGE on the object for PUBLIC; legacy `SNOWFLAKE_INTELLIGENCE.AGENTS`. Without the object a user sees all agents they have USAGE on.
- [ ] `CORTEX_USER` is in PUBLIC by default; `CORTEX_AGENT_USER` / `CORTEX_ANALYST_USER` for narrow access.

**2.4 Pipeline**
- [ ] Stream + task + `WHEN SYSTEM$STREAM_HAS_DATA`; task suspended after creation; stream advances only with DML.
- [ ] Warehouse ≤ MEDIUM. Tokens input+output; AI_CLASSIFY labels are paid for every row; AI_EXTRACT 970 tokens/page.
- [ ] AI_COMPLETE/AI_CLASSIFY return NULL on error (multirow query doesn't fail); `return_error_details`; TRY_COMPLETE (legacy).
- [ ] AI_EXTRACT without CRI → the whole statement fails on a bad document.
- [ ] Dynamic tables: AI functions in incremental refresh (since 9/2025); unsupported construct → full refresh; `CREATE OR REPLACE` = recompute everything; CUSTOM_INCREMENTAL pattern.
- [ ] Stage for files: `DIRECTORY = (ENABLE = TRUE)`, `ENCRYPTION = (TYPE='SNOWFLAKE_SSE')`, stream ON STAGE, `ALTER STAGE … REFRESH`.
- [ ] GET_PRESIGNED_URL: default 3600 s, max 7 days (3600 s for AWS_ROLE/OneLake); READ on an internal stage; generates a URL even for a non-existent file.
- [ ] TO_FILE: `'@stage'` without a trailing slash; FILE not in GROUP/ORDER BY; not in `INSERT … VALUES`.
- [ ] SPLIT_TEXT_RECURSIVE_CHARACTER: `(text, 'none'|'markdown', chunk_size_chars, overlap, separators)`, returns an ARRAY → FLATTEN.
- [ ] AI_TRANSLATE source `''` = auto-detect; AI_AGG/AI_SUMMARIZE_AGG for aggregations without a context limit.

**2.5 Third-party models**
- [ ] SPCS order: image repo → docker build (correct architecture) → tag to `<org>-<acct>.registry.snowflakecomputing.com/db/schema/repo/image:tag` → push → compute pool → spec YAML → CREATE SERVICE → service function / endpoint.
- [ ] Compute pool: required MIN_NODES, MAX_NODES, INSTANCE_FAMILY; AUTO_RESUME TRUE, AUTO_SUSPEND_SECS 3600, INITIALLY_SUSPENDED FALSE; privilege CREATE COMPUTE POOL ON ACCOUNT.
- [ ] GPU families: `GPU_NV_S` (1× A10G), `GPU_NV_M` (4× A10G), `GPU_NV_L` (8× A100). GPU in the spec via `nvidia.com/gpu` in both requests and limits.
- [ ] Spec: required containers.name + image; endpoint `public: true` → BIND SERVICE ENDPOINT ON ACCOUNT; volumes local/memory(size)/block(size)/stage.
- [ ] CREATE SERVICE (long-running) vs EXECUTE JOB SERVICE (batch, ASYNC, REPLICAS); CREATE SERVICE without OR REPLACE → ALTER SERVICE FROM SPECIFICATION.
- [ ] Egress only via EXTERNAL_ACCESS_INTEGRATIONS.
- [ ] Logs: `SYSTEM$GET_SERVICE_LOGS(service, instance_id, container, [lines])` + MONITOR; status `SHOW SERVICE CONTAINERS IN SERVICE` / `SYSTEM$GET_SERVICE_STATUS`.
- [ ] Service function: `CREATE FUNCTION … SERVICE = … ENDPOINT = … AS '/path'`; the caller needs USAGE on the function, the owner needs the service role.
- [ ] Registry: required `model`, `model_name`; `target_platforms` WAREHOUSE / SNOWPARK_CONTAINER_SERVICES; partitioned only WAREHOUSE; `mv.run(df, function_name=…)` (+ `service_name=` for SPCS); SQL `MODEL(m)!predict(...)` vs `service!predict(...)`.
- [ ] `create_service(service_name, service_compute_pool, ingress_enabled, gpu_requests, max_instances…)`; GPU for an sklearn model → build fails.
- [ ] HF: `TransformersPipeline(task=…, model=…)` or `transformers.pipeline`; sample_input_data is ignored.
- [ ] CustomModel: `ModelContext`, `@custom_model.inference_api`, pandas DataFrame in/out.

---

# Documentation links

- Cortex Agents: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents
- Cortex Agents access control and authentication: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-setup
- CREATE AGENT: https://docs.snowflake.com/en/sql-reference/sql/create-agent
- Agents Run API: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-run
- Agent threads: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-threads
- Manage agents (custom tools): https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-manage
- DATA_AGENT_RUN: https://docs.snowflake.com/en/sql-reference/functions/data_agent_run-snowflake-cortex
- Snowflake Intelligence / CoWork – user access: https://docs.snowflake.com/en/user-guide/snowflake-cortex/snowflake-cowork/deploy-agents
- Snowflake Intelligence overview: https://docs.snowflake.com/en/user-guide/snowflake-cortex/snowflake-intelligence
- Cortex Analyst: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst
- Cortex Analyst REST API: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/rest-api
- Query Cortex Search: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-search/query-cortex-search-service
- COMPLETE (legacy): https://docs.snowflake.com/en/sql-reference/functions/complete-snowflake-cortex
- AI_COMPLETE: https://docs.snowflake.com/en/sql-reference/functions/ai_complete
- AI_CLASSIFY: https://docs.snowflake.com/en/sql-reference/functions/ai_classify
- AI_EXTRACT: https://docs.snowflake.com/en/sql-reference/functions/ai_extract
- AI functions in Python: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql-programmatic-use
- Cost: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql-cost
- AI functions in dynamic tables: https://docs.snowflake.com/user-guide/dynamic-tables/ai-functions
- Release note DT + AI (9/2025): https://docs.snowflake.com/en/release-notes/2025/other/2025-09-11-dynamic-tables-cortex-aisql-support
- Directory table pipeline: https://docs.snowflake.com/en/user-guide/data-load-dirtables-pipeline
- Introduction to tasks (privileges): https://docs.snowflake.com/en/user-guide/tasks-intro
- Introduction to streams: https://docs.snowflake.com/en/user-guide/streams-intro
- Snowpark Python UDFs: https://docs.snowflake.com/en/developer-guide/snowpark/python/creating-udfs
- GET_PRESIGNED_URL: https://docs.snowflake.com/en/sql-reference/functions/get_presigned_url
- TO_FILE: https://docs.snowflake.com/en/sql-reference/functions/to_file
- SPLIT_TEXT_RECURSIVE_CHARACTER: https://docs.snowflake.com/en/sql-reference/functions/split_text_recursive_character-snowflake-cortex
- SPCS image registry: https://docs.snowflake.com/en/developer-guide/snowpark-container-services/working-with-registry-repository
- CREATE COMPUTE POOL: https://docs.snowflake.com/en/sql-reference/sql/create-compute-pool
- Instance families AWS: https://docs.snowflake.com/en/developer-guide/snowpark-container-services/instance-families-aws
- Compute pools: https://docs.snowflake.com/en/developer-guide/snowpark-container-services/working-with-compute-pool
- Specification reference: https://docs.snowflake.com/en/developer-guide/snowpark-container-services/specification-reference
- CREATE SERVICE: https://docs.snowflake.com/en/sql-reference/sql/create-service
- EXECUTE JOB SERVICE: https://docs.snowflake.com/en/sql-reference/sql/execute-job-service
- Working with services: https://docs.snowflake.com/en/developer-guide/snowpark-container-services/working-with-services
- SYSTEM$GET_SERVICE_LOGS: https://docs.snowflake.com/en/sql-reference/functions/system_get_service_logs
- Model Registry: https://docs.snowflake.com/en/developer-guide/snowflake-ml/model-registry/overview
- Model serving in SPCS: https://docs.snowflake.com/en/developer-guide/snowflake-ml/model-registry/container
- Custom models: https://docs.snowflake.com/en/developer-guide/snowflake-ml/model-registry/custom-models
- Hugging Face models: https://docs.snowflake.com/en/developer-guide/snowflake-ml/model-registry/built-in-models/hugging-face
- Quickstart Cortex Analyst (SiS example): https://quickstarts.snowflake.com/guide/getting_started_with_cortex_analyst/index.html
