# Domain 2.1–2.2: AI Functions and Data Analysis (GES-C02)

> The whole domain 2.0 weighs 38 %, and 2.1 and 2.2 make up most of it. Verified against docs.snowflake.com as of 17 Dec 2026. Anything that could not be verified is marked **(unverified)**.
> Related material: products and overview in `01-overview.md`, chat apps, pipelines and SPCS in `02b-apps-pipelines-models.md`, RBAC and cost in `03-governance.md`, documents in depth in `04-document-processing.md`.

---

## 0. Common rules for all AI functions

Rules that hold across functions:

| Topic | Rule |
|---|---|
| **Access** | The role needs the database role `SNOWFLAKE.CORTEX_USER` (or the newer `SNOWFLAKE.AI_FUNCTIONS_USER`) and the account-level privilege `USE AI FUNCTIONS`. For embeddings `SNOWFLAKE.CORTEX_EMBED_USER` is enough (AI_EMBED, Cortex Search). Details in `03-governance.md`. |
| **Errors** | In a multi-row query, AI_* functions return **NULL** only for the failing row on error, and the query completes. The optional last argument `return_error_details => TRUE` returns an OBJECT `{value, error}` (one of the two is NULL). Exception: **AI_REDACT** fails the whole query by default (see below). |
| **Throughput vs. latency** | AI functions in SQL are optimized for **throughput** (batches over tables). For latency-sensitive applications Snowflake recommends the **REST API** (Complete, Embed, Agents). |
| **Warehouse** | Warehouse size does not speed up LLM inference. Recommendation: **no larger than MEDIUM** (stated explicitly in the docs for AI_EXTRACT and Cortex Search). |
| **Cost** | Billed per **token** (input + output for generative functions; input only for embeddings). Vector functions (VECTOR_COSINE_SIMILARITY…) **cost no tokens**. |
| **FILE from a stage** | AI functions **do not work** on a FILE from: an internal stage with `ENCRYPTION = (TYPE = 'SNOWFLAKE_FULL')`, an external stage with client-side encryption (`AWS_CSE`, `AZURE_CSE`), **user stage (`@~`) and table stage (`@%t`)**, a stage with a quoted name. Use an internal stage with `TYPE = 'SNOWFLAKE_SSE'`. |
| **Language** | Most functions work best with English text; specific exceptions are listed per function. |
| **Cross-region** | If a model is not available in your region, enable `CORTEX_ENABLED_CROSS_REGION` (account parameter, ACCOUNTADMIN). Fine-tuned models **do not support** cross-region. Details in `01-overview.md`. |
| **Legacy** | The `SNOWFLAKE.CORTEX.*` functions (COMPLETE, TRY_COMPLETE, CLASSIFY_TEXT, EXTRACT_ANSWER, SENTIMENT, ENTITY_SENTIMENT, SUMMARIZE, TRANSLATE, EMBED_TEXT_768/1024, PARSE_DOCUMENT, COUNT_TOKENS) are legacy; the docs for TRY_COMPLETE and EXTRACT_ANSWER state a planned retirement **by the end of 2026**. |

---

## 1. AI_COMPLETE

**Purpose:** general-purpose generative function (LLM). Prompt → text, or structured JSON. Successor of `SNOWFLAKE.CORTEX.COMPLETE`. GA (11/2025).

### 1.1 Three syntax forms

```sql
-- (a) Single string
AI_COMPLETE( <model>, <prompt> [, <model_parameters> ] [, <response_format> ] [, <show_details> ] [, <return_error_details> ] )

-- (b) Single file
AI_COMPLETE( <model>, <predicate/prompt>, <file> [, <model_parameters> ] ... )

-- (c) Prompt object (text + 1..n files)
AI_COMPLETE( <model>, PROMPT('... {0} ... {1}', <expr0>, <expr1>) [, <model_parameters> ] )
```

Can be called **positionally or with named arguments** (`model => ..., prompt => ...`).

### 1.2 Parameters

| Parameter | Type | Meaning / default |
|---|---|---|
| `model` | STRING | Model name (`'claude-sonnet-4-5'`, `'llama3.3-70b'`, `'mistral-large2'`, `'openai-gpt-5'`…), a fine-tuned model, or an SPCS inference service (BYOM, open preview). Available models: `SHOW CORTEX BASE MODELS` / the Model availability page. |
| `prompt` | STRING or PROMPT object | Prompt text. |
| `model_parameters` | OBJECT | `temperature` 0–1, **default 0**; `top_p` 0–1, **default 0**; `max_tokens` **default 4096** (legacy COMPLETE max 8192); `guardrails` TRUE/FALSE, **default FALSE** (Cortex Guard). |
| `response_format` | OBJECT (JSON schema) or `TYPE OBJECT(...)` literal | Structured output. Without it a string is returned. |
| `show_details` | BOOLEAN | TRUE → JSON with metadata (`choices`, `created`, `model`, `usage`). |
| `return_error_details` | BOOLEAN | TRUE → `{value, error}` instead of NULL on error. |

- Higher **temperature** = more diverse/creative output; for deterministic tasks (extraction, structured output) use **0**.
- **top_p** restricts the token set (nucleus sampling); use it **instead of** temperature, not both at once.
- A small **max_tokens** = **truncated response** (a typical exam trap: "the response ends mid-sentence" → increase `max_tokens`).
- **guardrails: TRUE** = Cortex Guard built on **Llama Guard 3**; filters unsafe output (violence, hate, sexual content, self-harm). Billed additionally based on the **input tokens** processed by the guard. It does not prevent hallucinations, only harmful content.

### 1.3 Return values

| show_details | response_format | Returns |
|---|---|---|
| no / FALSE | no | STRING |
| no / FALSE | yes | OBJECT matching the schema |
| TRUE | no | JSON `{choices:[{messages:"..."}], created, model, usage:{completion_tokens, prompt_tokens, total_tokens, prompt_cache_tokens?, guardrail_tokens?}}` |
| TRUE | yes | JSON `{structured_output:..., created, model, usage}` |

`created` = UNIX timestamp in seconds. `choices` currently always has a single element.

### 1.4 Conversation / messages (legacy COMPLETE)

A conversation with roles goes through the legacy `SNOWFLAKE.CORTEX.COMPLETE` (and the REST API). For the legacy function: **if you pass `options` (even an empty `{}`), the second argument must become an array of messages** and the output is JSON.

```sql
SELECT SNOWFLAKE.CORTEX.COMPLETE(
  'claude-sonnet-4-5',
  [
    {'role': 'system',    'content': 'You are a concise assistant for complaints.'},
    {'role': 'user',      'content': 'The customer wants to return goods after 40 days.'},
    {'role': 'assistant', 'content': 'The deadline is 30 days; outside it only as a goodwill gesture.'},
    {'role': 'user',      'content': 'Draft a reply to the customer.'}
  ],
  {'temperature': 0.3, 'max_tokens': 500}
) AS r;
-- r:choices[0]:messages::STRING
```

Rules: at most **one** `system` message and it must be **first**; `user` follows system or assistant; `assistant` follows user. **COMPLETE is stateless** – you must send the full history on every call, so tokens and cost grow with every turn. Multi-turn chat in apps: see `02b`.

### 1.5 Structured outputs (`response_format`)

