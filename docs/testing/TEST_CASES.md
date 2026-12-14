# DocMind RAG — QA Test Cases (20 Cases)

**Application:** DocMind RAG (`https://doc-mind-rag-ten.vercel.app`)  
**API Base URL:** `https://docmind-rag-u1qv.onrender.com`  
**Scope:** Functional, Boundary, Negative, File-Validation, Security/Auth, and Hybrid RAG Retrieval

| ID | Category | Test Case Title | Input / Preconditions | Expected Result | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **TC-01** | Normal | Health check (`GET` & `HEAD`) | Send `GET /api/health` and `HEAD /api/health` (no auth) | `200 OK`; JSON has `"status":"ok"`, `"pgvector":true` | Pass |
| **TC-02** | Normal | Upload valid `.txt` / `.md` / `.pdf` | Authenticated user uploads valid `1.0 MB` PDF (`drdo internship.pdf`) | `201 Created`; chunks & 768-dim embeddings saved in Supabase | Pass |
| **TC-03** | Normal | Grounded Q&A with citations | Ask `"what is the deadline"` on indexed PDF via `/api/chat/stream` | `200 OK` SSE stream; `grounded: true`, cites `[drdo internship.pdf, p.3]` | Pass |
| **TC-04** | Normal | Scoped Q&A (`document_ids` filter) | Select 1 document checkbox and ask a question | Retrieval filters only chunks belonging to selected `document_id` | Pass |
| **TC-05** | Normal | Per-user SHA-256 deduplication | Same user uploads identical PDF a second time | `201`/`200` with `"deduplicated": true`; no duplicate chunks created | Pass |
| **TC-06** | Normal | Delete document & cascade chunks | Owner sends `DELETE /api/documents/{id}` | `204 No Content`; document and its `document_chunks` deleted | Pass |
| **TC-07** | Boundary | Upload file **just over 10 MB** | Upload `10,485,761` bytes (`10 MB + 1 byte`) | `413 Payload Too Large` (`File exceeds maximum allowed size of 10 MB`) | Pass |
| **TC-08** | Boundary | Upload file **at exact 10 MB** | Upload `10,485,760` bytes (`10 MB`) | Passes upload byte-limit check (rejected only if extracted text > 500k chars) | Pass |
| **TC-09** | Boundary | Upload empty (`0 byte`) file | Upload `empty.txt` with `0` bytes | `400 Bad Request` (`Uploaded file is empty (0 bytes)`) | Pass |
| **TC-10** | Boundary | Question at exact `2000` chars | `POST /api/chat/ask` with 2000-character question | `200 OK` (accepted by Pydantic schema) | Pass |
| **TC-11** | Boundary | Question over `2000` chars (`2001`) | `POST /api/chat/ask` with 2001-character question | `422 Unprocessable Entity` (validation error) | Pass |
| **TC-12** | Boundary | Extracted text > `500,000` chars | Upload text file with `> 500,000` characters | `413 Payload Too Large` (`Extracted text exceeds limit`) | Pass |
| **TC-13** | Boundary | Workspace quota (`MAX_DOCUMENTS = 50`) | User with 50 docs attempts 51st upload | `409 Conflict` (`Document limit reached (50)`) | Pass |
| **TC-14** | Invalid | Renamed `.exe` / text as `.pdf` | Upload `MZ...` bytes named `renamed.pdf` | `415 Unsupported Media Type` (`Invalid PDF file: missing %PDF- header`) | Pass |
| **TC-15** | Invalid | Renamed binary (`.png`) as `.txt` | Upload PNG bytes containing `\x00` named `binary_renamed.txt` | `415 Unsupported Media Type` (`binary content detected`) | Pass |
| **TC-16** | Invalid | Unsupported extension (`.png`, `.exe`) | Upload `image.png` | `415 Unsupported Media Type` | Pass |
| **TC-17** | Invalid | Blank / whitespace-only question | `POST /api/chat/ask` with `{"question": "   "}` | `422 Unprocessable Entity` | Pass |
| **TC-18** | Security | Path traversal filename | Upload file named `../../etc/passwd.txt` | Filename sanitized to `passwd.txt`; no directory traversal | Pass |
| **TC-19** | Security | Unauthenticated API access | `GET /api/documents` without `Authorization: Bearer` header | `401 Unauthorized` | Pass |
| **TC-20** | Security | Cross-user document isolation | User B attempts `DELETE /api/documents/{userA_doc_id}` | `404 Not Found`; User B cannot view, search, or delete User A's docs | Pass |
