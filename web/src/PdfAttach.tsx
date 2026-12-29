import { useRef, useState } from "react";
import { api, type ExtractedDocument } from "./api";

const MAX_FILE_BYTES = 15 * 1024 * 1024;
const ALLOWED_EXTS = [".pdf", ".md", ".txt"];

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  let binary = "";
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

function formatChars(count: number): string {
  return count >= 1000 ? `${(count / 1000).toFixed(1)}k chars` : `${count} chars`;
}

export function PdfAttach({
  onExtract,
  label = "Add PDF",
}: {
  onExtract: (doc: ExtractedDocument) => void;
  label?: string;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [lastDoc, setLastDoc] = useState<ExtractedDocument | null>(null);
  const [error, setError] = useState("");

  async function handleFile(file: File | undefined) {
    if (!file) return;
    setError("");
    const lower = file.name.toLowerCase();
    if (!ALLOWED_EXTS.some((ext) => lower.endsWith(ext))) {
      setError("Choose a .pdf, .md, or .txt file.");
      return;
    }
    if (file.size === 0) {
      setError("File is empty.");
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      setError("File exceeds 15 MB limit.");
      return;
    }
    setBusy(true);
    try {
      const base64 = arrayBufferToBase64(await file.arrayBuffer());
      const doc = await api.extractDocument(file.name, base64);
      setLastDoc(doc);
      onExtract(doc);
    } catch (e) {
      setError((e as Error).message || "Could not read file.");
    } finally {
      setBusy(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  }

  return (
    <span className="pdf-attach">
      <input
        ref={inputRef}
        type="file"
        accept=".pdf,.md,.txt,application/pdf,text/plain,text/markdown"
        className="pdf-attach-input"
        onChange={(e) => handleFile(e.target.files?.[0])}
      />
      <button
        type="button"
        className="pdf-attach-btn"
        disabled={busy}
        onClick={() => inputRef.current?.click()}
      >
        <svg
          width="13"
          height="13"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.85}
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M21.44 11.05 12.25 20.24a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
        </svg>
        <span>{busy ? "Reading…" : label}</span>
      </button>
      {lastDoc && !error && (
        <span className="pdf-attach-meta">
          {lastDoc.filename} · {lastDoc.pages > 1 ? `${lastDoc.pages} pages · ` : ""}
          {formatChars(lastDoc.chars)}
        </span>
      )}
      {error && <span className="pdf-attach-err">{error}</span>}
    </span>
  );
}