```sql
SELECT AI_COMPLETE(
  model => 'claude-sonnet-4-5',
  prompt => 'Analyze the review and return the sentiment for each category: ' || review_text,
  model_parameters => {'temperature': 0},
  response_format => {
    'type': 'json',
    'schema': {
      'type': 'object',
      'properties': {
        'food_quality': {'type': 'string', 'description': 'positive/negative/neutral'},
        'wait_time':    {'type': 'string'},
        'price':        {'type': 'string'}
      },
      'required': ['food_quality', 'wait_time', 'price']
    }
  }
) AS sentiment_obj
FROM reviews;

-- Alternative for the single-string form only: TYPE literal
SELECT AI_COMPLETE('llama3.3-70b', 'Rate the review 0-1: ' || txt,
                   response_format => TYPE OBJECT(score FLOAT, reason STRING));
```

Structured output rules:
- Format: `{'type': 'json', 'schema': {...}}`. The schema is a **SQL object, not a string**.
- `required` = mandatory fields; if the model does not fill them, the function **raises an error**.
- **OpenAI (GPT) models**: `additionalProperties: false` in **every** node and `required` must contain **all** properties. Other models don't mind, so it is good practice to always write it (one schema for all models).
- `$ref` only internally under `$defs`, no external URLs.
- Property names: letters, digits, `-`, `_`, max 64 characters, **no spaces**.
- **Unsupported keywords** (raise an error): `minimum`, `maximum`, `minLength`, `maxLength`, `format`, `pattern*`, `uniqueItems`, `minItems`, `maxItems`, `multipleOf`, `contains`…
- TYPE literal: the top level must be `OBJECT`; does not support `OBJECT()` without fields, `VARIANT`, `MAP`, date/time types.
- Supported by **all** AI_COMPLETE models; quality grows with model size.
- Recommendations: **temperature 0**; for moderately complex tasks add "Respond in JSON" to the prompt; for complex ones use a larger model + describe the schema in the prompt.
- Validating output against the schema **costs nothing extra**; a larger/nested schema = more tokens.
- Errors: HTTP 400 = invalid request/schema; HTTP 422 = the model returned invalid JSON.
- **A prompt object (PROMPT + files) with a hosted model does not support a JSON schema** → for structured output use the single-string form.

### 1.6 Multimodal (images, documents, audio, video)

```sql
-- Compare two images
SELECT AI_COMPLETE('claude-sonnet-4-5',
  PROMPT('Are there cats in both image {0} and image {1}?',
         TO_FILE('@img_stage', 'cat1.png'), TO_FILE('@img_stage', 'cat2.png')));

-- Classify all images in a directory table
SELECT relative_path,
       AI_COMPLETE('claude-haiku-4-5',
         PROMPT('Describe the product in image {0} in at most 5 words.', TO_FILE('@img_stage', relative_path)))
FROM DIRECTORY(@img_stage);
```

- Images: `.jpg .jpeg .png .gif .webp` (`.bmp` only pixtral/llama4). Limit **10 MB**, for Claude **3.75 MB** and max **8000×8000 px**.
- Documents: all models `.txt .md .pdf`; Claude additionally `.doc(x) .xls(x) .csv .xhtml`. Claude max 22 MB / 5 documents, Gemini 37.5 MB / 20 documents per prompt.
- Audio and video only on selected **Gemini** models; per prompt max 20 images, 10 audio, 10 video, 100 MB total.
- The stage must use **server-side encryption**. Stage names are case-insensitive, **paths are case-sensitive**.

### 1.7 Scenarios

- *Customer wants to pull a JSON with order fields out of e-mails into a table* → AI_COMPLETE + `response_format` (or AI_EXTRACT if it is pure extraction).
- *Responses end mid-sentence* → increase `max_tokens`.
- *The chatbot must not generate toxic content* → `guardrails: TRUE`.
- *Output differs between runs* → `temperature: 0`.
- *We need to see how many tokens the query cost per row* → `show_details => TRUE` → `usage`.
- *The pipeline must not fail on a single bad row* → AI_COMPLETE returns NULL by default; for diagnostics `return_error_details => TRUE`.

---

## 2. TRY_COMPLETE (legacy)

```sql
SNOWFLAKE.CORTEX.TRY_COMPLETE( <model>, <prompt_or_history> [, <options>] )
```

Same as COMPLETE, but **returns NULL instead of an error**. Legacy, deprecated by the end of 2026. Migration: **AI_COMPLETE** (already returns NULL per row by default) + `return_error_details => TRUE` if you want the error text. The structured outputs docs recommend TRY_COMPLETE to catch model errors without failing the query.

---

## 3. AI_CLASSIFY

**Purpose:** classifying text / an image / a document into categories (single or multi-label). Successor of `CLASSIFY_TEXT`.

```sql
AI_CLASSIFY( <input>, <list_of_categories> [, <config_object>] [, <return_error_details>] )
```

| Argument | Detail |
|---|---|
| `input` | STRING, FILE (image), document (preview), or PROMPT object. Text is **case sensitive**. |
| `list_of_categories` | ARRAY with **at least 2 unique** values. Element = string or object `{'label': '...', 'description': '...'}` (description max **25 words**). Case sensitive. |
| `config_object` | `task_description` (max **50 words**), `output_mode` `'single'` (default) / `'multi'`, `examples` = array of objects `{input, labels, explanation}`. |
| `return_error_details` | BOOLEAN. |

**Return:** object `{"labels": ["travel"]}` – **always an array**, even for single. Legacy CLASSIFY_TEXT returned `{"label": "..."}` → when migrating change `:label` to `:labels[0]`.

**Limits:** the number of categories is limited only by context, but **more than 20 categories may reduce accuracy**. For documents max 100 categories, 100 pages, 22 MB, English only, `output_mode` must be `single`, `examples` not supported. Images only in selected AWS regions.

```sql
SELECT ticket_id,
  AI_CLASSIFY(
    ticket_text,
    [ {'label': 'billing',  'description': 'invoices, payments, refunds'},
      {'label': 'technical','description': 'errors, outages, bugs'},
      {'label': 'sales',    'description': 'new purchase, pricing'} ],
    { 'task_description': 'Classify customer support tickets by the team that should handle them',
      'output_mode': 'multi',
      'examples': [ {'input': 'I was charged twice and the app crashes',
                     'labels': ['billing','technical'],
                     'explanation': 'mentions both a payment issue and a bug'} ] }
  ):labels AS teams
FROM tickets;
```

Tips: descriptive, **mutually exclusive** categories; plain English; task description, descriptions and examples increase accuracy, but also **cost (input tokens)**.

*Scenario:* "A ticket can belong to multiple teams" → `output_mode: 'multi'`. "The model confuses two similar categories" → add `description` and `examples`.

---

## 4. AI_EXTRACT

**Purpose:** extracting entities, lists and tables from text or a file. Successor of `EXTRACT_ANSWER` (which returned only a string answering a single question). Detailed document work in `04`.

```sql
AI_EXTRACT( <text>, <responseFormat> )
AI_EXTRACT( text => <text>, responseFormat => <fmt> [, scores => TRUE|FALSE] [, citation => TRUE|FALSE] )
AI_EXTRACT( <file>, <responseFormat> )
AI_EXTRACT( file => <file>, responseFormat => <fmt> [, scores => ...] [, citation => ...] )
-- fine-tuned: AI_EXTRACT(model => 'db.schema.my_model', file => TO_FILE(...), ...)
```

