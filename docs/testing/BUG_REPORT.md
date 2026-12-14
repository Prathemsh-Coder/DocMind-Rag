# DocMind RAG — Bug Report Log

All bugs below were discovered during live end-to-end testing of **DocMind** across Vercel (`https://doc-mind-rag-ten.vercel.app`), Render (`https://docmind-rag-u1qv.onrender.com`), Supabase, and UptimeRobot.

---

## BUG-001: CORS Preflight `400 Bad Request` on `/api/chat/stream`

- **Severity:** High (Blocks all chat requests in production)
- **Status:** Fixed (`bf4bf4c`)
- **Environment:** Production (Vercel → Render FastAPI)
- **Screenshot:**

![BUG-001 CORS Preflight 400](screenshots/bug-001-cors-preflight.png)

### Steps to Reproduce
1. Open `https://doc-mind-rag-ten.vercel.app`.
2. Type `"hi"` in the chat composer and press **Enter**.
3. Open Chrome DevTools → **Network** tab.

### Expected Result
`OPTIONS /api/chat/stream` returns `200 OK` with `Access-Control-Allow-Origin: https://doc-mind-rag-ten.vercel.app`, followed by a `200 OK` SSE stream.

### Actual Result
`OPTIONS /api/chat/stream` returned `400 Bad Request` (`PreflightMissingAllowOriginHeader`), and the UI displayed `Failed to fetch`.

### Root Cause & Fix
`ALLOWED_ORIGINS` did not match the deployed Vercel origin (or included a trailing slash). Updated `Settings.cors_origins` in `backend/app/config.py` to strip trailing slashes (`o.strip().rstrip("/")`) and set `ALLOWED_ORIGINS=https://doc-mind-rag-ten.vercel.app` in Render.

---

## BUG-002: File Re-Upload Masked as CORS Error Due to Legacy Unique Index & Middleware Order

- **Severity:** Critical (Blocks uploading previously indexed files after multi-user migration)
- **Status:** Fixed (`82a0f32`)
- **Environment:** Production (Render + Supabase PostgreSQL)
- **Screenshot:**

![BUG-002 Upload CORS and 500](screenshots/bug-002-upload-cors-500.png)

### Steps to Reproduce
1. Sign in with Google on `https://doc-mind-rag-ten.vercel.app`.
2. Upload `drdo internship.pdf` (which had been uploaded before multi-user `owner_id` isolation was added).
3. Observe Chrome DevTools **Console**.

### Expected Result
`POST /api/documents/upload` succeeds (`201 Created`) and scopes the document to the signed-in user's `owner_id`.

### Actual Result
Browser reported `blocked by CORS policy: No 'Access-Control-Allow-Origin' header is present` (`net::ERR_FAILED`).

### Root Cause & Fix
1. SQLAlchemy's earlier `unique=True, index=True` on `documents.sha256_hash` created a unique index `ix_documents_sha256_hash` (not a constraint), causing an unhandled `IntegrityError` (`500`).
2. `CORSMiddleware` was registered *before* `request_id_middleware`, so unhandled `500`s exited without CORS headers.
- Fixed in `backend/app/db.py` (drop `ix_documents_sha256_hash`, recreate as non-unique, enforce unique index on `(owner_id, sha256_hash)`) and `backend/app/main.py` (register `CORSMiddleware` last so it is outermost).

---

## BUG-003: UptimeRobot Health Monitor Failing with `405 Method Not Allowed`

- **Severity:** Medium (False downtime alerts & Render free-tier sleep)
- **Status:** Fixed (`6c2b7d3`)
- **Environment:** Production (UptimeRobot → Render `/api/health`)
- **Screenshot:**

![BUG-003 UptimeRobot 405](screenshots/bug-003-uptimerobot-405.png)

### Steps to Reproduce
1. Create a standard `HTTP(s)` monitor in UptimeRobot pointing to `https://docmind-rag-u1qv.onrender.com/api/health`.
2. Wait for the first check.

### Expected Result
Monitor reports **Up** (`200 OK`).

### Actual Result
Monitor stayed **Ongoing Down** with root cause `405 Method Not Allowed`.

### Root Cause & Fix
UptimeRobot free monitors send `HEAD` requests by default, while FastAPI's `@router.get("/health")` only accepted `GET`. Updated `backend/app/routers/health.py` to `@router.api_route("/health", methods=["GET", "HEAD"])`.

---

## BUG-004: Supabase PostgREST Exposed `documents` and `document_chunks` Without RLS

- **Severity:** High (Security)
- **Status:** Fixed (`f43198d`)
- **Environment:** Production (Supabase `public` schema)

### Steps to Reproduce
1. Inspect `documents` and `document_chunks` tables in Supabase after `Base.metadata.create_all`.
2. Check whether Row Level Security (RLS) is enabled.

### Expected Result
Direct PostgREST queries using the public `sb_publishable_...` key cannot read or mutate rows.

### Actual Result
Tables were created in `public` schema without `ROW LEVEL SECURITY` enabled.

### Root Cause & Fix
Added `ALTER TABLE documents ENABLE ROW LEVEL SECURITY;` and `ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY;` (with no public policies) in `backend/app/db.py` `init_db()`.

---

## BUG-005: Email Signup Fails with `Error sending confirmation email` Using Resend Sandbox

- **Severity:** Medium
- **Status:** Mitigated (Switched back to default / documented Gmail & Brevo SMTP)
- **Environment:** Production (Supabase Auth + Resend `onboarding@resend.dev`)
- **Screenshot:**

![BUG-005 Signup Email Error](screenshots/bug-005-signup-email.png)

### Steps to Reproduce
1. Enable Custom SMTP in Supabase using Resend's sandbox sender `onboarding@resend.dev`.
2. On `https://doc-mind-rag-ten.vercel.app`, switch to **Sign up** and submit `jayraut224@gmail.com`.

### Expected Result
Confirmation email is delivered to `jayraut224@gmail.com`.

### Actual Result
Signup fails with `Error sending confirmation email`.

### Root Cause & Fix
Resend's unverified `onboarding@resend.dev` sender restricts delivery to the Resend account owner's email only. Reverted to default SMTP (or use Gmail SMTP / Brevo / verified custom domain for arbitrary recipients).
