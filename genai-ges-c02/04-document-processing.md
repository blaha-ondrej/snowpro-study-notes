# 4.0 Snowflake Document Processing (15 %)

> Status as of 17 Dec 2026, verified against docs.snowflake.com (AI_PARSE_DOCUMENT, AI_EXTRACT, FL_FILTER_PAGES, TO_FILE, GET_PRESIGNED_URL, BUILD_SCOPED_FILE_URL reference pages, arctic-extract fine-tuning, Document Processing Playground, BCR-2156, ACCOUNT_USAGE views). Error-message list and page_split/page_filter rules re-checked on 18 Dec 2026.
> Anything that could not be verified is marked **(unverified)**.
>
> **Watch the dates.** The study guide is from April 2026 and some things have changed since (client-side encrypted stage support, AGENTIC mode, FL_FILTER_PAGES, the retirement of Document AI). Where the current docs differ from the state in the first half of 2026, both are listed.

Objectives:
- **4.1** AI_PARSE_DOCUMENT (OCR vs LAYOUT, page_split, page selection), AI_EXTRACT (responseFormat, prompt engineering)
- **4.2** Document preparation: Document Processing Playground, stages, TO_FILE, GET_PRESIGNED_URL, formats and limits
- **4.3** Automated pipelines: directory table + stream + task
- **4.4** Troubleshooting: errors, privileges, cost, best practices, arctic-extract fine-tuning

---

## Function map on one page

| Function | Purpose | Input | Output | Billing |
|---|---|---|---|---|
| `AI_PARSE_DOCUMENT` | Convert a document to text / Markdown (RAG, summarization, full-text) | FILE (`TO_FILE`, `FL_FILTER_PAGES`) | JSON **string** (`content` or `pages[]`, `metadata`) | **per page** |
| `AI_EXTRACT` | Structured extraction of entities, lists, tables based on questions/schema | `text` OR `file` | JSON object `{error, response[, scoring][, citations]}` | **pages (970 tokens/page) + input + output tokens** |
| `SNOWFLAKE.CORTEX.PARSE_DOCUMENT` | Legacy predecessor of AI_PARSE_DOCUMENT | `'@stage', 'path'` | JSON string (`content` / `pages`, `metadata`, `errorInformation`) | per page |
| `<model_build>!PREDICT` (Document AI) | **Decommissioned 16 Mar 2026** | `GET_PRESIGNED_URL(...)` | JSON | – |
| `SNOWFLAKE.CORTEX.FINETUNE(..., 'arctic-extract', ...)` | Fine-tune the extraction model on your own documents | Snowflake Dataset | model in Model Registry → called via `AI_EXTRACT(model => ...)` | – |
| `AI_CLASSIFY`, `AI_COMPLETE`, `AI_SUMMARIZE` | Classification / free-form tasks over documents | text or FILE | – | tokens |

Decision rule:
- "I need the **full text** of the document for **RAG / Cortex Search / summarization**" → `AI_PARSE_DOCUMENT` (LAYOUT when tables and headings matter).
- "I need **specific fields** (invoice number, date, IBAN, line-item table) in a **structured table**" → `AI_EXTRACT`.
- "Same document type, zero-shot is not good enough, I have annotated examples" → **arctic-extract fine-tuning** → `AI_EXTRACT(model => ...)`.
- "Sort an incoming mix of documents" → `AI_PARSE_DOCUMENT` (first page) + `AI_CLASSIFY`, then route to different `AI_EXTRACT` schemas.

---

## 4.1 AI_PARSE_DOCUMENT

### Syntax

```sql
AI_PARSE_DOCUMENT( <file_object> [, <options> ] [, <return_error_details> ] )
```

| Argument | Required | Description |
|---|---|---|
| `file_object` | yes | A value of type **FILE** – typically `TO_FILE('@stage', 'path/file.pdf')`, or `FL_FILTER_PAGES(...)` for page selection. |
| `options` | no | OBJECT with keys `mode`, `page_split`, `page_filter`, `extract_images`. All optional. |
| `return_error_details` | no | BOOLEAN. `TRUE` → returns an OBJECT `{value, error, metadata}` instead of NULL on error. |

### Options – all keys

| Key | Values | Default | Notes |
|---|---|---|---|
| `mode` | `'OCR'`, `'LAYOUT'`, `'AGENTIC'` | **`'OCR'`** | OCR = text only. LAYOUT = text + structure (tables, headings) as **Markdown**. AGENTIC = additionally interprets images/charts (**Preview**). |
| `page_split` | `TRUE` / `FALSE` | `FALSE` | Output as a `pages[]` array. **PDF, PPTX, DOCX only** – other formats return an error. Recommended for documents that exceed the function's token limit. |
| `page_filter` | array `[{'start': n, 'end': m}, ...]` | – | Page selection. `start` inclusive, `end` exclusive, indexes start at 0 (`{'start': 0, 'end': 1}` = first page). **Implies `page_split`.** Do not combine with `FL_FILTER_PAGES`. |
| `extract_images` | `TRUE` / `FALSE` | (not stated, behaves as FALSE) | **Requires LAYOUT.** Returns an `images[]` array with `image_base64`. Max **50 images/document**, images < 4×4 px are skipped. **No extra charge.** In AGENTIC mode = error. |

> ⚠ **Before vs. today:** The syllabus mentions "page_limit" – no such key **exists** in the documentation. Page selection = `page_filter` or `FL_FILTER_PAGES`. If `page_limit` shows up as an answer option, it is probably a distractor.

### Modes in detail

| | OCR | LAYOUT | AGENTIC (Preview) |
|---|---|---|---|
| Returns | Plain text | Markdown (headings `#`, tables `| a | b |`) | Markdown + `images[].results` (image type, summary, details) |
| When | Scans, text-dense documents (contracts, insurance claims, manuals), speed | Tables, structure, RAG with heading-based chunking | Charts, diagrams, infographics, screenshots |
| Tables | Structure lost | Preserved as Markdown tables | yes + structured data from charts |
| Images | no | `extract_images: TRUE` (max 50) | up to **2,000 images/document**, `extract_images` forbidden |
| Billing | per page | per page (images free) | (unverified – docs do not state a different rate) |

`image_type` in AGENTIC: `chart`, `table`, `diagram`, `screenshot`, `document_page`, `infographic`, `photo_with_text`, `other`. Output is best-effort and the schema is **not guaranteed** → validate fields. If one image fails, the rest are returned and that image gets `"description": "error"`.

### Output

The function returns **JSON as a STRING** → use `PARSE_JSON` to read fields (or `TO_VARCHAR` for text). On error it returns **NULL** (unless `return_error_details => TRUE`).

Without page_split:
```json
{
  "content": "Document text or Markdown.",
  "metadata": { "pageCount": 1 }
}
```

With page_split (or page_filter / FL_FILTER_PAGES):
```json
{
  "metadata": { "pageCount": 140, "processedPageCount": 2 },
  "pages": [
    { "index": 0, "content": "Page text.", "dimensions": {"height": 792, "width": 612} },
    { "index": 139, "content": "..." }
  ]
}
```