- `text` and `file` **cannot be combined**.
- `scores` and `citation` only in **named-argument** syntax, default FALSE. `citation` is preview and requires cross-region; `citation => NULL` = compile error.
- `responseFormat` variants:
  - object `{'name': 'What is the customer name?', 'total': 'What is the invoice total?'}`
  - array of questions `['What is the date?', ...]`
  - array of pairs `[['date', 'What is the date?'], ...]`
  - **JSON schema** (top-level `object`; sub-objects `string`, `array` for a list, `object` with `column_ordering` for a table). The schema cannot be combined with the other formats.
- **Limits:** max **100 entity questions** or **10 table questions** (1 table question = 10 entity questions); output 512 tokens per entity question, 4096 per table; file < **100 MB**; **125 pages** without cross-region / **1000 pages** with cross-region.
- File types: PDF, PNG, JPG/JPEG, TIF/TIFF, DOC/DOCX, PPT/PPTX, HTML, TXT, MD, EML, BMP, GIF, WEBP.
- **Return:** `{"error": null, "response": {...}, "scoring": {...}?, "citations": {...}?}`.
- Errors: with cross-region the error is written to `error` for that document and the query continues; **without cross-region a bad file fails the whole statement**.
- Cost: paginated formats **970 tokens per page**, an image = 1 page. Scores/citations are free.
- 28 languages.

```sql
SELECT relative_path,
  AI_EXTRACT(
    file => TO_FILE('@invoices', relative_path),
    responseFormat => {'vendor': 'Who issued the invoice?',
                       'total':  'What is the total amount including VAT?',
                       'due':    'What is the due date?'},
    scores => TRUE
  ) AS x
FROM DIRECTORY(@invoices);
-- x:response:total::STRING, x:scoring:scores:total:score
```

---

## 5. AI_PARSE_DOCUMENT (brief, details in `04`)

```sql
AI_PARSE_DOCUMENT( <file_object> [, <options>] [, <return_error_details>] )
```
Options: `mode` `'OCR'` (default, text only) | `'LAYOUT'` (Markdown including tables) | `'AGENTIC'` (also charts and diagrams); `page_split` (TRUE = `pages` array, only PDF/PPTX/DOCX); `page_filter` `[{'start':0,'end':2}]` (0-based, end exclusive, implies page_split); `extract_images` (LAYOUT only). Returns a JSON string (`content`, `metadata.pageCount`). The legacy `PARSE_DOCUMENT(stage, path, options)` took the stage and path separately; the new one takes a **FILE from TO_FILE**.

Input limits (docs, parse-document guide): max file size **100 MB** (error "Maximum file size of 104857600 bytes exceeded"), max **2000 pages** per document, max page resolution 10000×10000 px. Supported types: PDF, PPTX, DOCX, JPEG/JPG, PNG, TIFF/TIF, HTML, TXT. `page_split` / `page_filter` on a non-paginated format (e.g. PNG, TXT) → error.

Typical RAG flow: `AI_PARSE_DOCUMENT(LAYOUT)` → `SPLIT_TEXT_RECURSIVE_CHARACTER('markdown')` → chunk table → Cortex Search.

---

## 6. AI_SENTIMENT

```sql
AI_SENTIMENT( <text> [, <categories>] [, <return_error_details>] )
```

- `categories` = array of aspects (max **10**, each max **30 characters**). Without them only overall sentiment.
- **Return:** `{"categories": [{"name": "overall", "sentiment": "positive"}, {"name": "price", "sentiment": "negative"}]}`. The `overall` entry is **always** present.
- Values: `positive`, `negative`, `neutral`, `mixed` (both positive and negative), `unknown` (the aspect is not in the text).
- Context **2048 tokens** (~1600 words); longer input = error.
- Languages: EN, FR, DE, HI, IT, ES, PT (not Czech).
- Legacy `SENTIMENT(text)` returned a **FLOAT −1 to 1**; `ENTITY_SENTIMENT` → also AI_SENTIMENT. If you need a numeric score, use AI_COMPLETE with `TYPE OBJECT(score FLOAT)`.

```sql
SELECT review_id,
       AI_SENTIMENT(review, ['food', 'service', 'price']) AS s,
       s:categories[0]:sentiment::STRING AS overall
FROM reviews;
```

---

## 7. AI_SUMMARIZE / SUMMARIZE and AI_SUMMARIZE_AGG

### SUMMARIZE (legacy) → AI_SUMMARIZE
`SNOWFLAKE.CORTEX.SUMMARIZE(text)` → STRING. Direct replacement **AI_SUMMARIZE** (preview): `AI_SUMMARIZE(text | FILE [, return_error_details => TRUE])`. Inputs ≤110 characters (or when the summary would be longer) are returned unchanged, but tokens are still billed. Context depends on the region (e.g. AWS_GLOBAL 128K text). It is a **row-level** function.

### AI_SUMMARIZE_AGG
```sql
AI_SUMMARIZE_AGG( <expr> )   -- aggregate, returns STRING
SELECT product_id, AI_SUMMARIZE_AGG(review) FROM reviews GROUP BY 1;
```
- General summary across **many rows**; handles data **larger than the model's context window**.
- For a specific task ("list the 3 main complaints") use **AI_AGG**.

---

## 8. AI_AGG

```sql
AI_AGG( <expr>, <instruction> )  -- aggregate, returns STRING
SELECT restaurant_id,
       AI_AGG(review, 'Summarize the main complaints for the restaurant owner')
FROM reviews GROUP BY 1;
```
- Aggregates text according to a **natural-language instruction**; handles data **beyond the context window** (unlike AI_COMPLETE and AI_SUMMARIZE).
- Write the instruction in the **declarative mood** (not as a question), describe the data and the purpose; combine multiple columns with `CONCAT` / `||`; split a complex task into steps.
- Wrong approach: `LISTAGG` of all rows + AI_COMPLETE → context overflow.

---

## 9. AI_TRANSLATE

```sql
AI_TRANSLATE( <text>, <source_language>, <target_language> [, <return_error_details>] )
SELECT AI_TRANSLATE(review, '', 'en') FROM reviews_multilang;   -- '' = auto-detect
```
- Order: **text, source, target**. Source `''` = auto-detect (also works for mixed text such as "Spanglish": `AI_TRANSLATE('Voy a likear tus fotos en Insta.', '', 'en')`).
- The syntax lists `source_language` as a **required positional argument**; the only documented way to "not specify" the source is the empty string `''`. Omitting the argument (2 arguments) or passing NULL / `'auto'` is not documented (treat as wrong in exam options).
- Codes: ar, zh, hr, **cs**, nl, en, fi, fr, de, el, he, hi, it, ja, ko, no, pl, pt, ro, ru, es, sv, tr.
- Input up to **100,000 tokens** (output ~1:1, so up to ~200,000 tokens per request in total). On failure returns **NULL** for that row (query continues); `return_error_details => TRUE` → `{value, error}`. Successor of `TRANSLATE` (direct replacement).

---

## 10. AI_EMBED and embedding models

