# Coding Agent Session Transcript — Building & Securing DocMind RAG

**Project:** DocMind — Multi-User Grounded RAG Application  
**Live App:** https://doc-mind-rag-ten.vercel.app  
**GitHub Repo:** https://github.com/Prathemsh-Coder/DocMind-Rag  
**Agent:** Antigravity (Google Deepmind)  
**Outcome:** Built from an empty directory (`d:\rag`) to a deployed, multi-tenant, security-hardened RAG app with 25 automated `pytest` tests, 20 QA test cases, bug logs, and a Postman collection.

---

## Turn 1 — Architecture, Production Guardrails & Database Selection
**User:**
> Create a production-ready RAG application where users can upload documents and ask questions. Enforce upload limits and handle edge cases (empty files, oversized files, spoofed file types, encrypted/scanned PDFs). Also recommend which database we should use (e.g., Supabase vs. dedicated vector DBs) and why.

**Agent Summary:**
- Recommended **PostgreSQL + `pgvector` (Supabase-ready)** over separate vector DBs for 95% of production RAG workloads: single ACID source of truth (no dual-write sync bugs), native Hybrid Search (HNSW cosine similarity + `tsvector` GIN full-text search with Reciprocal Rank Fusion), and Row-Level Security (RLS).
- Scaffolded FastAPI backend (`d:\rag\backend`) + React/TypeScript/Vite frontend (`d:\rag\frontend`) + Docker `pgvector/pgvector:pg16`:
  - Streaming 1 MB chunk reader enforcing `MAX_FILE_SIZE_MB=10` (`413`) even with spoofed `Content-Length` headers.
  - Magic-byte verification (`%PDF-`, `PK\x03\x04`, binary `\x00` rejection), path-traversal filename sanitization, encrypted/scanned PDF detection, and SHA-256 deduplication.
  - Recursive chunker (`800` chars, `150` overlap) + Hybrid Search (RRF `k=60`) + `<context_chunk>` prompt-injection delimiters.
- **Verification:** `14 passed` in `pytest`, `tsc && vite build` passed.

---

## Turn 2 — Hosting Strategy: Groq LLM + Gemini Cloud Embeddings
**User:**
> Can we use the Groq API instead of OpenAI for fast inference? And since I want to host this project, what embedding provider should I pair with Groq instead of running local Ollama?

**Agent Summary:**
- Explained that Groq hosts fast OpenAI-compatible chat inference (`llama-3.3-70b-versatile`) but does not host text embeddings.
- Added native `groq` support in `llm.py` and free-tier **Google Gemini Embeddings** (`gemini-embedding-001`, `768` dims) in `embeddings.py` so the backend runs cleanly in a lightweight container without GPU/heavy RAM.
- Tested live against Gemini's API (`embed_texts(['hello world'])` → `768` dims) and fixed `text-embedding-004` (`404`) → `gemini-embedding-001`.

---

## Turn 3 — Local `pgvector` Verification & Port Conflict Debugging
**User:**
> Start the stack locally and show me how to inspect chunks and embeddings in pgAdmin.

**Agent Summary:**
- Discovered Windows local Postgres was already bound to port `5432` (causing `InvalidPasswordError` for user `rag`).
- Remapped Docker `rag-postgres` to `5433:5432`, restarted services, and verified `GET /api/health` (`"pgvector": true`).
- Provided pgAdmin connection details and SQL queries to inspect `documents`, `document_chunks`, `vector_dims(embedding)`, and vector previews.

---

## Turn 4 — UI/UX Polish (Minimal Dark & Warm Light Mode)
**User:**
> Update the UI to be minimal and polished: rename to DocMind, make the left panel slightly wider with smooth rounded edges, and add a warm light-mode appearance with serif typography and a two-row composer card.

**Agent Summary:**
- Redesigned `DocumentSidebar.tsx`, `ChatArea.tsx`, and `index.css` with Light/Dark theme persistence (`localStorage`), `Newsreader` editorial serif greeting, floating `330px` rounded sidebar (`20px` radius), and native `<dialog>` delete confirmation modal.
- **Verification:** `tsc && vite build` passed.

