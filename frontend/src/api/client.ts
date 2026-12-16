import { supabase } from "../lib/supabase";

export interface DocumentItem {
  id: string;
  filename: string;
  content_type: string;
  file_size_bytes: number;
  sha256_hash: string;
  status: "processing" | "ready" | "failed";
  error_message?: string | null;
  page_count?: number | null;
  chunk_count: number;
  created_at: string;
  deduplicated?: boolean;
}

export interface DocumentListResponse {
  documents: DocumentItem[];
  total: number;
  max_documents: number;
}

export interface Citation {
  document_id: string;
  filename: string;
  page_number?: number | null;
  chunk_index: number;
  score: number;
  snippet: string;
  adjacent?: boolean;
}

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  grounded?: boolean;
}

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");

async function getAuthHeaders(): Promise<Record<string, string>> {
  if (!supabase) return {};
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function parseError(res: Response): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body?.detail === "string") return body.detail;
  } catch {
    // ignore JSON parse failure
  }
  return `Request failed (${res.status})`;
}

export interface DailyQuota {
  chats: { used: number; limit: number };
  chunks: { used: number; limit: number };
  resets_at: string;
}

export async function fetchQuota(signal: AbortSignal): Promise<DailyQuota> {
  const headers = await getAuthHeaders();
  const res = await fetch(`${API_BASE}/api/quota`, { headers, signal, cache: "no-store" });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function fetchDocuments(): Promise<DocumentListResponse> {
  const headers = await getAuthHeaders();
  const res = await fetch(`${API_BASE}/api/documents`, { headers });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function uploadDocument(file: File): Promise<DocumentItem> {
  const form = new FormData();
  form.append("file", file);
  const headers = await getAuthHeaders();
  const res = await fetch(`${API_BASE}/api/documents/upload`, {
    method: "POST",
    headers,
    body: form,
  });
  if (!res.ok) throw new Error(await parseError(res));
  return res.json();
}

export async function deleteDocument(id: string): Promise<void> {
  const headers = await getAuthHeaders();
  const res = await fetch(`${API_BASE}/api/documents/${encodeURIComponent(id)}`, {
    method: "DELETE",
    headers,
  });
  if (!res.ok) throw new Error(await parseError(res));
}

export async function streamChat(
  params: {
    question: string;
    document_ids: string[] | null;
    history: Array<{ role: "user" | "assistant"; content: string }>;
  },
  handlers: {
    onCitations: (citations: Citation[]) => void;
    onToken: (token: string) => void;
    onDone: (grounded: boolean) => void;
    onError: (message: string) => void;
  },
  signal?: AbortSignal
): Promise<void> {
  const authHeaders = await getAuthHeaders();
  const res = await fetch(`${API_BASE}/api/chat/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders },
    body: JSON.stringify(params),
    signal,
  });

  if (!res.ok) {
    throw new Error(await parseError(res));
  }
  if (!res.body) {
    throw new Error("Streaming response body is empty.");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split("\n\n");
    buffer = frames.pop() ?? "";

    for (const frame of frames) {
      let eventType = "message";
      let dataLine = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) eventType = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
      }
      if (!dataLine) continue;

      const payload = JSON.parse(dataLine);
      if (eventType === "citations") handlers.onCitations(payload.citations ?? []);
      else if (eventType === "token") handlers.onToken(payload.token ?? "");
      else if (eventType === "done") handlers.onDone(Boolean(payload.grounded));
      else if (eventType === "error") handlers.onError(payload.detail ?? "Stream error");
    }
  }
}