```sql
AI_EMBED( <model>, <input> )   -- returns VECTOR
SELECT AI_EMBED('snowflake-arctic-embed-l-v2.0', 'How do I file a product complaint?');
SELECT AI_EMBED('voyage-multimodal-3', TO_FILE('@img', 'city.png'));
```

| Model | Dim | Context (tokens) | Language | Legacy function |
|---|---|---|---|---|
| snowflake-arctic-embed-m-v1.5 | 768 | 512 | EN | EMBED_TEXT_768 |
| snowflake-arctic-embed-m | 768 | 512 | EN | EMBED_TEXT_768 |
| e5-base-v2 | 768 | 512 | EN | EMBED_TEXT_768 |
| snowflake-arctic-embed-l-v2.0 | 1024 | 512 | multilingual | EMBED_TEXT_1024 |
| snowflake-arctic-embed-l-v2.0-8k | 1024 | 8192 | multilingual | – |
| nv-embed-qa-4 | 1024 | 512 | EN | EMBED_TEXT_1024 |
| multilingual-e5-large | 1024 | 512 (unverified) | multilingual | EMBED_TEXT_1024 |
| voyage-multilingual-2 | 1024 | 32,000 | multilingual | EMBED_TEXT_1024 |
| voyage-multimodal-3 | 1024 (unverified) | – | **images** (+text) | – |

- **Argument order: model first**, then input (same as legacy `EMBED_TEXT_768(model, text)`).
- Images: only `voyage-multimodal-3`; JPEG/WEBP/PNG/BMP, max 10 MB, 8000×8000 px.
- One function for all dimensions → the `VECTOR(FLOAT, n)` column must match the model (768 vs 1024), otherwise an error on insert.
- Cost: **input tokens** only. Role: `CORTEX_USER` or `CORTEX_EMBED_USER`.
- BYOM via SPCS (open preview) text only.
- There is also `AI_MULTI_EMBED` (listed in the AI functions overview; details unverified).

---

## 11. AI_SIMILARITY

```sql
AI_SIMILARITY( <input1>, <input2> [, <config_object>] )  -- FLOAT -1..1
SELECT AI_SIMILARITY('reset password', 'forgot my login', {'model': 'snowflake-arctic-embed-l-v2.0'});
SELECT AI_SIMILARITY(TO_FILE('@img','a.png'), TO_FILE('@img','b.png'));
```
- Cosine similarity of the embeddings of both inputs, without needing to store vectors.
- Default model: text `snowflake-arctic-embed-l-v2.0`, images `voyage-multimodal-3`. The config has only the `model` key.
- **Text cannot be compared with an image.**
- Billing shows up as **AI_EMBED** in `CORTEX_FUNCTIONS_USAGE_HISTORY`.
- When to use what: one-off comparison of pairs → AI_SIMILARITY; repeated search over a large corpus → store AI_EMBED in a VECTOR column and use VECTOR_COSINE_SIMILARITY (the embedding is not recomputed) or Cortex Search.

---

## 12. AI_FILTER

```sql
AI_FILTER( <input> [, <return_error_details>] )                     -- text
AI_FILTER( <predicate>, <file> [, <return_error_details>] )         -- image
AI_FILTER( PROMPT('<template>', <col0>, <col1>...) [, ...] )        -- multiple columns
```
Returns **BOOLEAN** → use in `WHERE`, `JOIN ... ON`, `CASE`.

```sql
SELECT * FROM reviews
WHERE AI_FILTER(PROMPT('Does this review mention a delivery problem? {0}', review));

-- Semantic JOIN
SELECT c.id, j.id
FROM candidates c JOIN jobs j
  ON AI_FILTER(PROMPT('Resume {0} fits the job description {1}', c.resume, j.description));
```
- Automatic optimization of qualifying queries: **2–10× faster, up to 60 % fewer tokens**, not guaranteed for every query.
- Tips: avoid NULLs in inputs, phrase the predicate as a **question**, plain English.
- Watch the JOIN cost: AI_FILTER in ON is evaluated for **every pair** (Cartesian product) → narrow down with classic filters first.

---

## 13. AI_TRANSCRIBE

```sql
AI_TRANSCRIBE( <audio_file> [, <options>] [, <return_error_details>] )
SELECT AI_TRANSCRIBE(TO_FILE('@calls', 'call_001.mp3'), {'timestamp_granularity': 'speaker'});
```
- `options.timestamp_granularity`: `'word'` (timestamp per word) or `'speaker'` (timestamp + `speaker_label` per utterance = **diarization**). Without options = the whole text as one segment without timestamps.
- Return: JSON `{audio_duration, text}` or `{audio_duration, segments:[{start, end, text, speaker_label?}]}`.
- Formats: audio AAC, FLAC, M4A, MP3, MP4, OGG, WAV, WEBM; video MKV, MOV, MP4, OGV, WEBM (must have an audio track).
- Limits: **700 MB**; **90 min** with word/speaker granularity, **120 min** without.
- Languages are auto-detected (speech must start within the **first 5 seconds**), can be mixed.
- Cost: **50 tokens per second** of audio, minimum 10 s.
- Pipeline: AI_TRANSCRIBE → AI_SENTIMENT / AI_CLASSIFY / AI_SUMMARIZE / AI_REDACT.

---

## 14. AI_REDACT

```sql
AI_REDACT( <input> [, <categories>] [, <return_error_details>] [, <mode>] )
SELECT AI_REDACT('My name is John Smith, email john@x.com');                 -- 'My name is [NAME], email [EMAIL]'
SELECT AI_REDACT(note, ['NAME', 'EMAIL']);                                    -- selected categories only
SELECT AI_REDACT(note, mode => 'detect');                                     -- spans, text unchanged
```
- Categories: NAME, EMAIL, PHONE_NUMBER, DATE_OF_BIRTH, GENDER, AGE, ADDRESS, NATIONAL_ID (US SSN), PASSPORT, TAX_IDENTIFIER, PAYMENT_CARD_DATA, DRIVERS_LICENSE, IP_ADDRESS. Unsupported category = error.
- `mode`: `'redact'` (default, returns VARCHAR with `[NAME]` placeholders) / `'detect'` (returns an OBJECT `spans` with `category, start, end, text`).
- **By default an error fails the whole query** (unlike the other AI functions). NULL/`{value,error}` only with the session parameter `AI_SQL_ERROR_HANDLING_USE_FAIL_ON_ERROR = FALSE`.
- Limit: input + output **4096 tokens**, output **1024** → chunk longer texts with SPLIT_TEXT_RECURSIVE_CHARACTER and join with LISTAGG.
- Best-effort (may miss PII), best in EN, US PII (+ part of UK/CA).
- Governance context in `03-governance.md`.

---

## 15. Helpers

### AI_COUNT_TOKENS
```sql
AI_COUNT_TOKENS( <function_name>, [<model_name>,] <input_text> [, <options>] [, <return_error_details>] )
SELECT AI_COUNT_TOKENS('ai_complete', 'claude-sonnet-4-5', long_text) FROM docs;
SELECT AI_COUNT_TOKENS('ai_sentiment', review) FROM reviews;
```
- First argument = **AI function name in lowercase** (`'ai_complete'`), model only for functions with a model choice (AI_COMPLETE, AI_EMBED, AI_SIMILARITY).
- Returns an INTEGER = estimate of **input tokens only**. Bills no tokens, only compute. Text only (no images/audio). Does not work with legacy functions or fine-tuned models. Deviation up to ~14 %.
- Legacy `COUNT_TOKENS(model, prompt)` took the model first.
- Actually billed tokens: `SNOWFLAKE.ACCOUNT_USAGE.CORTEX_FUNCTIONS_QUERY_USAGE_HISTORY`.