Facts they ask about:
- `index` is **0-based** and matches the position in the **original** document (the filter does not renumber pages – selecting 7 and 9 returns indexes 7 and 9). Printed page numbers are ignored.
- `pages[]` is present even for a single-page document when page_split is on.
- `metadata.pageCount` = total number of pages in the source; `metadata.processedPageCount` = pages processed and **billed**.
- Legacy PARSE_DOCUMENT returned an `errorInformation` field on error; in AI_PARSE_DOCUMENT with `return_error_details` it is called `error` (docs: "renamed from errorInformation").

Return value by `return_error_details`:

| `return_error_details` | Result |
|---|---|
| FALSE / omitted | on error **NULL** (a multi-row query continues) |
| TRUE | OBJECT `{value, error, metadata}` – `value` = parsed document or NULL, `error` = VARCHAR message or NULL |

### Examples

```sql
-- OCR (default) – scan
SELECT AI_PARSE_DOCUMENT(TO_FILE('@docs.doc_stage', 'scan.pdf'), {'mode': 'OCR'}) AS ocr;

-- LAYOUT per page, read via PARSE_JSON
SELECT PARSE_JSON(
  AI_PARSE_DOCUMENT(
    TO_FILE('@docs.doc_stage', 'report.pdf'),
    {'mode': 'LAYOUT', 'page_split': TRUE}
  )
) AS parsed;

-- Unpack pages into rows
WITH p AS (
  SELECT relative_path,
         PARSE_JSON(AI_PARSE_DOCUMENT(TO_FILE('@docs.doc_stage', relative_path),
                                      {'mode': 'LAYOUT', 'page_split': TRUE})) AS j
  FROM DIRECTORY(@docs.doc_stage)
  WHERE relative_path ILIKE '%.pdf'
)
SELECT relative_path,
       pg.value:index::INT        AS page_index,
       pg.value:content::VARCHAR  AS page_md,
       j:metadata:pageCount::INT  AS page_count
FROM p, LATERAL FLATTEN(input => j:pages) pg;

-- Only the first and last page (FL_FILTER_PAGES)
SELECT PARSE_JSON(
  AI_PARSE_DOCUMENT(
    FL_FILTER_PAGES(TO_FILE('@document_stage', 'report.pdf'), [{'end': 1}, {'start': -1}]),
    {'mode': 'LAYOUT', 'page_split': TRUE}
  )
) AS parsed;

-- Same via the page_filter option (implies page_split)
SELECT AI_PARSE_DOCUMENT(
  TO_FILE('@document_stage', 'report.pdf'),
  {'mode': 'LAYOUT', 'page_filter': [{'start': 0, 'end': 3}]}
);

-- Image extraction (LAYOUT only)
SELECT AI_PARSE_DOCUMENT(
  TO_FILE('@my_stage', 'my_document.pdf'),
  {'mode': 'LAYOUT', 'extract_images': TRUE}
) AS layout_with_images;

-- Error details instead of NULL
SELECT AI_PARSE_DOCUMENT(TO_FILE('@my_stage', 'broken.pdf'), {'mode': 'LAYOUT'}, TRUE) AS r;
-- r:error::VARCHAR contains the message, r:value is NULL

-- Classify documents by their first page
CREATE TABLE documents_table AS
  SELECT TO_FILE('@my_documents', relative_path) AS docs FROM DIRECTORY(@my_documents);

WITH first_pages AS (
  SELECT TO_VARCHAR(AI_PARSE_DOCUMENT(FL_FILTER_PAGES(docs, [{'end': 1}]),
                                      {'mode': 'LAYOUT', 'page_split': TRUE})) AS first_page
  FROM documents_table)
SELECT AI_CLASSIFY(first_page, ['invoice', 'contract', 'statement']) AS doc_type
FROM first_pages;
```

### FL_FILTER_PAGES – page selection

```sql
FL_FILTER_PAGES( <file>, <pages> )   -- returns a FILE with the page selection
```
- `pages` = array of 1–4,096 `{start, end}` objects; `start` inclusive, `end` **always exclusive** (like `ARRAY_SLICE`), indexes start at 0.
- Omitted `start` = first page, omitted `end` = last page. Negative values count from the end: `{'start': -3}` = last 3 pages, `{'end': -1}` = everything except the last page, `{'start': 1, 'end': -1}` = without the cover and back page.
- Ranges beyond the end of the document are **clamped**, not rejected. `[{}]` = the whole document.
- Overlaps are merged (a page is not processed twice), order is always document order.
- Works **only as an argument of AI_EXTRACT / AI_PARSE_DOCUMENT**; elsewhere it is a compilation error. The selection is **not stored** in the FILE value.
- **Cannot be combined** with `page_filter` in a single call (no merging, no precedence).
- Invalid: empty array, `end = 0`, `{'start': 3, 'end': 3}`, NULL in the array, keys other than start/end.
- A selection that yields no page for a particular document: **the AI_PARSE_DOCUMENT row fails**, **AI_EXTRACT returns an empty result**.
- Non-paginated input (TXT) → error.
- Both arguments can be columns → a different selection per row: `FL_FILTER_PAGES(doc, page_ranges)`.

### Legacy SNOWFLAKE.CORTEX.PARSE_DOCUMENT

```sql
SNOWFLAKE.CORTEX.PARSE_DOCUMENT( '@<stage>', '<path>', [ <options> ] )
-- options: {'mode': 'OCR' | 'LAYOUT', 'page_split': TRUE | FALSE}
```
- Difference: takes **stage and path as two strings**, not a FILE. OCR/LAYOUT only, no page_filter / extract_images / AGENTIC.
- Output: `content`, `metadata`, on error **`errorInformation`**; with page_split `pages[]` with `index` and `content`.
- Docs: "legacy, provided for backward compatibility", **to be deprecated by the end of 2026**. New use cases → AI_PARSE_DOCUMENT.

---

## 4.1 AI_EXTRACT

### Syntax

```sql
-- Positional
AI_EXTRACT( <text>, <responseFormat> )
AI_EXTRACT( <file>, <responseFormat> )

-- Named arguments (scores and citation are only available here)
AI_EXTRACT( text => <text> | file => <file>,
            responseFormat => <responseFormat>
            [, scores => TRUE | FALSE ]
            [, citation => TRUE | FALSE ] )

-- Fine-tuned arctic-extract model
AI_EXTRACT( model => '<db.schema.model>', file => <file> [, responseFormat => ...] )
```

- `text` and `file` **cannot** be combined in one call.
- `scores` (default FALSE) → adds a `scoring` object with scores 0–1. Lists and tables get **one aggregated score**, not one per item/cell. Free. Also works with fine-tuned models.
- `citation` (default FALSE, **Preview**) → a `citations` object (note: argument is singular, output is plural). **Requires cross-region inference.** Free. The value must be a constant TRUE/FALSE (NULL = compilation error). Documents → `bounding_boxes` (page + coordinates in % from the top-left corner); text → `text_spans` (`"span-start"`, `"span-end"` – hyphenated keys must be quoted in SQL).
- AI_EXTRACT is the successor of `SNOWFLAKE.CORTEX.EXTRACT_ANSWER` and Document AI `!PREDICT`.

### responseFormat – 4 shapes for entities + list + table

