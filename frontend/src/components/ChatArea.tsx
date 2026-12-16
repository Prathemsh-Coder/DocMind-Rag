import { FormEvent, lazy, Suspense, useEffect, useId, useRef, useState } from "react";
import { ArrowUp, Compass, FileSearch, Menu, Moon, PanelLeftOpen, Plus, Printer, Sparkles, Sun, X } from "lucide-react";
import { ChatTurn, streamChat } from "../api/client";

const AssistantAnswer = lazy(() => import("./AssistantAnswer"));

const ALLOWED_EXTS = ".pdf,.txt,.md,.csv,.docx";

interface Props {
  compact: boolean;
  uploadBanner: { kind: "error" | "success"; text: string } | null;
  onDismissBanner: () => void;
  hasDocuments: boolean;
  selectedDocIds: string[];
  uploading: boolean;
  sidebarCollapsed: boolean;
  resetSignal: number;
  theme: "light" | "dark";
  onToggleTheme: () => void;
  onExpandSidebar: () => void;
  onUpload: (file: File) => Promise<void>;
  onChatFinished: () => void;
}

const STARTER_PROMPTS = [
  { icon: Compass, text: "Summarize the key points from my uploaded documents" },
  { icon: FileSearch, text: "What action items, deadlines, or requirements are mentioned?" },
];