### PROMPT (preview)
```sql
PROMPT('<template with {0}, {1}>', <expr0>, <expr1>, ...)  -- returns OBJECT {template, args}
```
A placeholder without a matching expression = **error**; extra expressions are fine. PROMPT itself **does not format** the string, it only builds an object for AI functions (AI_COMPLETE, AI_FILTER, AI_CLASSIFY…). Values: anything convertible to a string, or a FILE.

### TO_FILE
```sql
TO_FILE('@stage_name', 'relative/path.pdf')
TO_FILE('<stage or scoped file URL>')
TO_FILE(<metadata OBJECT>)    -- CONTENT_TYPE, SIZE, ETAG, LAST_MODIFIED + location
```
Returns FILE. FILE **cannot** be used in GROUP BY / ORDER BY / CLUSTER BY; not in `INSERT ... VALUES` (use `INSERT ... SELECT`); a trailing slash on the stage name = double slash and "file not found". Combine with `DIRECTORY(@stage)` (the directory table must be enabled).

### SPLIT_TEXT_RECURSIVE_CHARACTER
```sql
SNOWFLAKE.CORTEX.SPLIT_TEXT_RECURSIVE_CHARACTER(
  '<text_to_split>', '<format>', <chunk_size> [, <overlap>] [, <separators>] )
-- returns an ARRAY of strings
SELECT c.value::STRING AS chunk, c.index
FROM docs d,
     LATERAL FLATTEN(SNOWFLAKE.CORTEX.SPLIT_TEXT_RECURSIVE_CHARACTER(d.content, 'markdown', 1500, 200)) c;
```
- `format`: `'none'` (separators only) or `'markdown'` (additionally splits on headings, code blocks, tables).
- `chunk_size` in **CHARACTERS** (not tokens!), > 0, it is a maximum.
- `overlap` in characters, default 0, must be < chunk_size.
- Default separators `["\n\n", "\n", " ", ""]`; a custom list should end with `""` so that splitting is always possible.
- Recursive: tries the separators in order until the chunk meets the limit.
- Still only under `SNOWFLAKE.CORTEX` (no AI_ variant).

### SPLIT_TEXT_MARKDOWN_HEADER
```sql
SNOWFLAKE.CORTEX.SPLIT_TEXT_MARKDOWN_HEADER(
  <text_to_split>, <headers_to_split_on>, <chunk_size> [, <overlap>] )
SELECT SNOWFLAKE.CORTEX.SPLIT_TEXT_MARKDOWN_HEADER(md,
       OBJECT_CONSTRUCT('#', 'h1', '##', 'h2'), 2000, 200);
-- returns an ARRAY of objects {chunk: '...', headers: {h1: '...', h2: '...'}}
```
Splits by headings first, then recursively by size. `headers` can be stored as ATTRIBUTES or prepended to the chunk text (section context improves retrieval).

---

## 16. VECTOR data type and VECTOR functions

```sql
CREATE TABLE doc_chunks (
  id INT, chunk STRING,
  emb VECTOR(FLOAT, 1024)          -- VECTOR(<FLOAT|INT>, <dim>), dim 1..4096
);
INSERT INTO doc_chunks
SELECT id, chunk, AI_EMBED('snowflake-arctic-embed-l-v2.0', chunk) FROM staging;
```

- Element type: **INT or FLOAT (32-bit)**. Max dimension **4096**. `VECTOR(STRING, 256)` is invalid.
- Cast from ARRAY / VARIANT containing an ARRAY: `[1,2,3]::VECTOR(FLOAT,3)`. Casting back to ARRAY works.
- **Restrictions:** cannot be a clustering key or go into a VARIANT column; not supported in Iceberg tables, search optimization, Snowpipe, Snowflake Scripting, bind variables (server-side binding → cast in the query); no direct load/unload (go through ARRAY). Allowed in hybrid tables, but not as PK/index. Languages: SQL, Python connector, Snowpark Python.
- Comparison with `=`/`<` is byte-wise lexicographic → use the functions for similarity.

| Function | Category | Meaning | For similarity |
|---|---|---|---|
| `VECTOR_COSINE_SIMILARITY(a,b)` | similarity | angle, −1..1 | **higher = more similar** (`ORDER BY ... DESC`) |
| `VECTOR_INNER_PRODUCT(a,b)` | similarity | dot product | higher = more similar; for normalized vectors = cosine |
| `VECTOR_L2_DISTANCE(a,b)` | similarity | Euclidean distance | **lower = more similar** (`ASC`) |
| `VECTOR_L1_DISTANCE(a,b)` | similarity | Manhattan distance | lower = more similar |
| `VECTOR_TRUNCATE(v, n)` (alias VECTOR_TRUNC) | manipulation | first n dimensions (Matryoshka) | the result **is not normalized**; n > dim = error |
| `VECTOR_NORMALIZE(v)` | manipulation | unit L2 length, FLOAT | re-normalize after truncate |
| `VECTOR_SUM/MIN/MAX/AVG(col)` | aggregation | element-wise across a group | e.g. average document embedding from its chunks; all vectors the same type and dimension |

- Both arguments of the similarity functions must have **the same element type and dimension** (docs: "Similarity functions operate on two VECTOR arguments of equal element type and dimension").
- Precision: margin of error up to **1e-4**.
- Vector functions cost no tokens.

```sql
-- Top 5 most similar chunks for a query (manual RAG retrieval)
SELECT chunk,
       VECTOR_COSINE_SIMILARITY(emb, AI_EMBED('snowflake-arctic-embed-l-v2.0', 'How do I file a complaint?')) AS sim
FROM doc_chunks
ORDER BY sim DESC
LIMIT 5;

-- Reducing dimension (storage savings) while keeping quality for cosine
SELECT VECTOR_NORMALIZE(VECTOR_TRUNCATE(emb, 256)) FROM doc_chunks;
```

---

## 17. Legacy → new functions (migration table)

| Legacy `SNOWFLAKE.CORTEX.*` | New | What changed |
|---|---|---|
| `COMPLETE(model, prompt)` | `AI_COMPLETE` | direct replacement, string |
| `COMPLETE(model, history, options)` | `AI_COMPLETE` | `options` split into `model_parameters` + `response_format`; detailed JSON only with `show_details => TRUE`; JSON path `:choices[0]:messages` |
| `TRY_COMPLETE` | `AI_COMPLETE` | NULL per row is the default; `return_error_details => TRUE` |
| `CLASSIFY_TEXT` | `AI_CLASSIFY` | `:label` → `:labels[0]` |
| `EXTRACT_ANSWER(text, question)` | `AI_EXTRACT` | string → JSON object; questions in `responseFormat`; `scores => TRUE` |
| `PARSE_DOCUMENT(stage, path, opts)` | `AI_PARSE_DOCUMENT` | FILE from `TO_FILE` instead of stage+path |
| `SENTIMENT(text)` | `AI_SENTIMENT` | FLOAT −1..1 → object with categories (positive/negative/neutral/mixed/unknown) |
| `ENTITY_SENTIMENT` | `AI_SENTIMENT` | entities as the 2nd argument |
| `SUMMARIZE` | `AI_SUMMARIZE` | direct replacement |
| `TRANSLATE` | `AI_TRANSLATE` | direct replacement (same order text, from, to) |
| `EMBED_TEXT_768` / `EMBED_TEXT_1024` | `AI_EMBED` | one function, dimension per model, the VECTOR column must match |
| `COUNT_TOKENS(model, prompt)` | `AI_COUNT_TOKENS` | the first arg is the function name `'ai_complete'` |
| `SPLIT_TEXT_RECURSIVE_CHARACTER`, `SPLIT_TEXT_MARKDOWN_HEADER`, `SEARCH_PREVIEW`, `FINETUNE` | – | remain under `SNOWFLAKE.CORTEX` |