---

## Turn 5 — Migrating to Managed Supabase + Deployment (Render & Vercel)
**User:**
> Now we are migrating to Supabase and hosting the backend on Render and frontend on Vercel. Set up the Supabase connection string, handle IPv4 pooler compatibility, and configure CORS and UptimeRobot keep-alive.

**Agent Summary:**
- Selected **Session pooler** (`aws-1-ap-northeast-1.pooler.supabase.com:5432`) for IPv4 compatibility and added `statement_cache_size=0` in `db.py` for Supabase pooler safety.
- Added `VITE_API_BASE_URL` in `client.ts` and `.gitignore` (verifying `.env` is excluded).
- Deployed backend to Render (`https://docmind-rag-u1qv.onrender.com`) and frontend to Vercel (`https://doc-mind-rag-ten.vercel.app`).

---

## Turn 6 — Security Catch: Multi-User Isolation, Google OAuth & RLS
**User:**
> Right now every user sees the same documents, which means our app is not secure for multiple users. Add full authentication with Supabase Auth (Email + Google Sign-In) and scope all documents per user. Also check our app for any remaining security gaps.

**Agent Summary:**
- Implemented JWT verification in `backend/app/auth.py` (`GET {SUPABASE_URL}/auth/v1/user` with 30s hash cache) and scoped every route (`GET`, `POST /upload`, `DELETE`, `/ask`, `/stream`) and hybrid-search SQL query by `Document.owner_id == user.id`.
- Replaced global `sha256_hash` uniqueness with a per-user composite unique index `(owner_id, sha256_hash)`.
- Added `AuthScreen.tsx` (Email/Password + Google OAuth) and `Authorization: Bearer` headers in `client.ts`.
- **Security Audit Fix:** Enabled PostgreSQL **Row-Level Security (RLS)** on `documents` and `document_chunks` with no public policies so Supabase's PostgREST/anon key cannot read tables directly.

---

## Turn 7 — Live Production Debugging (CORS, Legacy Index, UptimeRobot `405`)
**User:**
> DevTools shows `OPTIONS /api/chat/stream` returning `400`, file re-upload failing with a CORS error, and UptimeRobot reporting `405 Method Not Allowed` on `/api/health`. Diagnose and fix all three.

**Agent Summary:**
- **CORS `400` (`BUG-001`):** Stripped trailing slashes in `Settings.cors_origins` and matched `ALLOWED_ORIGINS` to `https://doc-mind-rag-ten.vercel.app`.
- **Upload `500` masked as CORS (`BUG-002`):** Diagnosed that `OPTIONS` returned `200`, while `POST` hit an `IntegrityError` on the legacy `ix_documents_sha256_hash` index and exited before `CORSMiddleware` because `request_id_middleware` was outermost. Dropped/recreated `ix_documents_sha256_hash` as non-unique and registered `CORSMiddleware` last.
- **UptimeRobot `405` (`BUG-003`):** Free monitors send `HEAD` requests by default; updated `/api/health` to `@router.api_route("/health", methods=["GET", "HEAD"])`.

---

## Turn 8 — Formal QA Suite: 20 Test Cases, Bug Log & Postman Collection
**User:**
> Write 15–20 test cases covering normal, invalid, and boundary inputs (such as a file just over 10 MB and a renamed file type). Log all bugs with reproduction steps, screenshots, expected vs. actual results, test the APIs in Postman, save the collection, and push everything to GitHub.

**Agent Summary:**
- Created `docs/testing/TEST_CASES.md` (20 cases across normal, boundary, invalid, and security categories) and `backend/tests/test_edge_cases.py` (**25 passing `pytest` tests**).
- Created `docs/testing/BUG_REPORT.md` with 5 real production bugs and screenshots (`docs/testing/screenshots/`).
- Saved `postman/DocMind-RAG.postman_collection.json` (11 requests with `pm.test()` assertions) + `postman/DocMind-Production.postman_environment.json` and pushed all artifacts to GitHub (`8dd20cd`).
