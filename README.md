# DocuMind RAG — Production-Ready Document Q&A

A full-stack Retrieval-Augmented Generation (RAG) application built with **FastAPI**, **PostgreSQL + `pgvector`** (Supabase-ready), and **React + TypeScript**.




## Production Guardrails & Edge Cases Handled

- **Upload Size Limits (Dual Enforcement)**: Early `Content-Length` check (`413`) + streaming 1 MB chunk reader that aborts immediately if a client spoofs headers.
- **File Type & Magic-Byte Validation**: Allows `.pdf`, `.docx`, `.txt`, `.md`, `.csv` and verifies file headers (`%PDF-`, `PK\x03\x04`, no null bytes in text) to block disguised binaries (`415`).
- **Empty, Encrypted & Scanned PDFs**: Rejects 0-byte files (`400`), password-protected PDFs (`422`), and image-only/scanned PDFs with 0 extractable text (`422`).
- **SHA-256 Deduplication**: Uploading an identical file returns the existing indexed document (`deduplicated: true`) instead of re-embedding.
- **Workspace Quota & Filename Sanitization**: Enforces `MAX_DOCUMENTS` (`409`) and strips path-traversal/control characters from filenames.
- **Follow-up retrieval**: For likely references such as “its budget”, the configured chat model can select a subject copied from the six most recent messages (first 500 characters each). Search uses the resolved question; generation keeps the original. Ambiguous or invalid resolutions fall back to the original query.
- **Hybrid search and reranking**: Combines pgvector cosine similarity and PostgreSQL full-text search via Reciprocal Rank Fusion. If more than `TOP_K_CHUNKS` candidates compete, the configured chat model scores a shortlist (up to 18 passages at default K, 18,000 text characters maximum). Scores below `MIN_RERANK_SCORE` (default 50/100) are excluded even from neighbor expansion. Invalid or unavailable scores fall back to RRF. Set `RERANK_ENABLED=false` for RRF only.
- **Retrieval context**: Each page is sliced at natural boundaries with up to `CHUNK_SIZE` new characters plus `CHUNK_OVERLAP` preceding characters. After ranking, one query fetches adjacent chunks, including across page breaks. Direct hits get priority under `MAX_CONTEXT_CHARS` (12,000 by default; raw source text only). Citations flag adjacent context separately.
- **Citations**: References use request-local IDs. The API assigns filenames and pages from retrieved metadata, numbers the surviving sources in first-use order and selects excerpts around matching claims. The streaming endpoint sends final citations before the done event, not before generation. With no accepted references, `grounded` is false. An accepted reference is a text-overlap check, not proof of every claim.
- **Optional strict verification**: Set `VERIFY_CLAIMS=true` to check the complete draft against its cited excerpts with a second model pass. Both endpoints withhold unverifiable drafts, including on a missing verdict. This delays the first token and delivers the verified answer as one SSE token. Default false preserves incremental streaming. Model judgments can still be wrong.
- **Provider usage**: Rewriting, reranking and strict verification can each add one chat-provider request per question (five-second timeout each). The app charges one daily chat unit per user question, not per internal provider call. Provider quotas can run out earlier.
- **Rate limiting**: Independent sliding windows for each user and IP; chat and streaming share counters. A rejected request returns `429` + `Retry-After`.

## Shared limits and query cache

For local Redis, run `docker compose up -d redis` and set `REDIS_URL=redis://127.0.0.1:6379/0` in the backend environment. For Render, set **REDIS_URL** as a backend secret using the provider's Redis TCP connection string (for example, `rediss://default:<password>@<host>:<port>` for Upstash, **not** an HTTPS REST endpoint). Use a dedicated instance per environment with Lua scripting enabled, enough memory and no eviction of quota keys. Do not put credentials in Vercel or Git.

After restarting, check `GET /api/health`: `redis: connected` means PING succeeded. `disabled` means no URL: limits are process-local and reset on restart; vector caching is off. `error` means degraded service. If shared admission checks fail, new AI requests return a retryable 503 instead of silently bypassing quotas. A cache-only failure falls back to fresh embedding. Document listing and deletion do not require Redis.