Migration tips from the docs: dynamic tables `CREATE OR ALTER DYNAMIC TABLE`; `CREATE OR REPLACE VIEW` loses grants; test on a zero-copy clone and check schema/row counts, not the exact text (AI output is not deterministic). BCR-2432 (2026_08): legacy functions in inactive accounts stop working, with no automatic redirect.

---

## 18. Big decision table

| Task | Function | Row-level / aggregate | Inputs (multimodal) | Return | Legacy |
|---|---|---|---|---|---|
| General generation, Q&A, custom prompt, JSON | AI_COMPLETE | row-level | text, images, documents, audio/video (per model) via PROMPT/FILE | STRING / OBJECT / JSON | COMPLETE, TRY_COMPLETE |
| Categorization into labels | AI_CLASSIFY | row-level | text, image, document (preview), PROMPT | `{labels:[...]}` | CLASSIFY_TEXT |
| Yes/no filter, semantic JOIN | AI_FILTER | row-level | text, image, PROMPT | BOOLEAN | – |
| Pulling out fields / tables | AI_EXTRACT | row-level | text or FILE (PDF, images, Office…) | `{response, error, ...}` | EXTRACT_ANSWER |
| Document OCR / layout | AI_PARSE_DOCUMENT | row-level | FILE (document) | JSON string | PARSE_DOCUMENT |
| Sentiment + aspects | AI_SENTIMENT | row-level | text | `{categories:[...]}` | SENTIMENT, ENTITY_SENTIMENT |
| Summary of a single text | AI_SUMMARIZE | row-level | text, FILE | STRING | SUMMARIZE |
| General summary across rows | AI_SUMMARIZE_AGG | **aggregate** | text | STRING | – |
| Summary/analysis across rows per instruction | AI_AGG | **aggregate** | text | STRING | – |
| Translation | AI_TRANSLATE | row-level | text | STRING | TRANSLATE |
| Embedding | AI_EMBED | row-level | text, image (voyage-multimodal-3) | VECTOR | EMBED_TEXT_768/1024 |
| Similarity of two inputs | AI_SIMILARITY | row-level | text–text or image–image | FLOAT −1..1 | – |
| Audio/video transcription | AI_TRANSCRIBE | row-level | FILE audio/video | JSON string | – |
| PII masking | AI_REDACT | row-level | text | VARCHAR / OBJECT (detect) | – |
| Token estimate | AI_COUNT_TOKENS | row-level | text | INTEGER | COUNT_TOKENS |
| Chunking | SPLIT_TEXT_RECURSIVE_CHARACTER / _MARKDOWN_HEADER | row-level (returns an array → FLATTEN) | text | ARRAY | (CORTEX.* only) |
| Element-wise vector aggregation | VECTOR_SUM/MIN/MAX/AVG | **aggregate** | VECTOR | VECTOR | – |

Aggregate AI functions: **AI_AGG, AI_SUMMARIZE_AGG** (plus the vector aggregations). Both handle data beyond the context window.

---

## 19. Model selection, performance and accuracy (2.2)

- **Model size:** larger models (Claude Sonnet/Opus, GPT-5, llama3.1-405b, mistral-large2) = higher accuracy and reasoning, but **higher latency and cost**. Smaller ones (llama3.1-8b, mistral-7b, Claude Haiku, gpt-5-mini/nano) = fast and cheap for simple tasks (classification, extraction, short summaries). Exam rule: **start with the smallest model that meets the quality bar**; task-specific functions (AI_CLASSIFY, AI_SENTIMENT…) are optimized and cheaper than a hand-written prompt in AI_COMPLETE.
- **Context window:** input above the model's window = **error**. Fixes: chunking, AI_AGG/AI_SUMMARIZE_AGG, a model with a larger window. Windows differ from model to model and sometimes from region to region.
- **Reducing hallucinations:** RAG (Cortex Search as context), the instruction "answer only from the context, otherwise say you don't know", `temperature 0`, structured output, a larger model, Cortex Analyst with **verified queries** for numbers instead of an LLM guess, citations (AI_EXTRACT `citation`). Guardrails address **safety**, not hallucinations.
- **Fine-tuning** (`SNOWFLAKE.CORTEX.FINETUNE('CREATE', name, base_model, training_query, validation_query)`): training data with **`prompt` and `completion`** columns; called via `AI_COMPLETE('<db.schema.model>', ...)`; a smaller fine-tuned model can reach the accuracy of a large model at lower latency and cost. Currently base model **llama3.1-8b** (24K context: 20K prompt + 4K completion), default 3 epochs, max 50k rows (150k with 1 epoch). Training tokens are billed (input tokens × epochs). Privileges: `CREATE MODEL` on the schema + CORTEX_USER. Fine-tuned models **do not support cross-region inference**. Docs: deprecation **Q1 2027**, successor Cortex Training. Objective 1.1 lists fine-tuning as PuPr, the docs today say GA in 3 regions → questions may use either.
- **Provisioned Throughput (PT):** reserved capacity for a specific model for a **term**; guaranteed throughput and **consistent latency** without sharing with others. Used in **REST API** Complete calls (`/api/v2/cortex/inference:complete`) via the PT ID once it is ACTIVE; does not renew automatically; EXPIRED state. Suited to production apps with predictable load. (Exact SQL syntax unverified.)
- **Latency-sensitive** → REST API (not SQL batch), a smaller model, PT, streaming. **Throughput (batches)** → AI functions in SQL, warehouse max MEDIUM.

---

## 20. Cortex Search for unstructured data (2.2)

(Product overview in `01`, cost in `03`.)

```sql
-- 1) Parse + chunk
CREATE TABLE doc_chunks AS
SELECT d.relative_path, d.category, c.index AS chunk_no, c.value::STRING AS chunk
FROM (SELECT relative_path, 'manual' AS category,
             AI_PARSE_DOCUMENT(TO_FILE('@docs', relative_path), {'mode': 'LAYOUT'}):content::STRING AS content
      FROM DIRECTORY(@docs)) d,
     LATERAL FLATTEN(SNOWFLAKE.CORTEX.SPLIT_TEXT_RECURSIVE_CHARACTER(d.content, 'markdown', 1800, 300)) c;

ALTER TABLE doc_chunks SET CHANGE_TRACKING = TRUE;

-- 2) Service
CREATE OR REPLACE CORTEX SEARCH SERVICE doc_search
  ON chunk
  ATTRIBUTES category, relative_path
  WAREHOUSE = search_wh
  TARGET_LAG = '1 hour'
  EMBEDDING_MODEL = 'snowflake-arctic-embed-l-v2.0'
AS SELECT chunk, category, relative_path, chunk_no FROM doc_chunks;

-- 3) Test query
SELECT SNOWFLAKE.CORTEX.SEARCH_PREVIEW('doc_search', '{
  "query": "how to file a product complaint",
  "columns": ["chunk", "relative_path"],
  "filter": {"@and": [{"@eq": {"category": "manual"}}]},
  "limit": 5
}');
```