```sql
-- 1) Object label → question
{'name': 'What is the last name of the employee?', 'address': 'What is the address of the employee?'}

-- 2) Array of questions (label = question)
['What is the last name of the employee?', 'What is the address of the employee?']

-- 3) Array of [label, question] pairs
[['name', 'What is the last name of the employee?'], ['address', 'What is the address of the employee?']]

-- 4) JSON schema (string)
{'schema': {'type': 'object', 'properties': {
    'title': {'description': 'What is the title of the document?', 'type': 'string'}}}}

-- List (array of values)
{'schema': {'type': 'object', 'properties': {
    'employees': {'description': 'What are the surnames of employees?', 'type': 'array'}}}}

-- Table
{'schema': {'type': 'object', 'properties': {
    'income_table': {
      'description': 'Income for FY2026Q2',
      'type': 'object',
      'column_ordering': ['month', 'income'],
      'properties': {
        'month':  {'description': 'Month',  'type': 'array'},
        'income': {'description': 'Income', 'type': 'array'}
      }}}}}
```

Schema rules:
- When `responseFormat` contains the `schema` key, **all** questions must be in the schema (it cannot be mixed with other formats, extra keys are not supported).
- The top-level type is always `object`. Sub-objects: **string** (entity), **array** (list), **object with array columns** (table).
- **String is the only supported scalar type** (no number/boolean/date – convert later in SQL).
- `description` gives the model context (e.g. the table name, so it finds the right one).
- `column_ordering` is **case-sensitive**, must match the names in `properties` and the column order in the document.
- You can describe a field without a question: `{'address': 'City, street, ZIP', 'name': 'First and last name'}`.
- `responseFormat` can also be passed as `PARSE_JSON('{"name": "..."}')`.

### Output

```json
{ "error": null,
  "response": {
    "title": "Financial report",
    "employees": ["Smith", "Johnson", "Doe"],
    "income_table": { "income": ["$120 678","$130 123","$150 998"],
                      "month":  ["February","March","April"] } } }
```
With `scores => TRUE` additionally `"scoring": {"scores": {"title": {"score": 0.95}, ...}}`.
Table = **object of per-column arrays** (not an array of rows) → to get rows, `FLATTEN` one column + index.

```sql
-- AI_EXTRACT table to rows
WITH x AS (
  SELECT AI_EXTRACT(file => TO_FILE('@db.schema.files', 'report.pdf'),
                    responseFormat => {'schema': {'type': 'object', 'properties': {
                      'income_table': {'description': 'Income for FY2026Q2', 'type': 'object',
                        'column_ordering': ['month', 'income'],
                        'properties': {'month': {'description': 'Month', 'type': 'array'},
                                       'income': {'description': 'Income', 'type': 'array'}}}}}}) AS r)
SELECT m.value::VARCHAR AS month,
       r:response:income_table:income[m.index]::VARCHAR AS income
FROM x, LATERAL FLATTEN(input => r:response:income_table:month) m;
```

### AI_EXTRACT limits

| Item | Limit |
|---|---|
| Entity questions / call | **max 100** |
| Table questions / call | **max 10**; 1 table question = **10 entity questions** (e.g. 4 tables + 60 entities = 100) |
| Output | **512 tokens per entity**, **4,096 tokens per table** |
| File size | **< 100 MB** |
| Pages | **1,000** with cross-region inference / **125** without |
| Page dimensions | 10,000 × 10,000 px; 50 × 50 inches (3,600 × 3,600 pt) |
| `scale_factor` | 1.0–4.0 (default 1.0) only **without** cross-region; ignored with cross-region |
| Languages | 29 (incl. **Czech**, English, German, Polish, Arabic, Chinese, Japanese …) |

Error behavior:
- **With cross-region inference**: an unprocessable document (> 1,000 pages, corrupted, unsupported format) → the `error` field is populated, **the statement continues**.
- **Without cross-region**: such a file **fails the whole SQL statement**.

### Prompt engineering for extraction questions (from the docs)
- Plain language, be **specific** ("What is the **due date**?", not "What is the date?" when the document has several dates).
- **One value per question.**
- Know what answer you expect; do not expect the model to infer intent or domain knowledge.
- Yes/no questions work ("Is the document signed?"), a missing value → nothing/NULL.
- Tables: one schema per document type; **exact column names** as in the document (including case); **document order**; put repeated header values (invoice number, date) first; a `description` with the table name/number when there are several tables; meaningful names (not `col1`); prefix hierarchical headers with the parent; split long tables by page via `FL_FILTER_PAGES` (4,096-token limit), split dense tables by column; prefix "current/previous" for period comparisons; transpose when row labels are stable.

### AI_EXTRACT examples

```sql
-- From text
SELECT AI_EXTRACT(
  text => 'John Smith lives in San Francisco and works for Snowflake',
  responseFormat => {'name': 'What is the first name of the employee?', 'city': 'What is the address of the employee?'});

-- From all files in a stage (directory table must be enabled)
SELECT relative_path,
       AI_EXTRACT(file => TO_FILE('@db.schema.files', relative_path),
                  responseFormat => ['What is the document ID?', 'What is the address of the company?']) AS r
FROM DIRECTORY(@db.schema.files);

-- Signatures from the last 3 pages
SELECT AI_EXTRACT(
  file => FL_FILTER_PAGES(TO_FILE('@document_stage', 'contract.pdf'), [{'start': -3}]),
  responseFormat => {'signed_by': 'Who signed this agreement?', 'signed_on': 'When was it signed?'});

-- Scores for human-in-the-loop
SELECT r:response:invoice_number::VARCHAR AS invoice_no,
       r:scoring:scores:invoice_number:score::FLOAT AS conf
FROM (SELECT AI_EXTRACT(file => TO_FILE('@inv', 'a.pdf'),
                        responseFormat => {'invoice_number': 'What is the invoice number?'},
                        scores => TRUE) AS r)
WHERE conf < 0.8;   -- send for manual review
```

### Document AI → AI_EXTRACT (migration)

| | Document AI (legacy) | Today |
|---|---|---|
| UI | Document AI in Snowsight, model build, annotation, training | **Decommissioned 16 Mar 2026** (BCR-2156) |
| Inference | `my_build!PREDICT(GET_PRESIGNED_URL(@stage, relative_path), <version>)` (syntax from memory, unverified – the page no longer exists) | `AI_EXTRACT(model => 'db.schema.model', file => TO_FILE(...))` |
| Model | Arctic-TILT | Migrated models in **Model Registry**; new zero-shot = **arctic-extract** |
| Role | `SNOWFLAKE.DOCUMENT_INTELLIGENCE_CREATOR` | `SNOWFLAKE.CORTEX_USER` + **OWNERSHIP** on the model |
| Billing | per page / "messages" | **tokens**: labels `arctic-tilt-entity`, `arctic-tilt-table` in the Service Consumption Table |

Migration: (1) use the banner in the Document AI UI to migrate published/trained models to Model Registry, (2) rewrite pipelines from `!PREDICT` to `AI_EXTRACT(model => ...)`, (3) recommended: export model builds (documents, prompts, annotations) to an internal stage. Models not migrated stop working after decommissioning. A migrated fine-tuned model can be used for inference but **cannot be trained further**. Legacy model: max **100 entities**, **no confidence scores**, default version = latest, change with `ALTER MODEL my_model SET DEFAULT_VERSION = new_version;`.

```sql
SELECT AI_EXTRACT(model => 'my_db.my_schema.my_model',
                  file  => TO_FILE('@db.schema.files', relative_path))
FROM DIRECTORY(@db.schema.files);
```

