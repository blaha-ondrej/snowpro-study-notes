# Domain 1.0 — Snowflake for Gen AI Overview (18 %)

> Objectives 1.1 (Define Snowflake's Gen AI principles and features) and 1.2 (Outline Gen AI capabilities in Snowflake).
> Verified against docs.snowflake.com on 17 Dec 2026. Anything that could not be verified is marked **(unverified)**.
> Deep dive on AI functions → `02a-ai-functions.md`, RBAC / cost / guardrails → `03-governance.md`, AI_PARSE_DOCUMENT / AI_EXTRACT → `04-document-processing.md`.

**2026 renames (Summit, June 2026):**

| Old name (exam) | New name (docs 12/2026) | What kept the old name |
|---|---|---|
| Snowflake Intelligence | **Snowflake CoWork** | SQL object `SNOWFLAKE INTELLIGENCE`, `SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT`, URL paths `/snowflake-intelligence/` |
| Snowflake Cortex Code | **Snowflake CoCo** | CLI command `cortex`, parameters `CORTEX_CODE_*`, URL `/cortex-code/` |
| Snowflake Copilot (inline) | "AI code suggestions" in CoCo in Snowsight | the page "Using Snowflake Copilot inline" now says "now uses Cortex Code" |

---

## 0. Map: what is what and when to use it

```
                         ┌──────────────── Snowflake CoWork (ex-Intelligence) ── UI for business users (ai.snowflake.com)
                         │                         │
                         │                    Cortex Agents  ── orchestration (plan → tool → reflect)
                         │            ┌────────────┼──────────────┬───────────────┬────────────┐
                         │      Cortex Analyst  Cortex Search  Custom tools   MCP connectors  Web search,
                         │      (text-to-SQL,   (RAG, hybrid   (UDF / proc)   (Jira, GitHub…)  code exec,
                         │      semantic view)  search)                                       data_to_chart
                         │
 AI Functions (SQL) ─────┤  AI_COMPLETE, AI_CLASSIFY, AI_EXTRACT, AI_EMBED … (batch, pipelines)
 REST API ───────────────┤  Chat Completions / Messages, Analyst, Search, Agents, MCP
 AI Studio ──────────────┤  Cortex Playground, Search/Document playgrounds
 CoCo (ex-Cortex Code) ──┤  AI assistant for developers: Snowsight, Desktop, CLI
 BYOM ───────────────────┘  Model Registry + SPCS
```

### Decision table "customer wants X → use Y"

| Scenario | Right choice | Why not the others |
|---|---|---|
| Business user asks natural-language questions about numbers in structured tables (revenue, KPIs) | **Cortex Analyst** + semantic view | Search does not return aggregations; AI_COMPLETE does not know the schema and hallucinates SQL |
| Chatbot over PDFs/manuals/tickets (RAG), hybrid search | **Cortex Search** | Analyst can only answer what SQL can solve |
| One chat that combines numbers + documents + actions (send an email, call an API) | **Cortex Agent** (tools: Analyst + Search + custom) | Analyst/Search on their own handle only one type of data |
| Ready-made UI for business users without custom development | **Snowflake CoWork** (ex-Intelligence) | Streamlit = custom development |
| Bulk enrichment of millions of rows (classification, summarization, extraction) in a pipeline | **AI functions** (AI_CLASSIFY, AI_COMPLETE …) + streams/tasks | Agent/Analyst are interactive, not batch |
| External AI client (Claude Desktop, Cursor, custom agent) needs access to data in Snowflake | **Snowflake-managed MCP server** | REST API works too, but MCP is the standard for agents |
| An agent in Snowflake needs to call third-party tools (Jira, Salesforce, GitHub) | **MCP connectors** (`CREATE EXTERNAL MCP SERVER`) | the managed MCP server is the opposite direction (out of Snowflake) |
| Licensed third-party content (news, research) for RAG | **Cortex Knowledge Extensions** from the Marketplace | your own Search would require a copy of the data |
| Developer wants to write SQL/dbt/Python with an AI assistant | **CoCo** (Snowsight / Desktop / CLI) | CoWork is for business users, not development |
| Your own model (scikit-learn, HF, PyTorch, LLM) | **Model Registry** (+ SPCS for GPU) | Cortex AI functions = Snowflake-hosted models only |
| Specialized narrow task, a smaller model should reach the quality of a large one | **Cortex Fine-tuning** (deprecation Q1 2027 → Cortex Training) | prompt engineering is cheaper, try it first |
| Quickly compare 2 models / settings without writing SQL | **Cortex Playground** (AI & ML » AI Studio) | — |

---

## 1.1 Snowflake's Gen AI principles and features

### Principles
- **Data does not leave the Snowflake governance perimeter** — models run inside Snowflake (Snowflake-hosted LLMs, including those from Anthropic/OpenAI/Meta/Mistral/Google); RBAC, masking and row access policies still apply.
- **Exception:** cross-region inference sends the prompt/response *in transit* to another region (no persistence); the MCP server sends tool results out to the client's model; MCP connectors call external servers.
- **Serverless**: AI functions bill tokens (AI Credits); the warehouse only runs the SQL. Search/Analyst/Agents have their own cost components (see D3).
- **Three interfaces to everything**: SQL (AI functions, `SEARCH_PREVIEW`), REST API, UI (AI Studio, CoWork, Snowsight).

### 1.1.1 Snowflake Cortex — models & functions (overview)
- **Cortex AI Functions** (formerly "Cortex AISQL / LLM functions"): AI_COMPLETE, AI_CLASSIFY, AI_FILTER, AI_AGG, AI_EMBED, AI_MULTI_EMBED, AI_EXTRACT, AI_SENTIMENT, AI_SUMMARIZE_AGG, AI_SIMILARITY, AI_TRANSCRIBE, AI_PARSE_DOCUMENT, AI_REDACT, AI_TRANSLATE + helpers TO_FILE, AI_COUNT_TOKENS, PROMPT. Legacy: `SNOWFLAKE.CORTEX.COMPLETE`, `SUMMARIZE`, `TRANSLATE`, `SENTIMENT`, `EMBED_TEXT_768/1024`. → details in D2.
- **Privileges (current docs):** account privilege **`USE AI FUNCTIONS`** + database role `SNOWFLAKE.CORTEX_USER` or `SNOWFLAKE.AI_FUNCTIONS_USER`. `CORTEX_USER` is granted to PUBLIC by default. → D3.
- The functions are optimized for **throughput / batch**. For latency-sensitive interactive calls the docs recommend the **REST API**.
- `SHOW CORTEX BASE MODELS IN SCHEMA SNOWFLAKE.MODELS;` — which models my role may use.

### 1.1.2 Cortex Fine-tuning
| | |
|---|---|
| Function | `SNOWFLAKE.CORTEX.FINETUNE('CREATE' \| 'SHOW' \| 'DESCRIBE' \| 'CANCEL', …)` |
| Method | PEFT (parameter-efficient fine-tuning) → adapter on top of the base model |
| Base model (12/2026) | **only `llama3.1-8b`** (24K context for tuning). Older versions of the docs also listed mistral-7b, llama3-8b, llama3.1-70b, mixtral — these may appear in questions |
| Training data | a query returning the columns **`prompt`** and **`completion`** (other columns are ignored). Start with hundreds of examples |
| Validation | optional 5th argument; if missing, the system **automatically splits** the training data |
| Options | `'{"max_epochs": N}'`, N = 1–10; the default is chosen by the system |
| Limits | prompt ≤ 20K tokens, completion ≤ 4K per example; 150K rows for 1 epoch, 50K for 3 epochs |
| Output | job ID `ft_…`; the model is saved to the **Model Registry** in the schema (`training_results.csv` is visible only with OWNERSHIP) |
| Inference | `AI_COMPLETE('<model_name>', …)` |
| Privileges | `CORTEX_USER`, USAGE on the source DB, **`CREATE MODEL`** (or OWNERSHIP) on the target schema |
| Cost | training tokens = input tokens × epochs; inference per token; storage + warehouse; `CORTEX_FINE_TUNING_USAGE_HISTORY` |
| Sharing | Data Sharing with USAGE; **cross-region inference NOT SUPPORTED** → replicate the model to a region with the base model |
| Status | GA in AWS us-west-2, AWS eu-central-1, Azure East US 2; **deprecation Q1 2027 → Cortex Training** (the objective lists PuPr) |

```sql
SELECT SNOWFLAKE.CORTEX.FINETUNE(
  'CREATE',
  'support_tuned',                              -- model name in the Model Registry
  'llama3.1-8b',                                -- the only supported base model
  'SELECT prompt, completion FROM train_data',
  'SELECT prompt, completion FROM val_data',     -- optional
  '{"max_epochs": 3}'                           -- optional, 1–10
);
SELECT SNOWFLAKE.CORTEX.FINETUNE('DESCRIBE', 'ft_6556e15c-...');   -- job status
SELECT SNOWFLAKE.CORTEX.FINETUNE('SHOW');                          -- jobs (account level only, not persistent)
SELECT AI_COMPLETE('support_tuned', 'Classify the ticket: ...');
```
**Traps:** if the base model disappears from Cortex, the fine-tuned model stops working; the `SHOW` job list is not permanent.

### 1.1.3 Cortex Search (RAG, unstructured) — see details in 1.2.3
Fully managed **hybrid** search (keyword/lexical + vector/semantic + **semantic reranking**) over text. Typically the retrieval part of RAG, enterprise search, a tool for an agent.

### 1.1.4 Cortex Analyst (text-to-SQL) — see details in 1.2.4
Fully managed LLM text-to-SQL over a **semantic view** (recommended) or a legacy YAML semantic model on a stage. Available as a **REST API** (and as a tool in Agents/CoWork/MCP). Only handles questions that SQL can answer.

### 1.1.5 Cortex Agents — see details in 1.2.5
Fully managed agentic platform: **plan → use tools → reflect → respond**, threads for conversation context.

### 1.1.6 Snowflake CoCo (ex-Cortex Code)
AI coding agent for Snowflake. Billed by tokens.

| Surface | Status | What it does / notes |
|---|---|---|
| **CoCo in Snowsight** | GA | panel in the bottom right, Workspaces (SQL files, `@` catalog context, **Fix** button), Notebooks, dbt Projects on Snowflake; generates/explains/optimizes SQL with a diff, finds objects, answers from documentation, admin tasks (access audit, PII, credit usage); mobile = Preview |
| **CoCo Desktop** | GA (macOS, Windows) | Agent and Editor modes, local files, plugins, skills, hooks, MCP, agentic browser |
| **CoCo CLI** | GA | Snowflake connectivity, local files and git, `AGENTS.md`, Agent Skills, RBAC, sandbox, MCP and ACP |
| Excel / Google Sheets | Preview | `CORTEX.*` functions in cells |
| CoCo Agent SDK (Python/TS) | Preview | |

**Access in Snowsight:** the role must have `SNOWFLAKE.CORTEX_USER` **or** `SNOWFLAKE.CORTEX_AGENT_USER` (least-privilege alternative) **and** a non-zero daily limit `CORTEX_CODE_SNOWSIGHT_DAILY_EST_CREDIT_LIMIT_PER_USER` (user level overrides account level). `SNOWFLAKE.COPILOT_USER` is needed only until BCR-2445 is rolled out.

```sql
-- disable CoCo in Snowsight for the whole account
ALTER ACCOUNT SET CORTEX_CODE_SNOWSIGHT_DAILY_EST_CREDIT_LIMIT_PER_USER = 0;
-- only for selected roles
REVOKE DATABASE ROLE SNOWFLAKE.CORTEX_USER FROM ROLE PUBLIC;
REVOKE DATABASE ROLE SNOWFLAKE.CORTEX_AGENT_USER FROM ROLE PUBLIC;
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_AGENT_USER TO ROLE dev_role;
```
- Models: Claude, OpenAI GPT, Gemini, Grok; options **Auto / Auto Intelligent / Auto Efficient** (Auto Efficient = router, fee 0.10 AI Credits / 1M tokens).
- Requires **cross-region inference** if the model is not in the region (GA condition for Desktop/CLI and Snowsight).
- Not available in Azure East US (`eastus`), even with cross-region.

#### CoCo CLI — commands (objective 1.2 "Cortex Code CLI commands")
Installation: `curl -qLsS https://ai.snowflake.com/static/cc-scripts/install.sh | sh` → command **`cortex`**.

| Shell | Meaning |
|---|---|
| `cortex` | interactive session |
| `cortex -c <connection>` / `--connection` | connection from `~/.snowflake/connections.toml` |
| `cortex -w <path>` | working directory |
| `cortex -m <model>` | model |
| `cortex -p "<prompt>"` / `--print` | non-interactive (headless) mode, + `--output-format stream-json` |
| `cortex --continue`, `cortex -r [<id>]` / `--resume` | continue a session |
| `cortex --plan` | approve every action |
| `cortex --bypass` = `--dangerously-allow-all-tool-calls` | allow all tool calls |
| `--allowed-tools "Bash(git *)"`, `--disallowed-tools` | pre-approve / remove tools |
| `cortex mcp list \| add \| get \| remove \| reconnect \| start` | MCP server management |
| `cortex exec --file <f>` | run a file |
| `cortex memory …` | memory (Preview) |
| `cortex update` | update |

| Slash (in a session) | Meaning |
|---|---|
| `/help`, `/clear`, `/new`, `/quit` | basics |
| `/model`, `/status` | model, status |
| `/plan`, `/plan-off`, `/bypass`, `/bypass-off` | permission modes |
| `/sql`, `/table`, `/csv`, `/connections` (`/conn`), `/guardrails` | Snowflake & data |
| `/diff`, `/review`, `/worktree`, `/fdbt`, `/lineage` | development |
| `/skill(s)`, `/mcp`, `/hooks`, `/commands`, `/agents` | extensibility |
| `/resume`, `/sessions`, `/rewind`, `/fork` | session management |
| `!<cmd>` | shell command (= `/sh`) |

Configuration: `~/.snowflake/cortex/settings.json`, `permissions.json`, `mcp.json`, `hooks.json`, `skills/`, `commands/`.

#### CoCo CLI — MCP support
- Configuration in **`~/.snowflake/cortex/mcp.json`**, key `mcpServers`.
- `type`: `stdio` | `http` | `sse`; `command`/`args`/`env`/`cwd` (stdio); `url`/`headers` (http/sse); `timeout` (ms, default 60 000); `oauth` (client_id — if missing, it tries Dynamic Client Registration; `redirect_port` default 8585).
- `cortex mcp add <name> <commandOrUrl> [args…]` with `-t/--transport stdio|http|sse` (default stdio), `-e KEY=val`, `-H "Name: value"`, `--timeout`.
- `/mcp` in a session = interactive viewer (status, number of tools, errors, enable/disable toggle → `mcp-disabled.json`).
- Variable expansion `${VAR}`, `${VAR:-default}`, `$VAR`. Tools are named `mcp__<server>__<tool>`; result max 50 KB; tool name max 64 characters.

```bash
cortex mcp add snowflake-prod https://myorg-myacct.snowflakecomputing.com/api/v2/databases/AI/schemas/MCP/mcp-servers/SALES_MCP \
  --transport http -H "Authorization: Bearer ${SNOWFLAKE_PAT}"
cortex mcp add github npx -y @modelcontextprotocol/server-github -e GITHUB_TOKEN=${GH_TOKEN}
cortex mcp list
```

### 1.1.7 Snowflake Copilot Inline (PuPr in the objectives)
- Originally inline SQL completion in Snowsight (Workspaces). Docs today: "Snowflake Copilot inline **now uses Cortex Code**" → in CoCo in Snowsight it is called **AI code suggestions**.
- Grey text at the cursor in SQL files and SQL notebook cells; **Tab** = accept (optionally Shift+Enter), **Esc/Delete/Backspace** = dismiss; turn off: Workspaces » Settings » User preferences » AI code suggestions.
- An older version required access to the model `claude-3.5-sonnet` or `openai-gpt-4.1` **(unverified for the current state)**.
- **Snowflake Copilot (chat)** was replaced by CoCo in Snowsight.

### 1.1.8 Snowflake Intelligence = Snowflake CoWork — see 1.2.6

### 1.1.9 Interfaces: AI Studio, SQL, REST API
- **AI Studio** (Snowsight » **AI & ML » AI Studio**): Cortex Playground, Cortex Search (creation + playground), Document Processing Playground, fine-tuning UI, etc.
- **SQL**: AI functions, `SEARCH_PREVIEW`, `CREATE CORTEX SEARCH SERVICE`, `CREATE SEMANTIC VIEW`, `CREATE AGENT`, `CREATE MCP SERVER`.
- **REST API**: see 1.2.8.

### 1.1.10 Bring-your-own-model: Model Registry + SPCS (overview, details in D2 2.5)
| | Model Registry | Snowpark Container Services (SPCS) |
|---|---|---|
| What | schema-level MODEL object with versions (max 1,000 versions) | runs any containers (Docker image) on a compute pool (CPU/GPU) |
| Types | scikit-learn, XGBoost, LightGBM, CatBoost, Prophet, PyTorch, TensorFlow, Keras, HF pipelines, Sentence Transformers, MLflow pyfunc, **custom models** | anything in a container (open-source LLM, vLLM, your own API) |
| How | `Registry(session=…).log_model(model, model_name=, version_name=, sample_input_data=, conda_dependencies=, target_platforms=['WAREHOUSE','SNOWPARK_CONTAINER_SERVICES'])` | image repository → spec YAML → `CREATE COMPUTE POOL` → `CREATE SERVICE` |
| Inference | `mv.run(df, function_name="predict")`; SQL `SELECT MODEL(db.sch.m)!PREDICT(...)`; `mv.create_service(...)` = deployment to SPCS (GPU/realtime); `mv.run_batch(...)` | service endpoint / service function |
| Privileges | `CREATE MODEL` on the schema; `USAGE` = warehouse inference; `READ` = SPCS inference + metadata | `CREATE COMPUTE POOL`, `BIND SERVICE ENDPOINT`… (D3) |

Note: models from ML Functions (FORECAST…) are not in the registry. Fine-tuned Cortex models are.

---

## 1.2 Gen AI capabilities in Snowflake

### 1.2.1 Prompting: PROMPT, AI_COMPLETE (prompt object), Cortex Playground

**PROMPT** (Preview, all accounts) — builds an object for AI functions, **does not format the string itself**.
```sql
PROMPT('<template_string>', <expr_1> [, <expr_2>, ...])
-- returns OBJECT {template: '...', args: [...]}
```
- Placeholders `{0}`, `{1}` … numbered from 0; `{0}` = the first expression.
- A placeholder without an expression = **error**; extra expressions are OK.
- Arguments: anything convertible to a string (VARCHAR, NUMBER) or **FILE** (from `TO_FILE`).

**AI_COMPLETE (prompt object)** — multimodal variant:
```sql
AI_COMPLETE(<model>, <prompt_object> [, <model_parameters>])
```
- `model_parameters`: `temperature` (0–1, default 0), `top_p` (0–1, default 0), `max_tokens` (default 4096), `guardrails` (TRUE/FALSE, default FALSE = Cortex Guard).
- **`response_format` (structured output) is NOT available in the prompt-object variant** → use the single-string variant (D2).
- Files: images (.jpg .jpeg .png .gif .webp; max 10 MB, Claude 3.75 MB), documents (Claude, Gemini), audio/video (Gemini only). The stage must use **server-side encryption** (client-side is not supported).

```sql
-- two images
SELECT AI_COMPLETE('claude-sonnet-4-6',
  PROMPT('Are both image {0} and image {1} pictures of cats?',
         TO_FILE('@myimages', 'sleepingcat.png'),
         TO_FILE('@myimages', 'jumpingcat.png'))) AS answer;

-- batch over a table with a FILE column
SELECT AI_COMPLETE('claude-sonnet-4-6',
  PROMPT('Classify the input image {0} in no more than 2 words. Respond in JSON', img_file))
FROM image_table;

-- PROMPT also works with other AI functions
SELECT * FROM reviews
WHERE AI_FILTER(PROMPT('The reviewer enjoyed the restaurant: {0}, Rating: {1}', review, rating));
```

**Cortex Playground** (Preview, "Available to all accounts")
- Snowsight » **AI & ML » AI Studio » Cortex Playground » Try**.
- Choose a warehouse (runs the SQL with COMPLETE) and a model — the dropdown shows **only models available in the account's region**.
- **Compare** = 2 panels: two models, or one model with two settings; **Sync** = same settings.
- Settings: `temperature`, `top_p`, `max_tokens`, **Enable Cortex Guard**.
- Connecting a table: **only 1 text column**, max **100 rows**, filter column, System Prompt.
- **View Code** = SQL with all the settings (for a worksheet, notebook, streams/tasks). Watch out: dynamic tables with COMPLETE **do not support incremental refresh**.
- Privilege: `CORTEX_USER`.

### 1.2.2 AI functions: embeddings, context windows, models and regional availability

**Embeddings** (details in D2): `AI_EMBED(model, text|image)`, legacy `EMBED_TEXT_768` / `EMBED_TEXT_1024`. Role `SNOWFLAKE.CORTEX_EMBED_USER` = embeddings only (least privilege, e.g. for Cortex Search creators).

| Embedding model | Dim | Context | Language |
|---|---|---|---|
| `snowflake-arctic-embed-m-v1.5` (**Cortex Search default**) | 768 | 512 | EN |
| `snowflake-arctic-embed-m` | 768 | 512 | EN |
| `e5-base-v2` | 768 | 512 | EN |
| `snowflake-arctic-embed-l-v2.0` | 1024 | 512 | multilingual |
| `snowflake-arctic-embed-l-v2.0-8k` | 1024 | 8 192 | multilingual |
| `nv-embed-qa-4` | 1024 | 512 | EN |
| `multilingual-e5-large` | 1024 | 512 | multilingual |
| `voyage-multilingual-2` | 1024 | 32 000 | multilingual |

**Context window — rules to know:**
- Input over the context window → **error** (not truncation).
- Output over the limit → **truncated**. Max output = min(model output limit, the rest of the window after the input).
- **Exception: Cortex Search** embedding — text longer than the embedding model's window is **truncated** before embedding (the keyword index uses the full text). Hence chunks ≤ 512 tokens.
- Token counting: `AI_COUNT_TOKENS`.
- Some regions have **smaller windows**: AWS Sydney (llama3.1-8b 16 384; mistral-7b 4 096; SUMMARIZE 4 096), AWS Ireland (llama3.1-8b 16 384; mistral-7b 4 096).

Selected models (AI_COMPLETE, 12/2026):

| Model | Context | Max output |
|---|---|---|
| claude-sonnet-4-6, claude-opus-4-6+ , claude-sonnet-5 | 1 000 000 | 64K–128K |
| claude-sonnet-4-5, claude-haiku-4-5, claude-opus-4-5 | 200 000 | 64 000 |
| openai-gpt-5 / 5.1 / mini / nano | 272 000 | 8 192 |
| openai-gpt-4.1 | 128 000 | 32 000 |
| mistral-large3 | 256 000 | 32 768 |
| mistral-large2, llama3.1-8b/70b, llama3.3-70b, llama4-maverick, qwen3-32b | 128 000 | 8 192 |
| mistral-7b, mixtral-8x7b | 32 000 | 8 192 |
| AI_EXTRACT (`arctic-extract`) | 128 000 | 51 200 |
| AI_CLASSIFY, AI_FILTER (managed) | 128 000 | — |
| AI_SENTIMENT (managed) | 2 048 | — |
| SUMMARIZE (managed) | 32 000 | 4 096 |
| TRANSLATE (managed) | 100 000 | 100 000 |

**Regional availability:**
- AI_COMPLETE natively: AWS us-west-2, us-east-1, Azure East US 2, AWS eu-central-1 (Frankfurt), eu-west-1 (Ireland), eu-west-2 (London), Azure West Europe, AWS Sydney, Tokyo.
- **Many models are available only via cross-region inference.** "The function is in the region" ≠ "every model is in the region".
- Check: `SHOW CORTEX BASE MODELS IN SCHEMA SNOWFLAKE.MODELS;` + the Model availability page.
- A model in **legacy** state: only accounts that already used it can call it, until end-of-life.

### 1.2.3 Cortex Search — multi-index, access control, usage patterns

**Syntax (single-index):**
```sql
CREATE [OR REPLACE] CORTEX SEARCH SERVICE [IF NOT EXISTS] <name>
  ON <search_column>                         -- the text to search in
  [PRIMARY KEY (<col>, ...)]                 -- TEXT columns, unique → cheaper/optimized refresh
  ATTRIBUTES <col1>, <col2>                  -- columns for filters (must be in the source query)
  WAREHOUSE = <wh>                           -- required: materialization, index build, refresh
  TARGET_LAG = '<num> {seconds|minutes|hours|days}'   -- required
  [EMBEDDING_MODEL = '<model>']              -- default snowflake-arctic-embed-m-v1.5; CANNOT be changed (recreate only)
  [REFRESH_MODE = { INCREMENTAL | FULL }]    -- default INCREMENTAL; cannot ALTER
  [INITIALIZE = { ON_CREATE | ON_SCHEDULE }] -- default ON_CREATE (synchronous build); cannot ALTER
  [FULL_INDEX_BUILD_INTERVAL_DAYS = <n>]     -- default 1, only with PRIMARY KEY, soft target
  [REQUEST_LOGGING = { TRUE | FALSE }]       -- default FALSE
  [AUTO_SUSPEND = <seconds>]                 -- default NULL (off), MIN 1800 s (30 min) serving
  [COMMENT = '<text>']
AS <source_query>;
```

**Multi-index** (instead of `ON` + `EMBEDDING_MODEL`):
```sql
CREATE OR REPLACE CORTEX SEARCH SERVICE business_search_service
  TEXT INDEXES name, address                                   -- keyword (lexical) indexes
  VECTOR INDEXES description (model='snowflake-arctic-embed-m-v1.5')  -- managed embedding
  PRIMARY KEY (business_id)
  ATTRIBUTES category
  WAREHOUSE = search_wh
  TARGET_LAG = '1 hour'
AS SELECT business_id, name, address, description, category FROM businesses;
```
VECTOR INDEXES has 3 forms: `col (model='…')` (Snowflake embeds), `col` (your own VECTOR column), `col (query_model='…')` (your own vectors, but Snowflake embeds the query). A column can be both a text index and a vector index.

**RAG example over chunks:**
```sql
CREATE OR REPLACE TABLE docs_chunks AS
SELECT d.doc_id, d.title, d.region, c.value::STRING AS chunk
FROM docs d,
     LATERAL FLATTEN(SNOWFLAKE.CORTEX.SPLIT_TEXT_RECURSIVE_CHARACTER(d.text, 'none', 1500, 200)) c;
ALTER TABLE docs_chunks SET CHANGE_TRACKING = TRUE;

CREATE OR REPLACE CORTEX SEARCH SERVICE kb_search
  ON chunk
  ATTRIBUTES region, title
  WAREHOUSE = search_wh          -- dedicated, max MEDIUM
  TARGET_LAG = '1 day'
  EMBEDDING_MODEL = 'snowflake-arctic-embed-l-v2.0'   -- multilingual (non-English content!)
AS SELECT doc_id, title, region, chunk FROM docs_chunks;
```

**Querying — 3 ways:**
| Way | Note |
|---|---|
| `SNOWFLAKE.CORTEX.SEARCH_PREVIEW('<service>', '<json>')` | **testing/validation only**, not for production apps; string literals only (no batch); higher latency; response max **300 KB** |
| REST `POST /api/v2/databases/{db}/schemas/{schema}/cortex-search-services/{name}:query` | production; response max **10 MB** |
| Python `root.databases[...].schemas[...].cortex_search_services[...].search(query=, columns=, filter=, limit=)` | snowflake Python APIs ≥ 0.8.0 (multi_index_query ≥ 1.6.0) |

```sql
SELECT PARSE_JSON(
  SNOWFLAKE.CORTEX.SEARCH_PREVIEW('kb_db.kb.kb_search',
  '{
     "query": "how to return goods",
     "columns": ["chunk", "title"],
     "filter": {"@and": [ {"@eq": {"region": "CZ"}}, {"@gte": {"created_date": "2026-01-01"}} ]},
     "limit": 5
   }')
)['results'] AS results;
```

Request parameters: `query` (required), `columns` (without them only the search column is returned), `filter`, `limit` (**default 10, max 1000**), `scoring_config`, `scoring_profile` (named via `ALTER … ADD SCORING PROFILE`, overrides scoring_config), `multi_index_query` (SQL/Python).

**Filter operators:** `@eq`, `@contains` (**ARRAY columns only**), `@gte`, `@lte` (NUMERIC, DATE/TIMESTAMP), `@primarykey`; logical `@and`, `@or`, `@not`. You can filter only on **ATTRIBUTES**.

**scoring_config:** `weights` (`texts`, `vectors`, `reranker` — relative weights), `functions.numeric_boosts`, `functions.time_decays` (`column`, `weight`, `limit_hours`, `now`), `"reranker": "none"` turns reranking off (it is on by default).

**Multi-index query:**
```json
{"multi_index_query": {"name": [{"text": "sparkle"}], "description": [{"text": "clothing washing"}]},
 "scoring_config": {"weights": {"texts": 1, "vectors": 4, "reranker": 1}},
 "columns": ["name","address","description"], "limit": 2}
```

**Access control:**
| Action | Requires |
|---|---|
| Create | `SNOWFLAKE.CORTEX_USER` **or** `SNOWFLAKE.CORTEX_EMBED_USER`; `CREATE CORTEX SEARCH SERVICE` on the schema; `SELECT` on the sources; `USAGE` on the warehouse |
| Query | **`USAGE` on the service + DB + schema** (nothing on the source tables!) |
| Suspend/resume | `OPERATE` |
| Refresh history | `MONITOR`, `OPERATE` or `OWNERSHIP` |

**Key point: Search runs with owner's rights** → anyone with USAGE on the service sees the indexed data regardless of their table privileges. Row-level restriction = a filter in the source query or separate services per group.

**Limits and gotchas:**
- Change tracking on all underlying objects (Snowflake tries to enable it itself); time travel retention ≠ 0; `TARGET_LAG` shorter than the retention.
- The source query must meet the **dynamic table incremental refresh** requirements (to prevent runaway embedding cost).
- **5 failed refreshes in a row → indexing is automatically suspended** → `ALTER CORTEX SEARCH SERVICE … RESUME INDEXING`.
- < **400M rows** for optimal serving; **20 QPS / service, 140 QPS / account**; when overloaded **HTTP 429** (backoff).
- **Cloning is not supported**; `CREATE OR REPLACE` is atomic only for metadata (data is unavailable in the meantime).
- Dedicated warehouse **max MEDIUM**.
- Content inspection: `CORTEX_SEARCH_DATA_SCAN`.
- Cost (D3): warehouse (refresh), embedding tokens (only new/changed rows), **serving per GB/month of indexed data even with no queries**, storage; view `CORTEX_SEARCH_DAILY_USAGE_HISTORY`.

```sql
ALTER CORTEX SEARCH SERVICE kb_search SUSPEND SERVING;   -- stops the serving cost
ALTER CORTEX SEARCH SERVICE kb_search RESUME INDEXING;
ALTER CORTEX SEARCH SERVICE kb_search SET TARGET_LAG = '4 hours';
SELECT * FROM TABLE(CORTEX_SEARCH_DATA_SCAN(SERVICE_NAME => 'kb_search'));
GRANT USAGE ON CORTEX SEARCH SERVICE kb_db.kb.kb_search TO ROLE support_app;
```
`SUSPEND/RESUME SERVING` and `INDEXING` are standard ALTER options; the exact syntax of `CORTEX_SEARCH_DATA_SCAN` is **(unverified)**.

**Usage patterns:** RAG chatbot (Search + AI_COMPLETE), tool in a Cortex Agent, **in a semantic view for high-cardinality dimensions** (Analyst finds the right literal value, e.g. a product name), Cortex Knowledge Extensions, Search Playground in AI Studio.

### 1.2.4 Cortex Analyst — semantic views, Autopilot, YAML spec, verified queries, custom instructions

**What it is:** REST API text-to-SQL. Models in order of preference: Claude Sonnet 4.6 → Claude Sonnet 4.5 → OpenAI GPT-4.1 → Arctic Text2SQL R1.5 → a combination of Mistral Large 2 + Llama 3.1 70b. Stateless between requests (multi-turn = send the history).

**Privileges:** `SNOWFLAKE.CORTEX_USER` **or** `SNOWFLAKE.CORTEX_ANALYST_USER`; `SELECT` on the semantic view (with an owner's-rights semantic view you **do not need SELECT on the base tables**); for YAML on a stage READ/WRITE on the stage + SELECT on the tables; USAGE on the Cortex Search services used in the model.
**Enable/disable:** `ALTER ACCOUNT SET ENABLE_CORTEX_ANALYST = FALSE;` (default TRUE, ACCOUNTADMIN).
**Cost:** by the number of **processed messages** (HTTP 200 only) + warehouse for executing the SQL.
**Limits:** only questions answerable by SQL; does not use results of previous SQL; does not generate general business insights; long conversations with changing topics perform worse.

#### Semantic views (recommended) vs. legacy semantic model YAML
| | Semantic view | Legacy YAML semantic model |
|---|---|---|
| Where | schema-level object (metadata) | file on a stage |
| RBAC, sharing, Marketplace | yes (GRANT, listings) | no (only stage privileges) |
| SQL query | `SELECT … FROM SEMANTIC_VIEW(…)` | no |
| In MCP `CORTEX_ANALYST_MESSAGE` | **yes** | **no** |
| Conversion | `SYSTEM$CREATE_SEMANTIC_VIEW_FROM_YAML`, back `SYSTEM$READ_YAML_FROM_SEMANTIC_VIEW` | — |

Concepts: **logical tables** (entities), **relationships** (joins), **facts** (row-level values), **dimensions** (categories/time for group/filter), **metrics** (aggregations), **synonyms** (informative for the LLM, cannot be used as references).

```sql
CREATE OR REPLACE SEMANTIC VIEW sales_db.analytics.sales_sv
  TABLES (
    orders AS sales_db.raw.orders
      PRIMARY KEY (order_id)
      WITH SYNONYMS ('purchases', 'sales orders')
      COMMENT = 'Order headers',
    customers AS sales_db.raw.customers
      PRIMARY KEY (customer_id)
  )
  RELATIONSHIPS (
    orders_to_customers AS orders (customer_id) REFERENCES customers
  )
  FACTS (
    orders.order_amount AS orders.amount
  )
  DIMENSIONS (
    customers.customer_name AS customers.name WITH SYNONYMS = ('client'),
    customers.region AS customers.region,
    orders.order_date AS orders.order_ts
  )
  METRICS (
    orders.total_sales AS SUM(orders.order_amount) COMMENT = 'Revenue incl. VAT',
    orders.order_count AS COUNT(orders.order_id)
  )
  COMMENT = 'Sales analysis'
  AI_SQL_GENERATION 'Fiscal year starts on April 1. Round currency to 2 decimals.'
  AI_QUESTION_CATEGORIZATION 'Reject questions about individual employees and refer users to HR.';

-- SQL query on a semantic view
SELECT * FROM SEMANTIC_VIEW(
  sales_db.analytics.sales_sv
  DIMENSIONS customers.region
  METRICS orders.total_sales
);

GRANT SELECT ON SEMANTIC VIEW sales_db.analytics.sales_sv TO ROLE analyst_role;
SHOW SEMANTIC VIEWS; DESCRIBE SEMANTIC VIEW sales_db.analytics.sales_sv;
SHOW SEMANTIC DIMENSIONS; SHOW SEMANTIC METRICS;
```

**CREATE SEMANTIC VIEW rules to know:**
- **The clause order is fixed**: IMPORTS → TABLES → RELATIONSHIPS → FACTS → DIMENSIONS → METRICS → COMMENT → EXECUTE AS → AI_SQL_GENERATION → AI_QUESTION_CATEGORIZATION → AI_VERIFIED_QUERIES → MAX_STALENESS → TAG → COPY GRANTS.
- Required: at least one of IMPORTS/TABLES **and** at least one of DIMENSIONS/METRICS.
- `PRIVATE` facts/metrics cannot be queried (only used to compute other metrics); dimensions are always public.
- `EXECUTE AS OWNER` (default) vs. `CALLER` (the querying role also needs SELECT on the base tables); cannot be changed via CREATE OR ALTER.
- `WITH CORTEX SEARCH SERVICE <svc> [USING <col>]` on a dimension = Analyst looks up literal values via Search.
- `NON ADDITIVE BY` = semi-additive metric (e.g. account balance).
- Privileges: `CREATE SEMANTIC VIEW` on the schema, `SELECT` on the tables, `REFERENCES` on an imported semantic view; `OWNERSHIP` for CREATE OR ALTER.

#### YAML spec (semantic view / legacy model)
Top level: `name`, `description`, `tables`, `relationships`, `metrics` (derived), `verified_queries`, `module_custom_instructions` (`sql_generation`, `question_categorization`), legacy `custom_instructions`, `execute_as`, `max_staleness`, `tags`.
Table: `name`, `description`, `base_table` (`database`, `schema`, `table`), `primary_key.columns`, `unique_keys`, `dimensions`, `time_dimensions`, `facts`, `metrics`, `filters`.
Column: `name`, `synonyms`, `description`, `expr`, `data_type`, `sample_values`, `is_enum`, `cortex_search_service` (`service`, `literal_column`, `database`, `schema`) — **`cortex_search_service_name` is deprecated**.
Relationship: `name`, `left_table`, `right_table`, `relationship_columns` (`left_column`, `right_column`). **A semantic view does not need `join_type` and `relationship_type`** (the type is inferred) — old legacy models had them (`left_outer`/`inner`, `many_to_one`/`one_to_one`).

```yaml
name: sales_analysis
tables:
  - name: orders
    base_table: {database: sales_db, schema: raw, table: orders}
    primary_key: {columns: [order_id]}
    time_dimensions:
      - name: order_date
        expr: order_ts
        data_type: TIMESTAMP
    facts:
      - name: order_amount
        expr: amount
        data_type: NUMBER
    metrics:
      - name: total_sales
        expr: SUM(orders.order_amount)
  - name: products
    base_table: {database: sales_db, schema: raw, table: products}
    primary_key: {columns: [product_id]}
    dimensions:
      - name: product_name
        expr: name
        data_type: VARCHAR
        cortex_search_service:
          service: product_name_search
          literal_column: name
relationships:
  - name: orders_to_products
    left_table: orders
    right_table: products
    relationship_columns:
      - {left_column: product_id, right_column: product_id}
module_custom_instructions:
  sql_generation: "If no date filter is given, filter to the last 12 months."
  question_categorization: "If the user asks about a product without a type, ask for the product type."
verified_queries:
  - name: sales_last_month
    question: "What were total sales last month?"
    sql: "SELECT SUM(order_amount) FROM __orders WHERE order_date >= DATEADD(month, -1, CURRENT_DATE)"
    verified_by: "Jana Novakova"
    verified_at: 1765900800
    use_as_onboarding_question: true
```
```sql
CALL SYSTEM$CREATE_SEMANTIC_VIEW_FROM_YAML('sales_db.analytics', $$ <yaml> $$);
SELECT SYSTEM$READ_YAML_FROM_SEMANTIC_VIEW('sales_db.analytics.sales_sv');
```
Signature of `SYSTEM$CREATE_SEMANTIC_VIEW_FROM_YAML` (3rd argument `verify_only`) **(unverified in detail)**.

#### Verified Query Repository (VQR)
- Pairs of **question + verified SQL** (`name`, `question`, `sql` required; `verified_at` epoch seconds, `verified_by`, `use_as_onboarding_question` optional).
- The SQL uses **logical names** from the semantic model; logical tables have the prefix **`__`** (`__orders`).
- When a question is similar to a verified query, Analyst uses it → the response contains `confidence.verified_query_used` (otherwise `null`).
- `use_as_onboarding_question` / `ONBOARDING_QUESTION TRUE` = suggested questions for new users.
- **Verified Query Suggestions** in Snowsight propose new VQs from user behavior / query history.
- In DDL: `AI_VERIFIED_QUERIES ( name AS ( QUESTION '…' [VERIFIED_AT n] [ONBOARDING_QUESTION TRUE] [VERIFIED_BY '…'] SQL '…' ) )`.

#### Custom instructions
| Where | What it does | Example |
|---|---|---|
| `module_custom_instructions.sql_generation` / `AI_SQL_GENERATION` | how to write SQL (format, default filters, calculations) | "Round to 2 decimals", "no date → last year", "percentages × 100" |
| `module_custom_instructions.question_categorization` / `AI_QUESTION_CATEGORIZATION` | classifies the question before SQL generation (reject a topic, ask for clarification) | "Reject questions about users, refer to the admin" |
| legacy `custom_instructions` | = sql_generation, **migrate** | |

In an Agent, use natural language instead of keywords such as `UNCLEAR` (those work only when calling the Analyst API directly).

#### Semantic View Autopilot
- AI guide in Snowsight: **Workspaces » Add new » Semantic View** (then fine-tune in **Semantic Studio**).
- Inputs: a description in business language; optionally **example questions + SQL** (invalid ones are discarded, valid ones → verified queries; CSV question/SQL), **Tableau** (TWB, TWBX, TDS, TDSX — must have a direct Snowflake connection, not a published data source), **Power BI** (.pbit, .pbix), **YAML** (including legacy); tables (recommended < 10 for the first view), columns (recommended ≤ 50), sample values, AI descriptions.
- **Query history** of the role creating the view → suggestions for relationships and verified queries (appear within a few minutes).
- Privileges: `CREATE SEMANTIC VIEW` on the schema, USAGE on DB/schema, SELECT on the tables; Tableau/Power BI additionally need write on a stage (+ `CREATE VIEW` if the Tableau file contains Custom SQL/unions). Dashboard import needs `claude-sonnet-4-6`/`4-5` (also via cross-region).
- Alternative: **CoCo** generates the YAML conversationally with diffs.

#### Cortex Analyst REST API
```bash
curl -X POST "https://$ACCOUNT_URL/api/v2/cortex/analyst/message" \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" \
  -d '{
    "messages": [{"role": "user", "content": [{"type": "text", "text": "Revenue by region for 2026?"}]}],
    "semantic_view": "SALES_DB.ANALYTICS.SALES_SV",
    "stream": false
  }'
```
- Exactly one of: `semantic_model_file` (`@db.sch.stage/file.yaml`), `semantic_model` (inline YAML), `semantic_view`, `semantic_models` (array → Analyst picks the best fit, the response contains `semantic_model_selection`).
- Roles in messages: `user` and `analyst` (history for multi-turn).
- Response: `request_id`, `message.content[]` of types **`text`**, **`sql`** (`statement`, `confidence.verified_query_used`), **`suggestions`** (only for an ambiguous question, **mutually exclusive with `sql`**); `warnings`, `response_metadata` (`model_names`, `cortex_search_retrieval`, `question_category`).
- Streaming (`stream: true`, SSE): `status`, `message.content.delta`, `error`, `warnings`, `response_metadata`, `done`.
- Feedback: `POST /api/v2/cortex/analyst/feedback` with `request_id`, `positive` (bool), `feedback_message` → Snowsight Monitoring tab.
- Analyst **does not execute the SQL** — the client runs it (an Agent runs it via `execution_environment`).

### 1.2.5 Cortex Agents

**Orchestration:** plan → tool use → reflect → respond (a loop within a single request); **threads** keep the context; monitoring (threads, logs, traces), feedback, evaluation.

**Tools:**
| Tool | `type` | Note |
|---|---|---|
| Cortex Analyst | `cortex_analyst_text_to_sql` | `semantic_view` or `semantic_model_file` (exactly one) + `execution_environment` (warehouse) |
| Cortex Search | `cortex_search` | `search_service`, `max_results`, `filter`, `id_column`, `title_column` |
| Custom tools | `generic` | stored procedure / UDF (`type: procedure|function`, `identifier`, `execution_environment`) |
| Web search | `web_search` | must be enabled on the account (AI/ML » Agents » Settings, ACCOUNTADMIN) |
| Data to Chart | — | available **by default** |
| Code execution | — | Python in a sandbox |
| Analytical search | — | Public Preview, aggregations over large document collections |
| MCP connectors | `mcp_servers` in the spec | tools of remote MCP servers |
| Agent skills, agent toolsets | — | bundles of instructions/scripts; references to other agents |

**Agent object (`CREATE AGENT`)** — schema-level; permanent / `TEMPORARY` (session, does not need CREATE AGENT) / `SECURE` (spec hidden from non-owner roles). Spec max **100,000 bytes**. Recommended model: **`auto`**.

```sql
CREATE OR REPLACE AGENT sales_db.agents.sales_assistant
  COMMENT = 'Sales + policy assistant'
  PROFILE = '{"display_name": "Sales Assistant", "color": "blue"}'
  FROM SPECIFICATION
  $$
  models:
    orchestration: auto
  orchestration:
    tool_not_accessible: accept        # accept (default) | reject | legacy
    budget:
      seconds: 60
      tokens: 16000
  instructions:
    response: "Answer concisely in Czech and cite the source document."
    orchestration: "Use SalesAnalyst for numbers and PolicySearch for policy documents."
    sample_questions:
      - question: "What were sales by region last quarter?"
  tools:
    - tool_spec:
        type: "cortex_analyst_text_to_sql"
        name: "SalesAnalyst"
        description: "Sales metrics by region, product and date"
    - tool_spec:
        type: "cortex_search"
        name: "PolicySearch"
        description: "Searches internal sales policies"
  tool_resources:
    SalesAnalyst:
      semantic_view: "sales_db.analytics.sales_sv"
      execution_environment:
        type: "warehouse"
        warehouse: "AI_WH"
    PolicySearch:
      search_service: "kb_db.kb.kb_search"
      max_results: 5
      id_column: "DOC_ID"
      title_column: "TITLE"
  $$;

GRANT USAGE ON AGENT sales_db.agents.sales_assistant TO ROLE sales_users;
```

**REST:**
- with an object: `POST /api/v2/databases/{db}/schemas/{schema}/agents/{name}:run`
- without an object: `POST /api/v2/cortex/agent:run` (you send `models`, `instructions`, `orchestration`, `tools`, `tool_resources` in every request)
- body: `messages`, `thread_id` + `parent_message_id` (0 for the first message), `tool_choice` (`auto|required|tool`), `stream`, `thinking_effort`…
- SSE events: `response.text.delta`, `response.thinking.delta`, `response.tool_use`, `response.tool_result`, `response.table`, `response.chart`, `response`, `error`, `metadata`, `done`.

```bash
curl -X POST "https://$ACCOUNT_URL/api/v2/databases/SALES_DB/schemas/AGENTS/agents/SALES_ASSISTANT:run" \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" -H "Accept: text/event-stream" \
  -d '{"messages":[{"role":"user","content":[{"type":"text","text":"Top 5 customers in Q3?"}]}]}'
```

**Privileges:** calling = `SNOWFLAKE.CORTEX_USER` **or** `SNOWFLAKE.CORTEX_AGENT_USER` + `USAGE` on the agent + privileges on the tool objects (USAGE on the search service, SELECT on the semantic view and its tables for agents, USAGE on the procedure, warehouse). Creating = `CREATE AGENT` on the schema. If the role lacks access to some tool, the run continues with the available ones (`tool_not_accessible: accept`). Permissions are determined from the Snowflake context of the request (the caller's role), not from the agent owner.
**Limits:** 1,000 req/min per account (burst 500), shared by all agents; each `agent:run` = 1 request; HTTP 429. The Cortex Agents API **cannot be called from Streamlit in Snowflake with the warehouse runtime** → use the container runtime.
**Cost:** orchestration per token, Analyst per token, Search (index size × time persisted / serving), custom tools (warehouse), web search/code exec/MCP connectors/agent skills extra. Control: orchestration **budget** (seconds/tokens), resource budgets, per-user quotas.
**Region:** commercial + US gov (with `CORTEX_ENABLED_CROSS_REGION`); not available in Azure US Gov Virginia (non-FedRAMP High).

### 1.2.6 Snowflake Intelligence = Snowflake CoWork
- A ready-made agentic application with a conversational UI for business users over structured and unstructured data; **powered by the Cortex Agent API** (the orchestrator picks Analyst / Search / custom tools).
- Access: **`https://ai.snowflake.com`**; private connectivity `https://si-<org>-<acct>.snowflakecomputing.com`; in Snowsight AI & ML » Agents » "Preview in Snowflake CoWork".
- Features: charts (Vega-Lite), **Deep Research** (up to ~10 min), extended thinking, **memory** (`ENABLE_AGENT_MEMORY` default TRUE), **file upload: max 5 files, each < 50 MB**, automations, user skills, document generation, MCP connectors, mobile (iOS GA, Android preview).
- **Uploaded files are saved automatically to the user's stage (personal stage)**, accessible within the same thread, governed as customer data; they are cleaned up automatically when the thread is deleted or its TTL expires. Accepted types: PDF, TXT, Markdown, Word, Excel, CSV, PowerPoint, JSON, common image formats.
- Governance: queries run **with the user's privileges** (default role) → RBAC, masking, row access policies apply.

**Snowflake Intelligence object** (optional, max 1 per account) — controls which agents are visible in CoWork:
```sql
USE ROLE ACCOUNTADMIN;
CREATE SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT;   -- Snowsight also creates it on its own
ALTER SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT ADD AGENT sales_db.agents.sales_assistant;
ALTER SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT DROP AGENT sales_db.agents.old_agent;
SHOW SNOWFLAKE INTELLIGENCES;

GRANT CREATE SNOWFLAKE INTELLIGENCE ON ACCOUNT TO ROLE ai_admin;          -- ACCOUNTADMIN has it by default
GRANT USAGE  ON SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT TO ROLE PUBLIC;
GRANT MODIFY ON SNOWFLAKE INTELLIGENCE SNOWFLAKE_INTELLIGENCE_OBJECT_DEFAULT TO ROLE ai_admin;  -- add/drop agents
GRANT USAGE ON AGENT sales_db.agents.sales_assistant TO ROLE sales_users;
```
- The object exists → only added agents are visible (others only via a direct link / in Snowsight). It does not exist → the user sees all agents they have privileges on.
- **Legacy:** agents in the schema `SNOWFLAKE_INTELLIGENCE.AGENTS` — a **deprecated** way to control visibility (still works; migrate via `ADD AGENT SNOWFLAKE_INTELLIGENCE.AGENTS.<name>`). Older questions still treat this approach as correct!
- **The user must have a default role and a default warehouse.**
- Cost: resource budgets on the CoWork object, per-user quotas; CoWork agent requests have their own rate limit.

### 1.2.7 Cross-region inference: CORTEX_ENABLED_CROSS_REGION
```sql
USE ROLE ACCOUNTADMIN;                                         -- ACCOUNTADMIN only (not ORGADMIN)
ALTER ACCOUNT SET CORTEX_ENABLED_CROSS_REGION = 'AWS_EU';      -- account level only (not user/session)
ALTER ACCOUNT SET CORTEX_ENABLED_CROSS_REGION = 'AWS_US,AWS_EU';
ALTER ACCOUNT SET CORTEX_ENABLED_CROSS_REGION = 'ANY_REGION';
ALTER ACCOUNT SET CORTEX_ENABLED_CROSS_REGION = 'DISABLED';
SHOW PARAMETERS LIKE 'CORTEX_ENABLED_CROSS_REGION' IN ACCOUNT;
```
| Value | Meaning |
|---|---|
| `DISABLED` | home region only — strictest residency, fewest models |
| `ANY_REGION` | any region and cloud — most models and capacity |
| `AWS_GLOBAL`, `AZURE_GLOBAL`, `GCP_GLOBAL` | within the given cloud |
| `AWS_US`, `AWS_EU`, `AWS_APJ`, `AWS_JP`, `AWS_AU`, `AWS_IN`, `AWS_KR`, `AWS_UK`, `AWS_CA`, `AZURE_US`, `AZURE_EU`, `GCP_US` | geography; can be combined with commas |

- **Default:** historically `DISABLED` (that is the answer in older questions). Docs 12/2026: new organizations in commercial regions after 9 Mar 2026 = `ANY_REGION`; other accounts inherit the geography of the same cloud (e.g. `AWS_US`). For residency, set it explicitly.
- The home region is tried first; otherwise routing goes to the allowed regions.
- **Data is not stored in the target region** (prompt/response only in transit); customer data stays in the home region.
- **Credits are billed in the requesting region; no egress charges.**
- Same cloud: the provider's private backbone; cross-cloud: public internet with mTLS.
- Latency depends on infrastructure → test it.
- Gov regions: set `AWS_US`; DoD and FedRAMP High Plus do not route to each other.
- **Not supported:** cross-region inference of fine-tuned models (replicate the model); Cortex Search cross-region not in all regions.
- Used by: AI functions, Analyst, Agents, CoCo, CoWork, REST API.

### 1.2.8 REST APIs
| API | Endpoint | Note |
|---|---|---|
| Chat Completions (OpenAI-compatible) | `POST /api/v2/cortex/v1/chat/completions` | OpenAI SDK; `model`, `messages`, `max_completion_tokens` (default 4096, `max_tokens` deprecated), `temperature`, `top_p`, `stream` (default false), `tools`, `tool_choice`, `response_format` (json_schema) |
| Messages (Anthropic-compatible) | `POST /api/v2/cortex/v1/messages` | Claude only; header `anthropic-version: 2023-06-01` |
| Responses (preview) | `POST /api/v2/cortex/v1/responses` | OpenAI models on AWS |
| Complete (older) | `POST /api/v2/cortex/inference:complete` | equivalent of COMPLETE; SSE streaming |
| Embed | `POST /api/v2/cortex/inference:embed` | separate page "Vector embedding API", path (unverified) |
| Cortex Analyst | `POST /api/v2/cortex/analyst/message`, `/feedback` | |
| Cortex Search | `POST /api/v2/databases/{db}/schemas/{s}/cortex-search-services/{name}:query` | |
| Cortex Agents | `…/agents/{name}:run`, `POST /api/v2/cortex/agent:run`, threads API | |
| Managed MCP server | `…/mcp-servers/{name}` | |

- **Auth:** `Authorization: Bearer <token>` — **PAT**, **key-pair JWT**, **OAuth**; optionally `X-Snowflake-Authorization-Token-Type: KEYPAIR_JWT | OAUTH | PROGRAMMATIC_ACCESS_TOKEN` (otherwise inferred).
- **Privileges:** the user's **default role** must have `SNOWFLAKE.CORTEX_USER` or `SNOWFLAKE.CORTEX_REST_API_USER` (the latter is **not** granted to PUBLIC and cannot be granted directly to a user). Model access changes take effect after ~5 min.
- Rate limits per account and model (TPM/RPM), HTTP 429; view `CORTEX_REST_API_RATE_LIMIT_POLICIES`; usage `CORTEX_REST_API_USAGE_HISTORY`.
- Status codes: 400, 402 (budget), 403, 429, 503 (timeout → retry with backoff).
- The docs recommend **Cortex AI Gateway** for new workloads **(details unverified)**.

```bash
curl -X POST "https://$ACCOUNT_URL/api/v2/cortex/v1/chat/completions" \
  -H "Authorization: Bearer $PAT" -H "Content-Type: application/json" \
  -d '{"model":"claude-sonnet-4-6","messages":[{"role":"user","content":"Summarize in 1 sentence: ..."}],"max_completion_tokens":200}'
```

### 1.2.9 MCP — Snowflake-managed MCP server, MCP connectors, CoCo CLI MCP

**Direction is the key:**
| | Snowflake-managed MCP server | MCP connectors (External MCP server) | CoCo CLI MCP |
|---|---|---|---|
| Direction | **external client → Snowflake** (Claude, Cursor… call Snowflake tools) | **Snowflake agent → external server** (Jira, GitHub…) | CoCo CLI → any MCP server |
| Object | `CREATE MCP SERVER … FROM SPECIFICATION $$…$$` | `CREATE API INTEGRATION … API_PROVIDER = external_mcp` + `CREATE EXTERNAL MCP SERVER` | `~/.snowflake/cortex/mcp.json`, `cortex mcp add` |
| Auth | OAuth 2.0 (default; confidential or public+PKCE), External OAuth, PAT; **no DCR** | **OAuth only** (`OAUTH_DYNAMIC_CLIENT` = DCR, or `OAUTH2`) | stdio/env, headers, OAuth (DCR) |

**Managed MCP server:**
```sql
CREATE OR REPLACE MCP SERVER ai_db.mcp.sales_mcp
  FROM SPECIFICATION $$
  tools:
    - name: "sales-agent"
      type: "CORTEX_AGENT_RUN"
      identifier: "sales_db.agents.sales_assistant"
      title: "Sales agent"
      description: "Governed answers about sales"
    - name: "kb-search"
      type: "CORTEX_SEARCH_SERVICE_QUERY"
      identifier: "kb_db.kb.kb_search"
      description: "Search internal knowledge base"
    - name: "sales-analyst"
      type: "CORTEX_ANALYST_MESSAGE"
      identifier: "sales_db.analytics.sales_sv"
      description: "Text-to-SQL over sales semantic view"
    - name: "run-sql"
      type: "SYSTEM_EXECUTE_SQL"
      description: "Read-only SQL"
      config:
        read_only: true
        warehouse: "AI_WH"
    - name: "get-stock"
      type: "GENERIC"
      identifier: "ops_db.tools.get_stock"
      description: "Stock level for SKU"
      config:
        type: "function"
        warehouse: "AI_WH"
        input_schema:
          type: "object"
          properties:
            sku: {type: "string", description: "SKU code"}
  $$;
GRANT USAGE ON MCP SERVER ai_db.mcp.sales_mcp TO ROLE mcp_client_role;
-- endpoint: https://<account-with-hyphens>.snowflakecomputing.com/api/v2/databases/AI_DB/schemas/MCP/mcp-servers/SALES_MCP
```
- Tool types: `CORTEX_AGENT_RUN`, `CODING_AGENT` (no identifier), `CORTEX_SEARCH_SERVICE_QUERY`, `CORTEX_ANALYST_MESSAGE` (**semantic views only**), `SYSTEM_EXECUTE_SQL` (`read_only` default true, `query_timeout`, `warehouse`), `GENERIC` (UDF/procedure).
- **No ALTER** → `CREATE OR REPLACE` (drops the grants → re-grant in the same script).
- Privileges: `CREATE MCP SERVER` (schema), `OWNERSHIP` (changes), `MODIFY` (describe/drop, **not** tools/list and tools/call), **`USAGE`** (connect, list, call) + privileges on the underlying objects (USAGE on search, **SELECT on the semantic view**, USAGE on agent/UDF); SQL execution additionally needs CORTEX_USER/CORTEX_AGENT_USER + warehouse. Access to the server ≠ access to the tools.
- Protocol `2025-11-25`; **only tools** are supported (`initialize`, `ping`, `tools/list`, `tools/call`, `notifications/progress`); **not** resources, prompts, roots, sampling. `tools/call` as SSE since 20 Aug 2026; timeout 15 min.
- Limits: **50 tools / server**, recursion depth **10**, response 250 KB (generic/SQL), hostname with **hyphens, not underscores**; not replicated in failover groups.
- Snowflake recommendation: expose **a single Cortex Agent** as a tool and do not put SQL execution on the same server.

**MCP connectors:**
```sql
CREATE API INTEGRATION jira_mcp_int
  API_PROVIDER = external_mcp
  API_ALLOWED_PREFIXES = ('https://mcp.atlassian.com/')
  API_USER_AUTHENTICATION = (TYPE = OAUTH_DYNAMIC_CLIENT OAUTH_RESOURCE_URL = 'https://mcp.atlassian.com/v1/sse')
  ENABLED = TRUE;

CREATE EXTERNAL MCP SERVER ai_db.mcp.jira
  WITH DISPLAY_NAME = 'Jira'
  URL = 'https://mcp.atlassian.com/v1/sse'
  API_INTEGRATION = jira_mcp_int;

ALTER AGENT sales_db.agents.sales_assistant ADD MCP_SERVER = 'ai_db.mcp.jira';
GRANT USAGE ON EXTERNAL MCP SERVER ai_db.mcp.jira TO ROLE sales_users;
GRANT USAGE ON INTEGRATION jira_mcp_int TO ROLE sales_users;
```
- Prebuilt: **Atlassian, GitHub, Glean, Linear, Salesforce**; otherwise custom.
- Privileges: `CREATE EXTERNAL MCP SERVER` (schema); `USAGE` on the server **and** on the API integration.
- The user gives OAuth consent: in CoWork (Connectors » Connect) or via `SYSTEM$START_USER_OAUTH_FLOW` / `SYSTEM$FINISH_OAUTH_FLOW` with the agent:run API.
- A disabled integration immediately invalidates tokens; you cannot create a server on a disabled integration. Snowflake does not vouch for external servers. GA (announced with CoWork, 6/2026).

### 1.2.10 Cortex Knowledge Extensions (CKE)
- **CKE = a Cortex Search Service shared via the Snowflake Marketplace** (public / private / organizational listing).
- Provider: data into a table → Cortex Search Service → listing; query monitoring in Provider Studio. Consumer: uses it in the Cortex Agent API, CoWork, Search Playground → RAG with **citations and attribution** (column `SOURCE_URL`).
- **Content protection:** the provider sets a threshold — what share of the corpus a consumer may retrieve in a rolling 24 h window (then it is blocked).
- Region: wherever Cortex Search is available; a consumer sees only CKEs in their region; the provider can enable **auto-fulfillment** (replication to other regions).
- Cost: the **provider** pays for Search hosting (indexing, serving, replication); the **consumer** pays the provider (if paid) + Cortex Agent.
- Limits: **usage-based billing not supported**; incompatible with Egress Cost Optimizer (turns it off); turning off serving breaks consumers.

---

## Checklist and common traps

- [ ] **Search vs Analyst vs Agent vs AI_COMPLETE**: unstructured text → Search; numbers/SQL → Analyst; combination + actions → Agent; batch transformation → AI functions.
- [ ] Cortex Search runs with **owner's rights**; the querying role only needs **USAGE on service + DB + schema**.
- [ ] Search: **change tracking**, default model `snowflake-arctic-embed-m-v1.5`, `EMBEDDING_MODEL`/`REFRESH_MODE`/`INITIALIZE` **cannot be ALTERed**, chunk ≤ **512 tokens**, `limit` default 10 / max 1000, `@contains` for ARRAY only, `AUTO_SUSPEND` min 1800 s, 5 failures → suspend indexing, warehouse ≤ MEDIUM.
- [ ] `SEARCH_PREVIEW` = testing only (300 KB), production = REST/Python (10 MB).
- [ ] Analyst endpoint `/api/v2/cortex/analyst/message`; **exactly one** of `semantic_view` / `semantic_model_file` / `semantic_model` / `semantic_models`; `sql` and `suggestions` are mutually exclusive; Analyst **does not execute** SQL.
- [ ] Analyst role: `CORTEX_USER` **or** `CORTEX_ANALYST_USER`; disable with `ENABLE_CORTEX_ANALYST`; billing per message.
- [ ] Semantic view: fixed clause order, `PRIVATE` metrics, `AI_SQL_GENERATION` vs `AI_QUESTION_CATEGORIZATION`, `AI_VERIFIED_QUERIES`, `SELECT ON SEMANTIC VIEW` to query.
- [ ] Verified queries: logical names with the `__` prefix, `use_as_onboarding_question`, `confidence.verified_query_used`.
- [ ] Custom instructions: `module_custom_instructions.sql_generation` (format, default filters) vs `question_categorization` (rejection, clarification); legacy `custom_instructions`.
- [ ] Autopilot: Tableau/Power BI/YAML/SQL examples + query history → suggestions for relationships and verified queries.
- [ ] Agent: `CREATE AGENT … FROM SPECIFICATION $$ yaml $$`; `models.orchestration: auto`; tool types `cortex_analyst_text_to_sql`, `cortex_search`, `generic`; `tool_resources` key = tool name; budget; `CORTEX_AGENT_USER` = least privilege; 2 endpoints (with object / without).
- [ ] Agents API does not work from the **SiS warehouse runtime**.
- [ ] CoWork (ex-Intelligence): `ai.snowflake.com`, `CREATE SNOWFLAKE INTELLIGENCE` + `ALTER … ADD AGENT`, `MODIFY` for management, **default role + default warehouse** on the user, legacy `SNOWFLAKE_INTELLIGENCE.AGENTS`, upload of 5 files < 50 MB, runs with the user's privileges.
- [ ] `CORTEX_ENABLED_CROSS_REGION`: **ACCOUNTADMIN**, `ALTER ACCOUNT`, values, billing in the requesting region, no egress, data not stored; fine-tuned models not cross-region.
- [ ] Context window: input over the limit → **error**; output → truncation; Search embedding → truncation.
- [ ] PROMPT `{0}` placeholders, missing arg = error; prompt-object AI_COMPLETE has no `response_format`.
- [ ] Playground: AI & ML » AI Studio, Compare = 2 panels, 1 column / 100 rows, View Code, Cortex Guard.
- [ ] Fine-tuning: `prompt`/`completion`, `llama3.1-8b`, `max_epochs` 1–10, `CREATE MODEL` privilege, result in the Model Registry, no cross-region, deprecation Q1 2027.
- [ ] Managed MCP: tool types, **tools only**, `USAGE ON MCP SERVER` + privileges on objects, no ALTER, 50 tools, hostname with hyphens, `CORTEX_ANALYST_MESSAGE` semantic views only.
- [ ] MCP connectors: `API_PROVIDER = external_mcp`, `CREATE EXTERNAL MCP SERVER`, OAuth only, USAGE on server and integration.
- [ ] CoCo CLI: `cortex`, `cortex mcp add … --transport http`, `~/.snowflake/cortex/mcp.json`, `/mcp`, `-p` headless, `--bypass`; in Snowsight `CORTEX_USER`/`CORTEX_AGENT_USER` + `CORTEX_CODE_SNOWSIGHT_DAILY_EST_CREDIT_LIMIT_PER_USER` > 0.
- [ ] REST: Bearer PAT/JWT/OAuth; the **default role** needs `CORTEX_USER` or `CORTEX_REST_API_USER`.
- [ ] CKE = Search service via the Marketplace; provider pays for hosting; content protection via a 24 h threshold; citations via `SOURCE_URL`.
- [ ] Model Registry `log_model` + `target_platforms`; SPCS for GPU / custom containers; `MODEL(...)!PREDICT`.


## Sources (docs.snowflake.com, verified 17 Dec 2026)
- Cortex Search overview: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-search/cortex-search-overview
- CREATE CORTEX SEARCH SERVICE: https://docs.snowflake.com/en/sql-reference/sql/create-cortex-search
- Query Cortex Search: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-search/query-cortex-search-service
- Cortex Analyst: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst
- Cortex Analyst REST API: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/rest-api
- Verified Query Repository: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/verified-query-repository
- Custom instructions: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/custom-instructions
- Semantic views overview: https://docs.snowflake.com/en/user-guide/views-semantic/overview
- CREATE SEMANTIC VIEW: https://docs.snowflake.com/en/sql-reference/sql/create-semantic-view
- Semantic view YAML spec: https://docs.snowflake.com/en/user-guide/views-semantic/semantic-view-yaml-spec
- Semantic View Autopilot: https://docs.snowflake.com/en/user-guide/views-semantic/autopilot
- Querying semantic views: https://docs.snowflake.com/en/user-guide/views-semantic/querying
- Cortex Agents: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents
- CREATE AGENT: https://docs.snowflake.com/en/sql-reference/sql/create-agent
- Agents run API: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-run
- Snowflake CoWork overview: https://docs.snowflake.com/en/user-guide/snowflake-cortex/snowflake-intelligence
- CoWork getting started: https://docs.snowflake.com/en/user-guide/snowflake-cortex/snowflake-intelligence/getting-started
- CoWork access/settings: https://docs.snowflake.com/en/user-guide/snowflake-cortex/snowflake-intelligence/deploy-agents
- Cross-region inference: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cross-region-inference
- Models & regional availability: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql-regional-availability
- Cortex AI Functions: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql
- AI_COMPLETE (prompt object): https://docs.snowflake.com/en/sql-reference/functions/ai_complete-prompt-object
- PROMPT: https://docs.snowflake.com/en/sql-reference/functions/prompt
- Cortex Playground: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-playground
- Cortex REST API: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-rest-api
- Snowflake-managed MCP server: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-mcp
- MCP connectors: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-agents-mcp-connectors
- Cortex Knowledge Extensions: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-knowledge-extensions/cke-overview
- Cortex Fine-tuning: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-finetuning
- FINETUNE CREATE: https://docs.snowflake.com/en/sql-reference/functions/finetune-create
- CoCo overview: https://docs.snowflake.com/en/user-guide/cortex-code/cortex-code
- CoCo in Snowsight: https://docs.snowflake.com/en/user-guide/cortex-code/cortex-code-snowsight
- CoCo CLI reference: https://docs.snowflake.com/en/user-guide/cortex-code/cli-reference
- CoCo CLI MCP: https://docs.snowflake.com/en/user-guide/cortex-code/cortex-code-mcp
- Copilot inline: https://docs.snowflake.com/en/user-guide/snowflake-copilot-inline
- Model Registry: https://docs.snowflake.com/en/developer-guide/snowflake-ml/model-registry/overview
- CoWork/CoCo rename: https://www.snowflake.com/en/blog/snowflake-cowork-personal-work-agent/
