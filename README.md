# DocuMind RAG — Production-Ready Document Q&A

A full-stack Retrieval-Augmented Generation (RAG) application built with **FastAPI**, **PostgreSQL + `pgvector`** (Supabase-ready), and **React + TypeScript**.




## Production Guardrails & Edge Cases Handled

- **Upload Size Limits (Dual Enforcement)**: Early `Content-Length` check (`413`) + streaming 1 MB chunk reader that aborts immediately if a client spoofs headers.
- **File Type & Magic-Byte Validation**: Allows `.pdf`, `.docx`, `.txt`, `.md`, `.csv` and verifies file headers (`%PDF-`, `PK\x03\x04`, no null bytes in text) to block disguised binaries (`415`).
- **Empty, Encrypted & Scanned PDFs**: Rejects 0-byte files (`400`), password-protected PDFs (`422`), and image-only/scanned PDFs with 0 extractable text (`422`).
- **SHA-256 Deduplication**: Uploading an identical file returns the existing indexed document (`deduplicated: true`) instead of re-embedding.
- **Workspace Quota & Filename Sanitization**: Enforces `MAX_DOCUMENTS` (`409`) and strips path-traversal/control characters from filenames.
- **Hybrid Search (Vector + Keyword FTS + RRF)**: Combines `pgvector` HNSW cosine similarity with PostgreSQL `tsvector` full-text search via Reciprocal Rank Fusion so exact IDs, acronyms, and semantic queries all retrieve accurately.
- **Retrieval context**: Each page is sliced at natural boundaries with up to `CHUNK_SIZE` new characters plus `CHUNK_OVERLAP` preceding characters. After ranking, one query fetches adjacent chunks, including across page breaks. Direct hits get priority under `MAX_CONTEXT_CHARS` (12,000 by default; raw source text only). Citations flag adjacent context separately.
- **Grounding**: Chunks are marked as untrusted reference data. If neither vector nor full-text search returns a hit, generation is skipped. A grounded response indicates context was retrieved, not that every claim was verified.
- **Rate Limiting & Retries**: Sliding-window per-IP rate limiting (`429` + `Retry-After`) on upload and chat endpoints, plus exponential-backoff retries on transient upstream LLM/embedding errors.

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
- **Automated Test Suite (`pytest`):**
  ```bash
  cd backend
  pytest -v
  ```