---

## 4.2 Document preparation

### Stage – encryption and directory table

```sql
-- Internal stage for documents: SSE + directory table
CREATE OR REPLACE STAGE docs.doc_stage
  ENCRYPTION = (TYPE = 'SNOWFLAKE_SSE')
  DIRECTORY  = (ENABLE = TRUE [, AUTO_REFRESH = TRUE]);

-- External S3 stage
CREATE OR REPLACE STAGE docs.s3_stage
  URL = 's3://bucket/docs/'
  STORAGE_INTEGRATION = my_s3_int
  ENCRYPTION = (TYPE = 'AWS_SSE_S3')
  DIRECTORY  = (ENABLE = TRUE, AUTO_REFRESH = TRUE);
```

Facts:
- An internal stage defaults to **`SNOWFLAKE_FULL`** = client-side encryption; such files are **unreadable via pre-signed / file / scoped URLs** (the downloaded file is "scrambled"/corrupted).
- For **unstructured data access** on an internal stage → `ENCRYPTION = (TYPE = 'SNOWFLAKE_SSE')`.
- **The encryption type cannot be changed after the stage is created** → you must create a new stage and copy the files.
- `SNOWFLAKE_SSE` **does not support Tri-Secret Secure** (that requires `SNOWFLAKE_FULL`).
- `GET_PRESIGNED_URL` docs: "Server-side encryption is required on the internal or external stage."
- AI_PARSE_DOCUMENT error: *"The provided file format .bin isn't supported … Ensure the file is stored with server-side encryption."* = the classic symptom of a client-side encrypted stage.

> ⚠ **Before vs. today:** Since 27 Jul 2026 (Preview), AI_EXTRACT and AI_PARSE_DOCUMENT also support **client-side encrypted** stages and accounts with PrivateLink / restrictive network policies. The docs now say "Stage encryption: client-side or server-side". Before that, only server-side encrypted stages (`SNOWFLAKE_SSE`) worked. GET_PRESIGNED_URL and arctic-extract fine-tuning still need SSE.

Directory table:
- `DIRECTORY = (ENABLE = TRUE)` – a catalog of files (`RELATIVE_PATH`, `SIZE`, `LAST_MODIFIED`, `MD5`, `ETAG`, `FILE_URL`), read with `SELECT * FROM DIRECTORY(@stage)`.
- Required for `FROM DIRECTORY(@stage)` and for a **stream on a stage**.
- Manual refresh: `ALTER STAGE my_stage REFRESH;` (after `PUT`).
- `AUTO_REFRESH = TRUE`: external stages via event notifications (S3 SQS/SNS, GCS Pub/Sub, Azure Event Grid); internal stages – **Preview, AWS accounts only** (not GCP/Azure). Default `FALSE`.

### FILE data type and TO_FILE

```sql
TO_FILE( '@stage_name', 'relative_path' )   -- stage + path
TO_FILE( file_url )                          -- stage file URL or scoped URL
TO_FILE( metadata_object )                   -- OBJECT with CONTENT_TYPE, SIZE, ETAG, LAST_MODIFIED + location
TRY_TO_FILE(...)                             -- NULL instead of an error
```
- FILE is a **reference**, not the content. Fields: `STAGE`, `RELATIVE_PATH`, `STAGE_FILE_URL`, `SCOPED_FILE_URL`, `CONTENT_TYPE`, `SIZE`, `ETAG`, `LAST_MODIFIED`.
- When the file changes or is deleted, the FILE value is **not updated** → call `TO_FILE` again.
- FILE cannot be used in `GROUP BY`, `ORDER BY`, `CLUSTER BY`, in hybrid/Iceberg/external tables, in bind variables, or in search optimization.
- `TO_FILE` **does not work in `INSERT ... VALUES`** → use `INSERT ... SELECT`.
- **Watch the slash**: `TO_FILE('@mystage/', 'a.pdf')` → double slash → "file not found".
- `FL_*` functions: `FL_GET_STAGE`, `FL_GET_RELATIVE_PATH`, `FL_GET_CONTENT_TYPE`, `FL_GET_SIZE`, `FL_GET_ETAG`, `FL_GET_LAST_MODIFIED`, `FL_GET_FILE_TYPE`, `FL_GET_STAGE_FILE_URL`, `FL_GET_SCOPED_FILE_URL`, `FL_IS_DOCUMENT`, `FL_IS_IMAGE`, `FL_IS_AUDIO`, `FL_IS_VIDEO`, `FL_IS_COMPRESSED`, `FL_FILTER_PAGES`.

```sql
CREATE TABLE docs_files (f FILE);
INSERT INTO docs_files SELECT TO_FILE(file_url) FROM DIRECTORY(@docs.doc_stage);
SELECT FL_GET_RELATIVE_PATH(f), FL_GET_SIZE(f) FROM docs_files WHERE FL_IS_DOCUMENT(f);
```

### URL functions

| Function | Validity | Who can use it | Typical use |
|---|---|---|---|
| `GET_PRESIGNED_URL(@stage, 'path' [, expiration_sec])` | default **3,600 s**; max **604,800 s (7 days)**, max 3,600 for AWS_ROLE stages and OneLake | anyone with the URL (no login) | Document AI `!PREDICT`, external sharing, BI tools, Streamlit preview |
| `BUILD_SCOPED_FILE_URL(@stage, 'path')` | **24 h** (result cache period) | only the user who generated the URL | UDFs/procedures (`SnowflakeFile`), secure views |
| `BUILD_STAGE_FILE_URL(@stage, 'path')` | permanent | whoever has privileges on the stage | long-lived link, `TO_FILE(BUILD_STAGE_FILE_URL(...))` |

GET_PRESIGNED_URL – gotchas:
- Returns a URL **even for a non-existent file** → XML error `NoSuchKey` in the browser.
- After expiry → access error (AccessDenied / expired request) → regenerate or increase `expiration_time`. In a pipeline, generate the URL **right before** the call, not in advance.
- Privileges: **READ** on an internal stage, **USAGE** on an external stage.
- Azure external stage: works only via a **storage integration**, not via a SAS token.
- Internal stage without `SNOWFLAKE_SSE` → the downloaded file is unreadable.

### Document Processing Playground (Snowsight)
- **AI & ML » AI Studio » Document Processing Playground » Open**. GA **22 Jan 2026** (Preview since 17 Nov 2025).
- The role must have **`SNOWFLAKE.CORTEX_USER`**.
- Upload: **from the local computer** (requires a personal database, select a warehouse) or **Add from stage**.
- Limits: **max 10 documents**, local upload **max 50 MB** per file. Other limits are inherited from AI_EXTRACT / AI_PARSE_DOCUMENT.
- Tabs: **Extraction** (question / list / table as key + question), **Markdown** (= AI_PARSE_DOCUMENT LAYOUT output), **Text** (= OCR output).
- **Code Snippets** (SQL or Python) for local uploads; **Open in Workspaces** for files from a stage – generates code with AI_EXTRACT and AI_PARSE_DOCUMENT.
- Purpose: prototype questions and check output **before** building a production pipeline.

### Limits and formats – comparison

