import { useCallback, useEffect, useRef, useState } from "react";
import type { Session } from "@supabase/supabase-js";
import {
  deleteDocument,
  DocumentItem,
  fetchDocuments,
  uploadDocument,
} from "./api/client";
import { AuthScreen } from "./components/AuthScreen";
import { ChatArea } from "./components/ChatArea";
import { DocumentSidebar } from "./components/DocumentSidebar";
import { supabase } from "./lib/supabase";

const MAX_MB = 10;
const compactLayout = window.matchMedia("(max-width: 960px)");
const ALLOWED_EXTS = [".pdf", ".txt", ".md", ".csv", ".docx"];

export function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [authReady, setAuthReady] = useState(!supabase);

  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = localStorage.getItem("docmind-theme");
    return saved === "dark" ? "dark" : "light";
  });

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("docmind-theme", theme);
  }, [theme]);

  useEffect(() => {
    if (!supabase) return;
    supabase.auth.getSession().then(({ data }) => {
      setSession(data.session);
      setAuthReady(true);
    });
    const { data: listener } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      setSession(nextSession);
    });
    return () => listener.subscription.unsubscribe();
  }, []);

  if (!authReady) {
    return (
      <div className="auth-shell">
        <p style={{ color: "var(--text-muted)" }}>Loading...</p>
      </div>
    );
  }

  if (!session) {
    return (
      <AuthScreen
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
      />
    );
  }

  return (
    <Workspace
      key={session.user.id}
      session={session}
      theme={theme}
      onToggleTheme={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
    />
  );
}

// Remount on account changes so chat history and in-flight requests stay user-scoped.
function Workspace({ session, theme, onToggleTheme }: {
  session: Session;
  theme: "light" | "dark";
  onToggleTheme: () => void;
}) {
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [maxDocuments, setMaxDocuments] = useState(50);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const [banner, setBanner] = useState<{ kind: "error" | "success"; text: string } | null>(null);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [compact, setCompact] = useState(compactLayout.matches);
  const drawer = useRef<HTMLDialogElement>(null);
  const shell = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const update = () => setCompact(compactLayout.matches);
    update();
    compactLayout.addEventListener("change", update);
    return () => compactLayout.removeEventListener("change", update);
  }, []);

  // Some mobile keyboards resize only the visual viewport, not CSS viewport units.
  useEffect(() => {
    const viewport = window.visualViewport;
    const element = shell.current;
    if (!compact || !viewport || !element) return;
    const resize = () => {
      if (viewport.scale === 1) {
        element.style.setProperty("--visible-height", `${viewport.height}px`);
      }
    };
    resize();
    viewport.addEventListener("resize", resize);
    return () => {
      viewport.removeEventListener("resize", resize);
      element.style.removeProperty("--visible-height");
    };
  }, [compact]);
  const [resetSignal, setResetSignal] = useState(0);
  const [quotaVersion, setQuotaVersion] = useState(0);
  const refreshQuota = () => setQuotaVersion((value) => value + 1);

  const loadDocuments = useCallback(async () => {
    try {
      const data = await fetchDocuments();
      setDocuments(data.documents);
      setMaxDocuments(data.max_documents);
    } catch {
      // Backend may still be waking up
    }
  }, []);

  useEffect(() => {
    void loadDocuments();
  }, [loadDocuments]);

  useEffect(() => {
    if (!documents.some((doc) => doc.status === "processing")) return;
    const timer = setInterval(() => void loadDocuments(), 5000);
    return () => clearInterval(timer);
  }, [documents, loadDocuments]);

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
      refreshQuota();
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

  async function handleSignOut() {
    if (supabase) await supabase.auth.signOut();
  }

  const sidebar = (
    <DocumentSidebar
      compact={compact}
      quotaVersion={quotaVersion}
      documents={documents}
      maxDocuments={maxDocuments}
      selectedIds={selectedIds}
      uploading={uploading}
      banner={banner}
      userEmail={session.user.email ?? null}
      onToggleSelect={handleToggleSelect}
      onUpload={handleUpload}
      onDelete={handleDelete}
      onNewChat={() => {
        setResetSignal((n) => n + 1);
        drawer.current?.close();
      }}
      onCollapse={() => compact ? drawer.current?.close() : setSidebarCollapsed(true)}
      onSignOut={() => void handleSignOut()}
    />
  );

  return (
    <div ref={shell} className={`app-shell ${!compact && sidebarCollapsed ? "sidebar-collapsed" : ""}`}>
      {compact ? (
        <dialog
          ref={drawer}
          className="mobile-drawer"
          aria-label="Documents and account"
          onClick={(event) => {
            if (event.target === event.currentTarget) drawer.current?.close();
          }}
        >
          {sidebar}
        </dialog>
      ) : sidebar}
      <ChatArea
        compact={compact}
        uploadBanner={compact ? banner : null}
        onDismissBanner={() => setBanner(null)}
        onChatFinished={refreshQuota}
        hasDocuments={documents.some((doc) => doc.status === "ready")}
        selectedDocIds={selectedIds}
        uploading={uploading}
        sidebarCollapsed={compact || sidebarCollapsed}
        resetSignal={resetSignal}
        theme={theme}
        onToggleTheme={onToggleTheme}
        onExpandSidebar={() => compact ? drawer.current?.showModal() : setSidebarCollapsed(false)}
        onUpload={handleUpload}
      />
    </div>
  );
}