**Key facts:**
- **Hybrid search:** vector + keyword (lexical) + **semantic reranking**. Reranking is **on by default**; disable with `scoring_config: {"reranker": "none"}` (lower latency, lower quality). Further tuning: `numeric_boosts`, `time_decays`, `weights` (texts/vectors/reranker), named `scoring_profile`.
- **Chunk size:** Snowflake recommends chunks of **max 512 tokens (~385 English words)**; smaller chunks usually improve both retrieval and the LLM answer. Text beyond the embedding model's context is **truncated** for the vector, but keyword retrieval uses the whole text. Because SPLIT_TEXT_* measures in **characters**, 512 tokens ≈ 1500–2000 characters (1 token ≈ 4 English characters).
- **Recursive vs markdown split:** `SPLIT_TEXT_RECURSIVE_CHARACTER('none')` for plain text; `'markdown'` or `SPLIT_TEXT_MARKDOWN_HEADER` for LAYOUT parsing output (preserves structure, tables, headings). Overlap ~10–20 % protects context at the boundaries.
- **Embedding models:** default `snowflake-arctic-embed-m-v1.5` (768, EN); `snowflake-arctic-embed-l-v2.0` (1024, multilingual) → **for Czech/multilingual content**; `-8k` (8192 context) and `voyage-multilingual-2` (32k) for longer chunks. **EMBEDDING_MODEL cannot be changed after creation** → new service.
- **ATTRIBUTES** = columns for `filter`; must be in the source query. Operators: `@eq` (text/number), `@contains` (ARRAY), `@gte`/`@lte` (number, date), `@primarykey`, `@and`/`@or`/`@not`.
- **`columns`** in the query = what is returned (must be in the source query); without it only the search column. `limit` default **10**, max **1000**.
- **Multi-index:** `TEXT INDEXES` and `VECTOR INDEXES` instead of `ON` (e.g. search separately in title and body, custom embeddings, image vectors). Must have at least one vector index. Query via `multi_index_query` (Python/SQL). Custom vector column + `query_model` = Snowflake manages the query embedding.
- **REFRESH_MODE** `INCREMENTAL` (default, requires **change tracking**) / `FULL`; `INITIALIZE` `ON_CREATE` / `ON_SCHEDULE`; neither can be changed later. `TARGET_LAG` shorter than data retention.
- Limits: 20 QPS per service, 140 QPS per account (HTTP 429 → backoff); source query < 400M rows; `AUTO_SUSPEND` min 1800 s.
- `SEARCH_PREVIEW` for testing only (300 KB response, literals only); applications use **REST** `.../cortex-search-services/<name>:query` or the Python API.
- Querying requires a role with `USAGE` on the service (+ DB and schema). Creating: CORTEX_USER or CORTEX_EMBED_USER.
- Cost: serving (by volume of indexed data / month), embedding tokens, warehouse for refresh, storage.

**Scenarios:**
- *Documents in Czech and English* → `snowflake-arctic-embed-l-v2.0` (or voyage-multilingual-2).
- *Results are only partially relevant, chunks of 5000 words* → shrink chunks to ≤512 tokens.
- *A user may only see documents of their own department* → `department` in ATTRIBUTES and an `@eq` filter (filled in by the application), or separate services.
- *I need to prioritize newer documents* → `time_decays` in `scoring_config`.
- *I need the lowest possible latency* → disable the reranker (`"reranker": "none"`) at the cost of quality.

---

## 21. Cortex Analyst for structured data (2.2)

(Semantic views / YAML and the product in `01`, privileges in `03`.)

- **Text-to-SQL** over a **semantic view** (recommended) or a semantic model YAML on a stage. Answers with **generated SQL over the real data**, not an LLM guess → exact numbers.
- **Verified Query Repository (VQR):** a `verified_queries` section with fields `name`, `question`, `sql` (required), `verified_at` (UNIX epoch), `verified_by`, `use_as_onboarding_question`. The SQL must use the **logical** table/column names from the semantic model with a `__` prefix (e.g. `FROM __sales_data`). When a user question is similar to a verified one, Analyst uses the verified SQL → higher accuracy; in the REST response this is shown by the `confidence` field. Snowsight offers **Verified Query Suggestions** based on user behavior.
- **Suggested / onboarding questions:** `use_as_onboarding_question: true` → the question is offered to the user at the start. For ambiguous questions Analyst returns suggestions.

```yaml
verified_queries:
  - name: revenue_by_region_2026
    question: What was total revenue by region in 2026?
    sql: |
      SELECT region, SUM(revenue) AS total_revenue
      FROM __sales
      WHERE YEAR(order_date) = 2026
      GROUP BY region
    verified_at: 1765900800
    verified_by: Ondrej
    use_as_onboarding_question: true
```

- **Cortex Search integration for literals:** for dimensions with **high cardinality (>10 values)** or frequently changing values (product names, customers) add a `cortex_search_service` to the dimension so that Analyst finds the **exact literal value** for the WHERE clause even with a typo or different wording. For **low cardinality (1–10)** `sample_values` are enough. Preview: max **one** search service per logical dimension.

```yaml
dimensions:
  - name: product_name
    expr: product_name
    data_type: VARCHAR
    cortex_search_service:
      service: product_name_search     # required
      literal_column: product_name     # optional
      database: SALES_DB               # optional, defaults to the table's DB
      schema: PUBLIC                   # optional
```

- **Custom instructions:** `module_custom_instructions` with two parts: `sql_generation` (e.g. "round to 2 decimal places", "without a date filter use the last year") and `question_categorization` (block topics, ask for missing information → "UNCLEAR"). The older top-level `custom_instructions` is **legacy** → move it into `sql_generation`. In `CREATE SEMANTIC VIEW` the corresponding clauses are `AI_SQL_GENERATION` and `AI_QUESTION_CATEGORIZATION`.
- **When Analyst vs. AI_COMPLETE over a table:** aggregations and numbers over structured data → Analyst (SQL). AI_COMPLETE on structured data is suitable for text enrichment of rows (description, category), not for calculations over thousands of rows.
- **Combining both:** Cortex Agent orchestrates Analyst (structured) + Search (unstructured), see `02b`.

---

## 22. Multimodal summary (2.2)

| Input | Function |
|---|---|
| Image → description, Q&A, comparison | AI_COMPLETE + PROMPT + TO_FILE (vision models: Claude, OpenAI GPT-5, Gemini; .bmp also pixtral/llama4) |
| Image → category | AI_CLASSIFY (FILE) |
| Image → yes/no | AI_FILTER(predicate, FILE) |
| Image → embedding / similarity | AI_EMBED / AI_SIMILARITY with `voyage-multimodal-3` |
| Image / scan → fields | AI_EXTRACT (FILE) |
| Audio / video → text | AI_TRANSCRIBE (diarization `speaker`) |
| Audio straight into an LLM | AI_COMPLETE with selected Gemini models |
| Document → text | AI_PARSE_DOCUMENT |