| | AI_PARSE_DOCUMENT | AI_EXTRACT | arctic-extract fine-tuning | Playground |
|---|---|---|---|---|
| Formats | PDF, PPTX, DOCX, JPEG/JPG, PNG, TIFF/TIF, HTML, TXT | PDF, PNG, PPT/PPTX, EML, DOC/DOCX, JPEG/JPG, HTM/HTML, TEXT/TXT, TIF/TIFF, BMP, GIF, WEBP, MD | PDF, PNG, JPG/JPEG, TIFF/TIF | inherited |
| page_split / pagination | PDF, PPTX, DOCX only | – | – | – |
| Max size | **100 MB** | **< 100 MB** | – | **50 MB** (local upload) |
| Max pages | **2,000** | **1,000** (cross-region) / **125** (without) | **64** (AWS US West 2, EU Central 1) / **125** (Azure East US 2) | inherited |
| Resolution | 10,000 × 10,000 px; 33.3 × 33.3 in / 2,400 × 2,400 pt at 300 DPI (the error message, however, says 50 × 50 in) | 10,000 × 10,000 px; 50 × 50 in (3,600 × 3,600 pt) | – | – |
| Languages | 15: Chinese, English, French, German, Hindi, Italian, Norwegian, Polish, Portuguese, Romanian, Russian, Spanish, Swedish, Turkish, Ukrainian (**not Czech**) | 29 incl. **Czech** | – | – |
| Font | ≥ 8 pt | – | – | – |
| Images | 50 (LAYOUT), 2,000 (AGENTIC) | – | – | – |
| Max documents | – | – | ≥ 20 recommended, max 1,000 unique files | 10 |

> Note: older versions of the docs (and therefore possibly exam questions) may have stated different page limits (e.g. 500 pages for parse, 125 for extract). **(unverified)** – when a question offers 2,000 / 1,000 / 125 / 100 MB, stick to the current numbers above.

Page counting for billing (AI_PARSE_DOCUMENT): PDF/DOCX = page; image (JPEG, PNG, TIFF) = 1 page per file; **HTML and TXT = every 3,000 characters** (including the last partial chunk).

---

## 4.3 Automated pipelines

### Pattern: stage → directory table → stream → task → AI function → table

```sql
USE ROLE doc_pipeline_role;

-- 1) Stage with SSE and a directory table
CREATE OR REPLACE STAGE docs.inbox
  ENCRYPTION = (TYPE = 'SNOWFLAKE_SSE')
  DIRECTORY  = (ENABLE = TRUE);

-- 2) Stream on the stage's directory table
CREATE OR REPLACE STREAM docs.inbox_stream ON STAGE docs.inbox;

-- 3) Target tables
CREATE OR REPLACE TABLE docs.parsed_docs (
  relative_path VARCHAR, parsed VARIANT, parsed_at TIMESTAMP_LTZ DEFAULT CURRENT_TIMESTAMP());

CREATE OR REPLACE TABLE docs.invoices (
  relative_path VARCHAR, invoice_number VARCHAR, invoice_date VARCHAR,
  total VARCHAR, line_items VARIANT, extract_error VARCHAR);

-- 4) Task: runs only when the stream has data
CREATE OR REPLACE TASK docs.process_inbox
  WAREHOUSE = doc_wh_m           -- max MEDIUM, larger does not speed it up
  SCHEDULE  = '5 minutes'
  WHEN SYSTEM$STREAM_HAS_DATA('docs.inbox_stream')
AS
INSERT INTO docs.invoices
SELECT relative_path,
       r:response:invoice_number::VARCHAR,
       r:response:invoice_date::VARCHAR,
       r:response:total::VARCHAR,
       r:response:line_items,
       r:error::VARCHAR
FROM (
  SELECT relative_path,
         AI_EXTRACT(
           file => TO_FILE('@docs.inbox', relative_path),
           responseFormat => {'schema': {'type': 'object', 'properties': {
             'invoice_number': {'description': 'What is the invoice number?', 'type': 'string'},
             'invoice_date':   {'description': 'What is the invoice issue date?', 'type': 'string'},
             'total':          {'description': 'What is the total amount due including VAT?', 'type': 'string'},
             'line_items': {'description': 'Invoice line items table', 'type': 'object',
               'column_ordering': ['description', 'quantity', 'amount'],
               'properties': {
                 'description': {'description': 'Description', 'type': 'array'},
                 'quantity':    {'description': 'Quantity', 'type': 'array'},
                 'amount':      {'description': 'Amount', 'type': 'array'}}}}}}) AS r
  FROM docs.inbox_stream
  WHERE METADATA$ACTION = 'INSERT'
    AND relative_path ILIKE '%.pdf'
);

ALTER TASK docs.process_inbox RESUME;   -- tasks are created SUSPENDED!

-- After uploading files (PUT does not work from a Snowsight worksheet; use SnowSQL/CLI or the UI upload)
-- PUT file:///tmp/inv1.pdf @docs.inbox AUTO_COMPRESS = FALSE;
ALTER STAGE docs.inbox REFRESH;         -- without AUTO_REFRESH the stream sees nothing otherwise
EXECUTE TASK docs.process_inbox;        -- manual test
```

Key points:
- A stream on a stage (`CREATE STREAM ... ON STAGE`) requires an **enabled directory table**; it tracks changes to its metadata (`METADATA$ACTION`, `METADATA$ISUPDATE`).
- Without `AUTO_REFRESH`, the stream does not see new files until `ALTER STAGE ... REFRESH` runs.
- `SYSTEM$STREAM_HAS_DATA` in `WHEN` → when there is nothing to process, the task is skipped and **consumes no warehouse credits**.
- The stream offset advances only when it is consumed in a **DML** statement (INSERT/MERGE) within a transaction. A plain SELECT does not empty it.
- **`PUT` with `AUTO_COMPRESS = FALSE`** – otherwise `a.pdf` becomes `a.pdf.gz` and the AI function cannot read it.
- A serverless task (no `WAREHOUSE`, with `USER_TASK_MANAGED_INITIAL_WAREHOUSE_SIZE`) is an alternative.
- Task owner privileges: **EXECUTE TASK** on the account (for serverless **EXECUTE MANAGED TASK**), USAGE on the warehouse, READ on an internal stage (USAGE on an external one), SELECT on the stream, INSERT on the target, plus **CORTEX_USER** (and USE AI FUNCTIONS).

### RAG pipeline: parse → chunk → Cortex Search

```sql
-- Parse (LAYOUT for headings and tables)
CREATE OR REPLACE TABLE docs.raw_text AS
SELECT relative_path,
       TO_VARCHAR(PARSE_JSON(AI_PARSE_DOCUMENT(TO_FILE('@docs.inbox', relative_path),
                                               {'mode': 'LAYOUT'})):content) AS md
FROM DIRECTORY(@docs.inbox);

-- Chunk by Markdown structure
CREATE OR REPLACE TABLE docs.chunks AS
SELECT relative_path, c.value::VARCHAR AS chunk
FROM docs.raw_text,
     LATERAL FLATTEN(SNOWFLAKE.CORTEX.SPLIT_TEXT_RECURSIVE_CHARACTER(md, 'markdown', 1800, 300)) c;
-- alternative: SNOWFLAKE.CORTEX.SPLIT_TEXT_MARKDOWN_HEADER(md, {'#': 'h1', '##': 'h2'}, 1800, 300)
--              → returns objects with chunk + headers

-- Cortex Search service (embedding + incremental refresh handled by the service)
CREATE OR REPLACE CORTEX SEARCH SERVICE docs.doc_search
  ON chunk
  ATTRIBUTES relative_path
  WAREHOUSE = doc_wh_m
  TARGET_LAG = '1 hour'
AS SELECT chunk, relative_path FROM docs.chunks;
```
- `SPLIT_TEXT_RECURSIVE_CHARACTER(text, format, chunk_size, [overlap], [separators])`, `format` = `'none'` or `'markdown'`; chunk_size in **characters**.
- `SPLIT_TEXT_MARKDOWN_HEADER(text, headers_to_split_on, chunk_size, [overlap])`.
- Cortex Search keeps data fresh on its own via `TARGET_LAG` (a dynamic table under the hood). Details in `02a`/`02b`.