export function ChatArea({
  compact,
  uploadBanner,
  onDismissBanner,
  hasDocuments,
  selectedDocIds,
  uploading,
  sidebarCollapsed,
  resetSignal,
  theme,
  onToggleTheme,
  onExpandSidebar,
  onUpload,
  onChatFinished,
}: Props) {
  const inputId = useId();
  const attachInputId = useId();
  const attachRef = useRef<HTMLInputElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [question, setQuestion] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    abortRef.current?.abort();
    setTurns([]);
    setError(null);
    setQuestion("");
  }, [resetSignal]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns, streaming]);

  async function submitQuestion(overrideText?: string) {
    const trimmed = (overrideText ?? question).trim();
    if (!trimmed || streaming) return;

    setError(null);
    if (!overrideText) setQuestion("");

    const history = turns.slice(-6).map((t) => ({ role: t.role, content: t.content }));
    setTurns((prev) => [
      ...prev,
      { role: "user", content: trimmed },
      { role: "assistant", content: "", citations: [] },
    ]);

    setStreaming(true);
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChat(
        {
          question: trimmed,
          document_ids: selectedDocIds.length > 0 ? selectedDocIds : null,
          history,
        },
        {
          onCitations: (citations) => {
            setTurns((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              if (last?.role === "assistant") next[next.length - 1] = { ...last, citations };
              return next;
            });
          },
          onToken: (token) => {
            setTurns((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              if (last?.role === "assistant") {
                next[next.length - 1] = { ...last, content: last.content + token };
              }
              return next;
            });
          },
          onDone: (grounded) => {
            setTurns((prev) => {
              const next = [...prev];
              const last = next[next.length - 1];
              if (last?.role === "assistant") next[next.length - 1] = { ...last, grounded };
              return next;
            });
          },
          onError: (msg) => setError(msg),
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setError(err instanceof Error ? err.message : "Failed to get answer.");
      }
    } finally {
      onChatFinished();
      setStreaming(false);
      abortRef.current = null;
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    void submitQuestion();
  }

  const composer = (
    <form className="composer-pill" onSubmit={handleSubmit}>
      <label htmlFor={inputId} className="visually-hidden">
        Ask a question about your documents
      </label>
      <textarea
        id={inputId}
        name="question"
        className="composer-input"
        rows={2}
        maxLength={2000}
        placeholder={
          hasDocuments
            ? "How can I help you today?"
            : "How can I help you today? (Upload a doc with +)"
        }
        value={question}
        onChange={(e) => setQuestion(e.target.value)}
        onKeyDown={(e) => {
          if (!compact && e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            void submitQuestion();
          }
        }}
      />

      <div className="composer-toolbar">
        <div>
          <label htmlFor={attachInputId} className="visually-hidden">
            Attach a document to upload
          </label>
          <input
            ref={attachRef}
            id={attachInputId}
            type="file"
            accept={ALLOWED_EXTS}
            className="visually-hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) {
                void onUpload(file);
                e.target.value = "";
              }
            }}
          />
          <button
            type="button"
            className="composer-attach"
            aria-label="Upload document"
            title="Upload document (PDF, DOCX, TXT, MD, CSV)"
            disabled={uploading}
            onClick={() => attachRef.current?.click()}
          >
            <Plus size={19} aria-hidden="true" />
          </button>
        </div>

        <button
          type="submit"
          className="composer-send"
          aria-label="Send question"
          disabled={streaming || !question.trim()}
        >
          <ArrowUp size={18} aria-hidden="true" />
        </button>
      </div>
    </form>
  );

  return (
    <main className="chat-main">
      <header className="chat-topbar">
        <div className="topbar-left">
          {sidebarCollapsed && (
            <button
              type="button"
              className="icon-btn"
              aria-label="Open sidebar"
              onClick={onExpandSidebar}
            >
              {compact ? <Menu size={22} aria-hidden="true" /> : <PanelLeftOpen size={18} aria-hidden="true" />}
            </button>
          )}
        </div>

        <div className="scope-pill">
          <Sparkles size={13} aria-hidden="true" color="var(--accent)" />
          <span>
            {selectedDocIds.length > 0
              ? `${selectedDocIds.length} document${selectedDocIds.length === 1 ? "" : "s"} selected`
              : "All documents"}
          </span>
        </div>

        <button
          type="button"
          className="icon-btn"
          aria-label={theme === "light" ? "Switch to dark mode" : "Switch to light mode"}
          title={theme === "light" ? "Switch to dark mode" : "Switch to light mode"}
          onClick={onToggleTheme}
        >
          {theme === "light" ? (
            <Moon size={18} aria-hidden="true" />
          ) : (
            <Sun size={18} aria-hidden="true" />
          )}
        </button>
      </header>

      {compact && (uploading || uploadBanner) && (
        <div className={`mobile-notice status-banner ${uploading ? "" : uploadBanner?.kind}`} role="status">
          <span>{uploading ? "Indexing document…" : uploadBanner?.text}</span>
          {!uploading && (
            <button type="button" className="icon-btn" aria-label="Dismiss notification" onClick={onDismissBanner}>
              <X size={16} aria-hidden="true" />
            </button>
          )}
        </div>
      )}

      {turns.length === 0 ? (
        <section className="chat-scroll" aria-label="Welcome">
          <div className="hero-center">
            <div className="hero-title-row">
              <Sparkles size={28} aria-hidden="true" color="var(--accent)" />
              <h2 className="hero-title">Let&apos;s explore your docs</h2>
            </div>
            <div style={{ width: "100%" }}>{composer}</div>
            <div className="suggestions-list">
              {STARTER_PROMPTS.map((item, idx) => {
                const Icon = item.icon;
                return (
                  <button
                    key={idx}
                    type="button"
                    className="suggestion-btn"
                    onClick={() => void submitQuestion(item.text)}
                  >
                    <Icon size={16} aria-hidden="true" />
                    <span>{item.text}</span>
                  </button>
                );
              })}
            </div>
            {error && (
              <div role="alert" className="status-banner error" style={{ width: "100%" }}>
                {error}
              </div>
            )}
          </div>
        </section>
      ) : (
        <>
          <section className="chat-scroll" aria-label="Conversation">
            <div className="chat-column">
              <h1 className="print-only">DocMind · Conversation</h1>
              {turns.map((turn, idx) => (
                <article
                  key={idx}
                  className={turn.role === "user" ? "msg-user" : "msg-assistant"}
                >
                  <strong className="print-only">{turn.role === "user" ? "You" : "DocMind"}</strong>
                  {turn.role === "user" ? turn.content : (
                    <Suspense fallback="Thinking...">
                      <AssistantAnswer
                        text={turn.content || (streaming ? "Thinking..." : "")}
                        citations={streaming && idx === turns.length - 1 ? undefined : turn.citations}
                      />
                    </Suspense>
                  )}
                </article>
              ))}

              {error && (
                <div role="alert" className="status-banner error">
                  {error}
                </div>
              )}
              {!streaming && turns.some((turn) => turn.role === "assistant" && turn.content) && (
                <button
                  type="button"
                  className="print-chat"
                  title="Print the entire conversation or choose Save as PDF in the print dialog"
                  onClick={() => window.print()}
                >
                  <Printer size={16} aria-hidden="true" />
                  Print / Save PDF
                </button>
              )}
              <div ref={bottomRef} />
            </div>
          </section>

          <div className="composer-dock">
            {composer}
            <p className="composer-footnote">
              Answers are grounded strictly in your uploaded documents. Max 10 MB per file.
            </p>
          </div>
        </>
      )}
    </main>
  );
}
