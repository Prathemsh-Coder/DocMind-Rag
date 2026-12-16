import { useId, useRef, useState } from "react";
import { FileText, LogOut, PanelLeftClose, Sparkles, SquarePen, Trash2, Upload, X } from "lucide-react";
import { DocumentItem } from "../api/client";
import { QuotaPanel } from "./QuotaPanel";

const MAX_MB = 10;
const ALLOWED_EXTS = [".pdf", ".txt", ".md", ".csv", ".docx"];

interface Props {
  compact: boolean;
  quotaVersion: number;
  documents: DocumentItem[];
  maxDocuments: number;
  selectedIds: string[];
  uploading: boolean;
  banner: { kind: "error" | "success"; text: string } | null;
  userEmail: string | null;
  onToggleSelect: (id: string) => void;
  onUpload: (file: File) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  onNewChat: () => void;
  onCollapse: () => void;
  onSignOut: () => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function DocumentSidebar({
  compact,
  quotaVersion,
  documents,
  maxDocuments,
  selectedIds,
  uploading,
  banner,
  userEmail,
  onToggleSelect,
  onUpload,
  onDelete,
  onNewChat,
  onCollapse,
  onSignOut,
}: Props) {
  const fileInputId = useId();
  const dialogTitleId = useId();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);

  const [dragging, setDragging] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<DocumentItem | null>(null);

  async function handleFile(file: File) {
    await onUpload(file);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  function openDeleteModal(doc: DocumentItem) {
    setPendingDelete(doc);
    dialogRef.current?.showModal();
  }

  async function handleDialogClose() {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const action = dialog.returnValue;
    dialog.returnValue = "";
    if (action === "delete" && pendingDelete) {
      await onDelete(pendingDelete.id);
    }
    setPendingDelete(null);
  }

  return (
    <aside className="sidebar" aria-label="Workspace navigation and documents">
      <div className="sidebar-top">
        <div className="brand-lockup">
          <span className="brand-badge" aria-hidden="true">
            <Sparkles size={16} />
          </span>
          <h1 className="brand-title">DocMind</h1>
        </div>
        <button
          type="button"
          className="icon-btn"
          aria-label={compact ? "Close sidebar" : "Collapse sidebar"}
          onClick={onCollapse}
        >
          {compact ? <X size={21} aria-hidden="true" /> : <PanelLeftClose size={18} aria-hidden="true" />}
        </button>
      </div>

      <button type="button" className="new-chat-btn" onClick={onNewChat}>
        <SquarePen size={16} aria-hidden="true" />
        <span>New chat</span>
      </button>

      <div className="section-header">
        <span>Documents</span>
        <span className="quota-pill">
          {documents.length} / {maxDocuments}
        </span>
      </div>

      <div
        className={`upload-zone ${dragging ? "dragging" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          const file = e.dataTransfer.files?.[0];
          if (file) void handleFile(file);
        }}
      >
        <label htmlFor={fileInputId} className="visually-hidden">
          Upload document (PDF, DOCX, TXT, MD, CSV, max {MAX_MB} MB)
        </label>
        <input
          ref={fileInputRef}
          id={fileInputId}
          type="file"
          accept={ALLOWED_EXTS.join(",")}
          className="visually-hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void handleFile(file);
          }}
        />
        <button
          type="button"
          className="upload-zone-btn"
          disabled={uploading}
          onClick={() => fileInputRef.current?.click()}
        >
          <Upload size={15} aria-hidden="true" />
          <span>{uploading ? "Indexing..." : "Upload or drop file"}</span>
        </button>
      </div>

      {banner && (
        <div role="status" aria-live="polite" className={`status-banner ${banner.kind}`}>
          {banner.text}
        </div>
      )}

      <ul className="doc-list">
        {documents.map((doc) => {
          const selected = selectedIds.includes(doc.id);
          const checkboxId = `doc-select-${doc.id}`;
          return (
            <li key={doc.id} className={`doc-item ${selected ? "selected" : ""}`}>
              <input
                id={checkboxId}
                type="checkbox"
                className="doc-checkbox"
                checked={selected}
                disabled={doc.status !== "ready"}
                onChange={() => onToggleSelect(doc.id)}
                aria-label={`Scope search to ${doc.filename}`}
              />
              <FileText size={15} aria-hidden="true" color="#9ca3af" style={{ flexShrink: 0 }} />
              <label htmlFor={checkboxId} className="doc-meta" style={{ cursor: "pointer" }}>
                <span className="doc-name" title={doc.filename}>
                  {doc.filename}
                </span>
                <span className="doc-sub">
                  {formatBytes(doc.file_size_bytes)} · {doc.status === "processing" ? "Indexing..." : doc.status === "failed" ? "Failed" : `${doc.chunk_count} chunks`}
                  {doc.page_count ? ` · ${doc.page_count}p` : ""}
                </span>
              </label>
              <button
                type="button"
                className="icon-btn danger"
                aria-label={`Delete ${doc.filename}`}
                onClick={() => openDeleteModal(doc)}
              >
                <Trash2 size={15} aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ul>

      <QuotaPanel version={quotaVersion} />
      <div className="sidebar-footer">
        <span className="user-email" title={userEmail ?? ""}>
          {userEmail ?? "Signed in"}
        </span>
        <button
          type="button"
          className="icon-btn"
          aria-label="Sign out"
          title="Sign out"
          onClick={onSignOut}
        >
          <LogOut size={16} aria-hidden="true" />
        </button>
      </div>

      <dialog
        ref={dialogRef}
        aria-labelledby={dialogTitleId}
        onClose={() => void handleDialogClose()}
      >
        <h1 id={dialogTitleId} style={{ fontSize: "1.05rem", margin: "0 0 0.5rem" }}>
          Delete document?
        </h1>
        <p style={{ margin: 0, color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Remove <strong>{pendingDelete?.filename}</strong> and all of its indexed chunks? This
          cannot be undone.
        </p>
        <form method="dialog" className="dialog-actions">
          <button type="submit" value="cancel" className="btn-secondary" autoFocus>
            Cancel
          </button>
          <button type="submit" value="delete" className="btn-danger">
            Delete
          </button>
        </form>
      </dialog>
    </aside>
  );
}