### Dynamic tables
AI functions can be used in a dynamic table query (e.g. `CREATE DYNAMIC TABLE ... AS SELECT AI_EXTRACT(...) FROM DIRECTORY(@stage)`). **(unverified)** – the document processing docs only show stream + task; I have not confirmed whether `DIRECTORY()` is supported as a dynamic table source with incremental refresh. On the exam, pick **stream + task**.

### Scenarios

| Customer wants… | Solution |
|---|---|
| Process new invoices from S3 into a table every night | External stage + `DIRECTORY (ENABLE, AUTO_REFRESH)` + stream + task with `SYSTEM$STREAM_HAS_DATA` + AI_EXTRACT with a schema |
| Chatbot over PDF manuals | AI_PARSE_DOCUMENT LAYOUT → SPLIT_TEXT_* → Cortex Search → AI_COMPLETE / Cortex Agent |
| Mix of invoices, contracts and statements in one folder | AI_PARSE_DOCUMENT of the first page (`FL_FILTER_PAGES(f, [{'end': 1}])`) → AI_CLASSIFY → different AI_EXTRACT schemas |
| 300-page annual report, only needs the table on pages 40–42 | `FL_FILTER_PAGES(f, [{'start': 39, 'end': 42}])` in AI_EXTRACT (pays for 3 pages only) |
| Contracts – who signed | AI_EXTRACT over `FL_FILTER_PAGES(f, [{'start': -3}])` |
| Charts and infographics in slide decks for RAG | AI_PARSE_DOCUMENT `mode: 'AGENTIC'` (Preview) |
| Pull images out of a PDF and describe them | LAYOUT + `extract_images: TRUE` → `BASE64_DECODE_BINARY` → AI_EXTRACT / AI_COMPLETE |
| Manual review of uncertain extractions | `scores => TRUE` + threshold (e.g. < 0.8 goes to a review queue) |
| Auditor wants to see where a value came from | `citation => TRUE` (Preview, cross-region) → bounding boxes |
| Zero-shot has low accuracy on specific forms | arctic-extract fine-tuning (≥ 20 annotated documents) |

---

## 4.4 Troubleshooting and optimization

### Error messages

| Message / symptom | Cause | Fix |
|---|---|---|
| `The provided file format .bin isn't supported … Ensure the file is stored with server-side encryption.` | Internal stage with client-side encryption (default SNOWFLAKE_FULL) | New stage with `ENCRYPTION = (TYPE = 'SNOWFLAKE_SSE')`, copy the files (the type cannot be changed) |
| `The provided file format {ext} isn't supported.` | Unsupported format (or `.gz` after PUT with auto-compress) | Convert / `AUTO_COMPRESS = FALSE` |
| Error on a PNG/JPEG/TIFF/HTML/TXT file with `page_split: TRUE` or `page_filter` | page_split is supported **only for PDF, PPTX, DOCX**; page selection needs a paginated input | Drop page_split for images/text (an image is 1 page anyway) |
| `Maximum number of 2000 pages exceeded.` (parse) / `1000` / `125` (extract) | Too many pages | `FL_FILTER_PAGES` / split the file / enable cross-region (extract 125 → 1,000) |
| `Maximum file size of 104857600 bytes exceeded.` | > 100 MB | Split the file / reduce resolution (page_split / page_filter do **not** help, the limit applies to the file) |
| `Page size in pixels exceeds 10000x10000` / `in inches exceeds 50x50` | Page too large | Shrink / resample |
| `Provided file cannot be found.` / `Not found.` | Wrong path, extra slash in the stage name, file deleted, stale FILE value | Check `LIST @stage`, `DIRECTORY()`, call `TO_FILE` again |
| `Provided file cannot be accessed.` | Missing privileges on the stage | `GRANT READ ON STAGE` (internal) / `USAGE` (external) |
| `Document contains language that is not supported.` | Language not on the list (parse: Czech is not!) | AI_EXTRACT (Czech supported) or another approach |
| `The Parse Document function did not respond in the allowed time.` | Timeout | Smaller batches, page filter, retry |
| `Internal error.` | System error | Wait and retry |
| `Invalid OPTIONS … 'extract_images' is not supported when MODE is 'AGENTIC'` | extract_images in AGENTIC | Use LAYOUT |
| `Duplicate feature name found` | Two identical labels in responseFormat | Unique keys |
| `Too many questions: …` | > 100 entities / > 10 tables (table = 10) | Split into several calls |
| `Missing or empty response format` / `Invalid response format` | Missing / invalid JSON | Fix responseFormat |
| `AI_EXTRACT citation must be the constant TRUE or FALSE.` | `citation => NULL` | Constant |
| Pre-signed URL: XML `AccessDenied` / expired | URL expired (default 1 h) | Regenerate, longer `expiration_time` (max 7 days) |
| Pre-signed URL: XML `NoSuchKey` | File does not exist (the function returns a URL anyway) | Check the path |
| Downloaded file is "scrambled" | Internal stage without SSE | `SNOWFLAKE_SSE` |
| Function returns NULL with no error | Default error behavior of AI_PARSE_DOCUMENT | `return_error_details => TRUE`; for AI_EXTRACT read the `error` field |
| Stream empty after upload | Directory table not refreshed | `ALTER STAGE ... REFRESH` or `AUTO_REFRESH` |
| Task does not run | Created as SUSPENDED / missing EXECUTE TASK | `ALTER TASK ... RESUME`, `GRANT EXECUTE TASK ON ACCOUNT` |
| Statement fails because of one bad PDF | AI_EXTRACT without cross-region inference | Enable `CORTEX_ENABLED_CROSS_REGION` → error only in the `error` field |

### Privileges (summary, details in `03-governance.md`)

