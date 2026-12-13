import { useCallback, useEffect, useState } from "react";
import {
  deleteDocument,
  DocumentItem,
  fetchDocuments,
  uploadDocument,
} from "./api/client";
import { ChatArea } from "./components/ChatArea";
import { DocumentSidebar } from "./components/DocumentSidebar";

const MAX_MB = 10;
const ALLOWED_EXTS = [".pdf", ".txt", ".md", ".csv", ".docx"];

export function App() {
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [maxDocuments, setMaxDocuments] = useState(50);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const [banner, setBanner] = useState<{ kind: "error" | "success"; text: string } | null>(null);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [resetSignal, setResetSignal] = useState(0);
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = localStorage.getItem("docmind-theme");
    return saved === "dark" ? "dark" : "light";
  });

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("docmind-theme", theme);
  }, [theme]);

  const loadDocuments = useCallback(async () => {
    try {
      const data = await fetchDocuments();
      setDocuments(data.documents);
      setMaxDocuments(data.max_documents);
    } catch {
      // Backend may still be starting up
    }
  }, []);

  useEffect(() => {
    void loadDocuments();
  }, [loadDocuments]);

  async function handleUpload(file: File) {
    setBanner(null);
    const lower = file.name.toLowerCase();
    if (!ALLOWED_EXTS.some((ext) => lower.endsWith(ext))) {
      setBanner({
        kind: "error",
        text: `Unsupported type. Allowed: ${ALLOWED_EXTS.join(", ")}`,
      });
      return;
    }
    if (file.size === 0) {
      setBanner({ kind: "error", text: "Cannot upload an empty (0 byte) file." });
      return;
    }
    if (file.size > MAX_MB * 1024 * 1024) {
      setBanner({ kind: "error", text: `File exceeds ${MAX_MB} MB limit.` });
      return;
    }

    setUploading(true);
    try {
      const doc = await uploadDocument(file);
      await loadDocuments();
      setBanner({
        kind: "success",
        text: doc.deduplicated
          ? `"${file.name}" already indexed.`
          : `Indexed "${file.name}".`,
      });
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Upload failed.",
      });
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(id: string) {
    setBanner(null);
    try {
      await deleteDocument(id);
      setSelectedIds((prev) => prev.filter((item) => item !== id));
      await loadDocuments();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof Error ? err.message : "Delete failed.",
      });
    }
  }

  function handleToggleSelect(id: string) {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  }

  return (
    <div className={`app-shell ${sidebarCollapsed ? "sidebar-collapsed" : ""}`}>
      <DocumentSidebar
        documents={documents}
        maxDocuments={maxDocuments}
        selectedIds={selectedIds}
        uploading={uploading}
        banner={banner}
        onToggleSelect={handleToggleSelect}
        onUpload={handleUpload}
        onDelete={handleDelete}
        onNewChat={() => setResetSignal((n) => n + 1)}
        onCollapse={() => setSidebarCollapsed(true)}
      />
      <ChatArea
        hasDocuments={documents.length > 0}
        selectedDocIds={selectedIds}
        uploading={uploading}
        sidebarCollapsed={sidebarCollapsed}
        resetSignal={resetSignal}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
        onExpandSidebar={() => setSidebarCollapsed(false)}
        onUpload={handleUpload}
      />
    </div>
  );
}
