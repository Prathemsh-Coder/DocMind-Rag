import { memo } from "react";
import { ChevronDown, FileText } from "lucide-react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Citation } from "../api/client";

// Model output is untrusted: no raw HTML or remote image requests.
export default memo(function AssistantAnswer({ text, citations }: { text: string; citations?: Citation[] }) {
  // Some responses start a standalone bold title with only one asterisk.
  const markdown = text.replace(/^\*(?=[^\s*][^*\n]*\*\*[ \t]*(?:\r?\n|$))/, "**");
  return (
    <div className="answer-body">
      <Markdown
        remarkPlugins={[remarkGfm]}
        skipHtml
        components={{
          img: ({ alt }) => <>{alt}</>,
          a: ({ href, children }) => href && /^https?:\/\//i.test(href)
            ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
            : <>{children}</>,
        }}
      >
        {markdown}
      </Markdown>
      {!!citations?.length && <AnswerSources citations={citations} />}
    </div>
  );
});

function AnswerSources({ citations }: { citations: Citation[] }) {
  // Preserve the original context numbers so references like [16, p.4] remain traceable.
  const documents = new Map<string, { filename: string; pages: Map<number | null, number[]> }>();
  citations.forEach(({ document_id, filename, page_number }, index) => {
    if (!documents.has(document_id)) {
      documents.set(document_id, { filename, pages: new Map() });
    }
    const { pages } = documents.get(document_id)!;
    const page = page_number ?? null;
    if (!pages.has(page)) pages.set(page, []);
    pages.get(page)!.push(index);
  });

  return (
    <section className="answer-sources" aria-label="Sources">
      <strong>Sources ({documents.size})</strong>
      {Array.from(documents, ([id, { filename, pages }]) => {
        const sorted = [...pages].sort(([a], [b]) => (a ?? 0) - (b ?? 0));
        const numbers = sorted.map(([page]) => page).filter((page) => page !== null);
        return (
          <details key={id}>
            <summary>
              <FileText size={16} aria-hidden="true" />
              <span className="source-name" title={filename}>{filename}</span>
              <span className="print-only">
                {sorted.map(([page, indices]) => (
                  `${page === null ? "Excerpts" : `p. ${page}`} [${indices.map(i => i + 1).join(", ")}]`
                )).join(" · ")}
              </span>
              {numbers.length > 0 && (
                <span className="source-pages">
                  {numbers.length > 4 ? `${numbers.length} pages` : `${numbers.length === 1 ? "p." : "pp."} ${numbers.join(", ")}`}
                </span>
              )}
              <ChevronDown className="source-chevron" size={16} aria-hidden="true" />
            </summary>
            <div className="source-excerpts">
              {sorted.map(([page, indices]) => (
                <div key={page ?? "text"}>
                  <strong>{page === null ? "Excerpts" : `Page ${page}`}</strong>
                  {indices.map((index) => (
                    <p key={index}><b>[{index + 1}]</b> {citations[index].snippet}</p>
                  ))}
                </div>
              ))}
            </div>
          </details>
        );
      })}
    </section>
  );
}