```sql
USE ROLE ACCOUNTADMIN;
-- AI functions: USE AI FUNCTIONS (granted to PUBLIC by default) + database role CORTEX_USER (or AI_FUNCTIONS_USER)
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_USER TO ROLE doc_pipeline_role;
GRANT USE AI FUNCTIONS ON ACCOUNT TO ROLE doc_pipeline_role;           -- or per function:
-- GRANT USE AI FUNCTION AI_EXTRACT ON ACCOUNT TO ROLE doc_pipeline_role;
-- GRANT USE AI FUNCTION AI_PARSE_DOCUMENT ON ACCOUNT TO ROLE doc_pipeline_role;

-- Stage
GRANT USAGE ON DATABASE docs_db TO ROLE doc_pipeline_role;
GRANT USAGE ON SCHEMA docs_db.docs TO ROLE doc_pipeline_role;
GRANT READ  ON STAGE docs_db.docs.inbox TO ROLE doc_pipeline_role;    -- internal stage: READ
-- GRANT USAGE ON STAGE docs_db.docs.s3_stage TO ROLE doc_pipeline_role; -- external stage: USAGE

-- Pipeline
GRANT EXECUTE TASK ON ACCOUNT TO ROLE doc_pipeline_role;
GRANT USAGE ON WAREHOUSE doc_wh_m TO ROLE doc_pipeline_role;

-- arctic-extract fine-tuning
GRANT CREATE MODEL ON SCHEMA docs_db.models TO ROLE doc_pipeline_role;
```
- Fine-tuned / migrated model at inference: **OWNERSHIP, USAGE or READ** on the model (legacy Document AI model: docs state **OWNERSHIP**).
- Playground: a role with **CORTEX_USER**.

### Cost

| Function | What is billed |
|---|---|
| AI_PARSE_DOCUMENT | **Number of pages** (PDF/DOCX page; image = 1 page; HTML/TXT = 3,000 characters = 1 page). `extract_images` free. With a filter, only `processedPageCount`. |
| AI_EXTRACT | **Pages + input tokens + output tokens**; a page (PDF, DOCX, TIF) = **970 tokens**, an image (JPEG, PNG) = 1 page = 970 tokens. `scores` and `citation` are free. |
| Legacy Document AI model via AI_EXTRACT | tokens, items `arctic-tilt-entity` / `arctic-tilt-table` |
| Warehouse | Separately – for query runtime. **Recommended max MEDIUM**, a larger warehouse **does not speed it up** (processing runs in Cortex). |

Monitoring:

```sql
-- Document processing (PARSE_DOCUMENT, AI_EXTRACT, !PREDICT): pages, documents, credits
SELECT function_name, model_name, operation_name,
       SUM(page_count) AS pages, SUM(document_count) AS docs, SUM(credits_used) AS credits
FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_DOCUMENT_PROCESSING_USAGE_HISTORY
WHERE start_time >= DATEADD('day', -30, CURRENT_TIMESTAMP())
GROUP BY ALL ORDER BY credits DESC;

-- All AI functions incl. AI_PARSE_DOCUMENT (data since 5 Jan 2026; METRICS for parse = {"key":"total","unit":"pages"})
SELECT function_name, model_name, SUM(credits) AS credits
FROM SNOWFLAKE.ACCOUNT_USAGE.CORTEX_AI_FUNCTIONS_USAGE_HISTORY
WHERE start_time >= DATEADD('day', -7, CURRENT_TIMESTAMP())
GROUP BY ALL ORDER BY credits DESC;
```
- `CORTEX_DOCUMENT_PROCESSING_USAGE_HISTORY`: columns `QUERY_ID, CREDITS_USED, START_TIME, END_TIME, FUNCTION_NAME, MODEL_NAME, OPERATION_NAME ('inference' | 'train'), PAGE_COUNT, DOCUMENT_COUNT, FEATURE_COUNT`; hourly aggregation; 365-day retention.
- `CORTEX_AI_FUNCTIONS_USAGE_HISTORY`: `START_TIME, END_TIME, FUNCTION_NAME, MODEL_NAME, QUERY_ID, WAREHOUSE_ID, ROLE_NAMES, QUERY_TAG, USER_ID, METRICS, CREDITS, IS_COMPLETED`; latency ~2 min (SLA 5 min), includes running queries; `CREDITS` **excludes** warehouse credits.
- Older views `CORTEX_FUNCTIONS_USAGE_HISTORY` / `CORTEX_AISQL_USAGE_HISTORY` – see `03-governance.md`.

Best practices for cost and performance:
1. Warehouse **≤ MEDIUM**.
2. **Filter pages** (`FL_FILTER_PAGES` / `page_filter`) – you pay only for processed pages.
3. **Batch**: one `SELECT ... FROM DIRECTORY(@stage)` or a table of FILE values, not a loop over files.
4. **Incrementally**: stream + task, do not reprocess old files; store results (VARIANT) and work with them from there.
5. OCR is faster than LAYOUT – use LAYOUT only when you need the structure.
6. All questions for a document in **one** AI_EXTRACT call (pages are billed per call).
7. Enable **cross-region inference** for AI_EXTRACT (1,000 pages, per-document errors, citations).
8. Prototype questions in the Playground on a few documents.

### arctic-extract fine-tuning

- **GA 20 Apr 2026.** Regions: **AWS US West 2 (Oregon), AWS Europe Central 1 (Frankfurt), Azure East US 2**.
- Uses Cortex Fine-tuning + **Snowflake Datasets**; the resulting model lives in Model Registry, inference via **AI_EXTRACT(model => ...)**.
- Dataset: 3 columns (case-insensitive, any order, extra columns ignored):
  - **`file`** – string path `@db.schema.stage/file.pdf` (internal or named external stage)
  - **`prompt`** – JSON of questions in any responseFormat shape
  - **`response`** – JSON of answers, keys = prompt keys; missing answer = `None`
- Formats: PDF, PNG, JPG/JPEG, TIFF/TIF. Pages/document: **64** (AWS) / **125** (Azure East US 2).
- Recommended **≥ 20 documents**, max **1,000 unique files**, max **100 unique entity** and **10 table** questions; (number of questions × number of pages of all references) ≤ **50,000**.
- Add a row even for questions the base model already handles (to confirm the correct answer).
- Hyperparameter `max_epochs` 2–10 (otherwise automatic).
- Restrictions: **no client-side encrypted stages**, **incompatible with custom network policies**.
- Privileges: USAGE on the dataset's DB/schema, READ on the stage with the documents, USAGE + **CREATE MODEL** on the model schema, **CORTEX_USER**.
- Status: `FINETUNE('DESCRIBE', '<job_id>')`, plus `'SHOW'`, `'CANCEL'`. DESCRIBE returns `status`, `progress`, `trained_tokens`, `training_result` (training/validation loss).

```sql
CREATE OR REPLACE TABLE my_data_table (f FILE, p VARCHAR, r VARCHAR);
INSERT INTO my_data_table (f, p, r)
SELECT TO_FILE('@db.schema.stage', '1.pdf'), '{"net": "What is the net value?"}', '{"net": "3,762.56"}';

CREATE OR REPLACE DATASET my_dataset;
ALTER DATASET my_dataset ADD VERSION 'v1' FROM (
  SELECT FL_GET_STAGE(f) || '/' || FL_GET_RELATIVE_PATH(f) AS "file",
         p AS "prompt",
         r AS "response"
  FROM my_data_table);

SELECT SNOWFLAKE.CORTEX.FINETUNE(
  'CREATE',
  'my_tuned_model',
  'arctic-extract',
  'snow://dataset/db.schema.my_dataset/versions/v1'
  -- [, 'snow://dataset/db.schema.val_ds/versions/v1' ] [, '{"max_epochs": 3}' ]
);

SELECT SNOWFLAKE.CORTEX.FINETUNE('DESCRIBE', '<job_id>');

-- Inference (questions from training) / with overridden questions
SELECT AI_EXTRACT(model => 'db.schema.my_tuned_model', file => TO_FILE('@db.schema.files', 'document.pdf'));
SELECT AI_EXTRACT(model => 'db.schema.my_tuned_model', file => TO_FILE('@db.schema.files', 'document.pdf'),
                  responseFormat => [['name', 'What is the first name of the employee?']]);
```

