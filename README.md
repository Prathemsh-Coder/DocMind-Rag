# DocuMind RAG — Production-Ready Document Q&A

A full-stack Retrieval-Augmented Generation (RAG) application built with **FastAPI**, **PostgreSQL + `pgvector`** (Supabase-ready), and **React + TypeScript**.

---

## Database Recommendation: Which DB Should You Use?

**Recommended: PostgreSQL + `pgvector` (e.g., Supabase)** — which is what this project uses.

| Option | Best For | Why / Tradeoffs |
| --- | --- | --- |
| **Supabase (PostgreSQL + `pgvector`)** *(Recommended)* | 95% of production RAG apps (up to ~10M–50M chunks) | Single ACID database for document metadata, chunks, full-text search (`tsvector`), and HNSW vector indexes (`pgvector`). Built-in Auth, Storage, and Row-Level Security (RLS) for multi-tenancy. Zero dual-write sync bugs. |
| **Self-hosted Postgres + `pgvector`** | On-prem / VPC / Docker deployments | Exact same SQL/HNSW/hybrid-search stack without vendor lock-in (included in `docker-compose.yml`). |
| **Qdrant / Pinecone / Milvus** | 50M+ vectors or ultra-high-QPS distributed sharding | Dedicated vector engines shine at massive scale, but require syncing metadata/deletes with a separate relational DB. |
| **Chroma (local)** | Quick prototypes only | Great for notebooks, not ideal for concurrent multi-user production writes or hybrid SQL+FTS queries. |

To deploy against **Supabase**, simply replace `DATABASE_URL` in `.env` with your Supabase Postgres connection string (with `?ssl=require`).

---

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

## Quickstart

### 1. Start PostgreSQL + `pgvector`
```bash
cp .env.example .env
# Add your OPENAI_API_KEY in .env (or set LLM_PROVIDER=ollama & EMBEDDING_PROVIDER=ollama)
docker compose up -d
```

### 2. Run the Backend
```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### 3. Run the Frontend
```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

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