---

## 23. Checklist and common traps

- [ ] AI_COMPLETE defaults: `temperature 0`, `top_p 0`, `max_tokens 4096`, `guardrails FALSE`. Truncated output = `max_tokens`.
- [ ] `show_details => TRUE` → `choices`, `created`, `model`, `usage`; with `response_format` → `structured_output`.
- [ ] Structured output with **OpenAI** models: `additionalProperties: false` and all fields in `required`. `minimum/maxLength/format` = error.
- [ ] A PROMPT object with a hosted model **does not support** a JSON schema.
- [ ] Legacy COMPLETE with `options` (even `{}`) turns the prompt into an array of messages and the output into JSON. System role max 1, first. Stateless.
- [ ] TRY_COMPLETE = NULL instead of an error; AI_* functions return NULL per row by default; `return_error_details => TRUE` → `{value, error}`. **AI_REDACT fails by default**.
- [ ] AI_CLASSIFY returns `labels` as an **array**; `output_mode: 'multi'`; description ≤25 words, task_description ≤50 words; >20 categories reduces accuracy; min 2 categories.
- [ ] AI_EXTRACT: `scores`/`citation` only as named args; 100 entities / 10 tables; 125 vs 1000 pages (cross-region); 970 tokens/page.
- [ ] AI_SENTIMENT: max 10 aspects, values positive/negative/neutral/mixed/unknown, `overall` always; legacy SENTIMENT = FLOAT −1..1.
- [ ] AI_AGG and AI_SUMMARIZE_AGG are **aggregate** functions and handle data **beyond the context window**; AI_AGG takes an instruction, SUMMARIZE_AGG does not.
- [ ] AI_TRANSLATE order `(text, source, target)`, `''` = auto-detect.
- [ ] AI_EMBED: **model first**; images only `voyage-multimodal-3`; column dimension = model dimension.
- [ ] AI_SIMILARITY: FLOAT −1..1, no text vs image, billed as AI_EMBED.
- [ ] AI_FILTER returns BOOLEAN, works in WHERE and JOIN ON.
- [ ] AI_TRANSCRIBE: `timestamp_granularity` `word`/`speaker`; 700 MB; 90/120 min; 50 tokens/s.
- [ ] AI_REDACT: `mode` redact/detect; 4096 tokens input+output → chunk.
- [ ] AI_COUNT_TOKENS: first arg is the function name `'ai_complete'`, input tokens only, text only.
- [ ] SPLIT_TEXT_RECURSIVE_CHARACTER: `chunk_size` and `overlap` in **characters**; format `'none'`/`'markdown'`; returns an ARRAY → `LATERAL FLATTEN`; only the `SNOWFLAKE.CORTEX.` prefix.
- [ ] SPLIT_TEXT_MARKDOWN_HEADER returns an array of `{chunk, headers}`.
- [ ] VECTOR: INT/FLOAT, max 4096; no clustering key, no VARIANT, no Iceberg, no Snowpipe.
- [ ] Cosine/inner product: higher = more similar. L1/L2: lower = more similar. VECTOR_TRUNCATE result is not normalized.
- [ ] Cortex Search: ≤512 tokens/chunk; hybrid + reranking (disable with `reranker: none`); default embedding `snowflake-arctic-embed-m-v1.5` (EN) → for multilingual `-l-v2.0`; model cannot be changed; ATTRIBUTES for filters; change tracking; limit default 10, max 1000.
- [ ] Analyst: VQR (`name/question/sql`, `use_as_onboarding_question`), logical tables with `__`; Cortex Search for literals with high cardinality, `sample_values` for low; `module_custom_instructions` (`sql_generation`, `question_categorization`).
- [ ] Fine-tuning: `prompt`/`completion` columns, called via AI_COMPLETE, no cross-region. PT: guaranteed throughput, REST API.
- [ ] Stage for AI functions: no user/table stage, no SNOWFLAKE_FULL, no client-side encryption.


---

## Sources (docs.snowflake.com)

- AI functions overview: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql
- Legacy migration: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql-migrate-legacy-functions
- AI_COMPLETE: https://docs.snowflake.com/en/sql-reference/functions/ai_complete , single string: .../ai_complete-single-string , prompt object: .../ai_complete-prompt-object
- Structured outputs: https://docs.snowflake.com/en/user-guide/snowflake-cortex/complete-structured-outputs
- COMPLETE (legacy): https://docs.snowflake.com/en/sql-reference/functions/complete-snowflake-cortex , TRY_COMPLETE: .../try_complete-snowflake-cortex
- AI_CLASSIFY: https://docs.snowflake.com/en/sql-reference/functions/ai_classify
- AI_EXTRACT: https://docs.snowflake.com/en/sql-reference/functions/ai_extract
- AI_PARSE_DOCUMENT: https://docs.snowflake.com/en/sql-reference/functions/ai_parse_document , input limits: https://docs.snowflake.com/en/user-guide/snowflake-cortex/parse-document
- AI_SENTIMENT: https://docs.snowflake.com/en/sql-reference/functions/ai_sentiment
- AI_SUMMARIZE: https://docs.snowflake.com/en/sql-reference/functions/summarize-snowflake-cortex , AI_SUMMARIZE_AGG: .../ai_summarize_agg , AI_AGG: .../ai_agg
- AI_TRANSLATE: https://docs.snowflake.com/en/sql-reference/functions/ai_translate
- AI_EMBED: https://docs.snowflake.com/en/sql-reference/functions/ai_embed , AI_SIMILARITY: .../ai_similarity , AI_FILTER: .../ai_filter
- AI_TRANSCRIBE: https://docs.snowflake.com/en/sql-reference/functions/ai_transcribe , AI_REDACT: .../ai_redact
- AI_COUNT_TOKENS: https://docs.snowflake.com/en/sql-reference/functions/ai_count_tokens , PROMPT: .../prompt , TO_FILE: .../to_file
- SPLIT_TEXT_RECURSIVE_CHARACTER: https://docs.snowflake.com/en/sql-reference/functions/split_text_recursive_character-snowflake-cortex , SPLIT_TEXT_MARKDOWN_HEADER: .../split_text_markdown_header-snowflake-cortex
- VECTOR: https://docs.snowflake.com/en/sql-reference/data-types-vector , vector functions: https://docs.snowflake.com/en/sql-reference/functions-vector , embeddings: https://docs.snowflake.com/en/user-guide/snowflake-cortex/vector-embeddings
- Cortex Search: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-search/cortex-search-overview , queries: .../query-cortex-search-service , CREATE: https://docs.snowflake.com/en/sql-reference/sql/create-cortex-search
- Cortex Analyst VQR: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-analyst/verified-query-repository , Search integration: .../cortex-analyst-search-integration , custom instructions: https://docs.snowflake.com/en/user-guide/views-semantic/custom-instructions
- Fine-tuning: https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-finetuning , Provisioned Throughput: https://docs.snowflake.com/en/user-guide/snowflake-cortex/provisioned-throughput