Training cost: in `CORTEX_DOCUMENT_PROCESSING_USAGE_HISTORY` as `OPERATION_NAME = 'train'` (rate – Service Consumption Table, **unverified**).

---

## Checklist and common traps

- [ ] **AI_PARSE_DOCUMENT default mode = OCR.** LAYOUT = Markdown with tables. AGENTIC = Preview, charts/diagrams.
- [ ] AI_PARSE_DOCUMENT output is a **string** → `PARSE_JSON`. On error **NULL** (until you turn on `return_error_details`).
- [ ] `page_split` only for **PDF, PPTX, DOCX**. `pages[].index` is **0-based** and matches the original.
- [ ] `page_filter`: start inclusive, **end exclusive**, implies page_split. Do not combine with `FL_FILTER_PAGES`. "page_limit" does not exist.
- [ ] `extract_images` **LAYOUT only**, max 50 images, **free**; error in AGENTIC.
- [ ] Legacy `SNOWFLAKE.CORTEX.PARSE_DOCUMENT('@stage', 'path', {...})` – two strings, error in `errorInformation`.
- [ ] AI_EXTRACT output: **`{error, response}`**; a table = **object of column arrays**.
- [ ] responseFormat: object, array of questions, array of pairs, JSON schema. **Schema cannot be mixed** with other formats. **Only `string`** as a scalar. `column_ordering` is case-sensitive.
- [ ] AI_EXTRACT limits: **100 entities / 10 tables** (table = 10 entities), **512 / 4,096 tokens**, **100 MB**, **1,000 / 125 pages**.
- [ ] AI_PARSE_DOCUMENT: **100 MB, 2,000 pages**, 10,000 × 10,000 px, font ≥ 8 pt. **No** Czech (AI_EXTRACT yes).
- [ ] Cross-region inference for AI_EXTRACT: bad file → `error` field, statement keeps running; without it the statement fails. Citations require cross-region.
- [ ] `scores` and `citation` only in **named-argument** syntax; both at no extra charge.
- [ ] **Billing**: parse = per page; extract = pages (970 tokens/page) + input + output tokens. TXT/HTML = 3,000 characters/page. **Warehouse ≤ MEDIUM.**
- [ ] Internal stage for unstructured access / pre-signed URLs: **`ENCRYPTION = (TYPE = 'SNOWFLAKE_SSE')`**, **cannot be changed afterwards**, SSE ≠ Tri-Secret Secure. (Today there is Preview CSE support for AI functions, see above.)
- [ ] `GET_PRESIGNED_URL` default **3,600 s**, max **7 days** (604,800 s); returns a URL even for a non-existent file; READ (internal) / USAGE (external).
- [ ] `BUILD_SCOPED_FILE_URL` = 24 h, caller only; `BUILD_STAGE_FILE_URL` = permanent.
- [ ] Pipeline: **directory table (ENABLE = TRUE) → `CREATE STREAM ... ON STAGE` → task `WHEN SYSTEM$STREAM_HAS_DATA('stream')` → `ALTER TASK ... RESUME`**. Without AUTO_REFRESH, `ALTER STAGE ... REFRESH`.
- [ ] `PUT ... AUTO_COMPRESS = FALSE` (otherwise .gz).
- [ ] Role: **SNOWFLAKE.CORTEX_USER** (+ USE AI FUNCTIONS, granted to PUBLIC by default); task owner **EXECUTE TASK**.
- [ ] **Document AI / `!PREDICT` decommissioned 16 Mar 2026** → AI_EXTRACT (arctic-extract), models migrated to Model Registry.
- [ ] arctic-extract fine-tuning: `FINETUNE('CREATE', model, 'arctic-extract', dataset_uri)`, Dataset with columns **file / prompt / response**, ≥ 20 documents, inference `AI_EXTRACT(model => ...)`.
- [ ] Playground: AI Studio, max **10 documents**, **50 MB** local, tabs Extraction / Markdown (LAYOUT) / Text (OCR), generates SQL/Python.
- [ ] Monitoring: `CORTEX_DOCUMENT_PROCESSING_USAGE_HISTORY` (PAGE_COUNT, DOCUMENT_COUNT, FEATURE_COUNT, OPERATION_NAME) and `CORTEX_AI_FUNCTIONS_USAGE_HISTORY`.

## Sources
- AI_PARSE_DOCUMENT reference: https://docs.snowflake.com/en/sql-reference/functions/ai_parse_document
- Parsing documents (user guide, limits, cost, errors): https://docs.snowflake.com/en/user-guide/snowflake-cortex/parse-document
- Legacy PARSE_DOCUMENT: https://docs.snowflake.com/en/sql-reference/functions/parse_document-snowflake-cortex
- AI_EXTRACT reference: https://docs.snowflake.com/en/sql-reference/functions/ai_extract
- Extracting information with AI_EXTRACT (best practices): https://docs.snowflake.com/en/user-guide/snowflake-cortex/document-extraction
- AI_EXTRACT for legacy Document AI models: https://docs.snowflake.com/en/sql-reference/functions/ai_extract-document-ai
- Document AI decommission (BCR-2156): https://docs.snowflake.com/en/release-notes/bcr-bundles/un-bundled/bcr-2156
- FL_FILTER_PAGES: https://docs.snowflake.com/en/sql-reference/functions/fl_filter_pages
- arctic-extract fine-tuning: https://docs.snowflake.com/en/user-guide/snowflake-cortex/arctic-extract-finetuning
- Document Processing Playground: https://docs.snowflake.com/en/user-guide/snowflake-cortex/document-processing-playground
- Cortex AI Functions for documents (overview): https://docs.snowflake.com/en/user-guide/snowflake-cortex/ai-documents
- TO_FILE: https://docs.snowflake.com/en/sql-reference/functions/to_file
- FILE data type: https://docs.snowflake.com/en/sql-reference/data-types-unstructured
- GET_PRESIGNED_URL: https://docs.snowflake.com/en/sql-reference/functions/get_presigned_url
- BUILD_SCOPED_FILE_URL: https://docs.snowflake.com/en/sql-reference/functions/build_scoped_file_url
- Unstructured data intro (SSE): https://docs.snowflake.com/en/user-guide/unstructured-intro
- Directory table pipeline (stream + task): https://docs.snowflake.com/en/user-guide/data-load-dirtables-pipeline
- Auto refresh directory tables: https://docs.snowflake.com/en/user-guide/data-load-dirtables-auto
- CSE support release note (7/2026): https://docs.snowflake.com/en/release-notes/2026/other/2026-07-27-ai-extract-parse-document-cse-network-restrictions
- Privileges for AI functions: https://docs.snowflake.com/en/user-guide/snowflake-cortex/aisql-privileges-and-access
- CORTEX_DOCUMENT_PROCESSING_USAGE_HISTORY: https://docs.snowflake.com/en/sql-reference/account-usage/cortex_document_processing_usage_history
- CORTEX_AI_FUNCTIONS_USAGE_HISTORY: https://docs.snowflake.com/en/sql-reference/account-usage/cortex_ai_functions_usage_history