| Operation | Per user/min | Per IP/min | Per user/day (UTC) | Concurrent AI operations per user |
| --- | ---: | ---: | ---: | ---: |
| Chat (ask + stream) | 30 | 150 | 200 retrieval attempts | 2 |
| Upload | 10 | 50 | 5,000 input chunks | 1 |

See [.env.example](.env.example) for overrides. Minute limits apply to authenticated requests reaching the handler. Daily usage is charged immediately before retrieval or document embedding, including provider failures, not for duplicates or an empty workspace. These are workload limits, not a token or billing cap. The concurrent slot covers AI work through the response, including streaming; abandoned Redis slots expire after an hour. Use trusted proxy IPs in Uvicorn's `FORWARDED_ALLOW_IPS` so the ASGI client address reflects the end user. Do not trust arbitrary forwarded headers.

Query vectors expire after `QUERY_CACHE_TTL_SECONDS` (default 3600; 0 disables caching). Keys hash the user, embedding provider, model, dimensions and resolved search question. Treat vectors as private data. No document text, answers or retrieval results are cached and every request still checks ownership. To run Redis integration tests, set `TEST_REDIS_URL` to a disposable loopback Redis URL and run the backend test suite. Tests use synthetic data and never flush Redis.

---

## QA & API Testing

**Deployment checks:** On Render (`RENDER=true`) or with `ENVIRONMENT=production`, startup checks the database setting, HTTPS Supabase URL, anon key, selected provider keys and explicit HTTPS CORS origins. Use server-side secrets, never frontend variables for database or AI credentials. Review historical logs for Gemini keys previously sent in URLs; rotate any exposed key. Existing documents gain neighbour retrieval immediately; changed overlap applies only to newly indexed content. Identical reuploads are deduplicated, not reindexed.

**Concurrent uploads:** A short per-owner transaction reserves a processing row before parsing and embedding. A matching in-progress upload returns 409. Failed operations release the reservation; the next upload for that user reclaims interrupted reservations older than one hour. A processing document cannot be searched.

**PostgreSQL regression test:** Point the backend process's `DATABASE_URL` at a disposable local PostgreSQL database named `rag_p0_test` with pgvector available. Run `python -m pytest -q` from `backend`. The integration test initializes the schema and uses simulated AI providers; it skips on other database names or non-loopback hosts.

- **Test Cases (20 Cases):** [TEST_CASES.md](docs/testing/TEST_CASES.md) — Normal, boundary (`10 MB`, `10 MB + 1B`, `0B`, `2000`/`2001` chars, quota `50`), invalid (renamed `.exe` as `.pdf`, binary `.txt`), and security (`401`, cross-user `404`, path traversal).
- **Bug Report Log:** [BUG_REPORT.md](docs/testing/BUG_REPORT.md) — Production bugs discovered and fixed during deployment, with reproduction steps and screenshots.
- **Postman Collection & Environment:**
  - [DocMind-RAG.postman_collection.json](postman/DocMind-RAG.postman_collection.json)
  - [DocMind-Production.postman_environment.json](postman/DocMind-Production.postman_environment.json)
- **Orivanta benchmark:** [Evaluation and known limitations](docs/testing/ORIVANTA_RAG_RESULTS.md). The normal suite checks excerpts against the real DOCX offline. To run all 20 streamed questions, use the disposable loopback `rag_p0_test` database above, configure embedding/chat credentials, set `RUN_ORIVANTA_BENCHMARK=1`, and run `python -m pytest -q tests/test_orivanta.py` from `backend`. Only the DOCX is indexed. This consumes provider quota; marker checks are not a semantic judge. `RUN_LIVE_RAG_TESTS=1` separately enables the shorter model checks.
- **Automated Test Suite (`pytest`):**
  ```bash
  cd backend
  pytest -v
  ```
