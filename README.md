# DocuMind RAG — Production-Ready Document Q&A

A full-stack Retrieval-Augmented Generation (RAG) application built with **FastAPI**, **PostgreSQL + `pgvector`** (Supabase-ready), and **React + TypeScript**.




## Production Guardrails & Edge Cases Handled

- **Upload Size Limits (Dual Enforcement)**: Early `Content-Length` check (`413`) + streaming 1 MB chunk reader that aborts immediately if a client spoofs headers.
- **File Type & Magic-Byte Validation**: Allows `.pdf`, `.docx`, `.txt`, `.md`, `.csv` and verifies file headers (`%PDF-`, `PK\x03\x04`, no null bytes in text) to block disguised binaries (`415`).
- **Empty, Encrypted & Scanned PDFs**: Rejects 0-byte files (`400`), password-protected PDFs (`422`), and image-only/scanned PDFs with 0 extractable text (`422`).
- **SHA-256 Deduplication**: Uploading an identical file returns the existing indexed document (`deduplicated: true`) instead of re-embedding.
- **Workspace Quota & Filename Sanitization**: Enforces `MAX_DOCUMENTS` (`409`) and strips path-traversal/control characters from filenames.
- **Hybrid Search (Vector + Keyword FTS + RRF)**: Combines `pgvector` HNSW cosine similarity with PostgreSQL `tsvector` full-text search via Reciprocal Rank Fusion so exact IDs, acronyms, and semantic queries all retrieve accurately.
- **Groundedness & Prompt Injection Defense**: Chunks are wrapped in `<context_chunk>` delimiters treated as untrusted data; if no chunk passes `MIN_SIMILARITY_SCORE`, the API short-circuits without calling the LLM.
- **Rate Limiting & Retries**: Sliding-window per-IP rate limiting (`429` + `Retry-After`) on upload and chat endpoints, plus exponential-backoff retries on transient upstream LLM/embedding errors.

---

## QA & API Testing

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
