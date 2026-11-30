"use client";

import { Fragment, type ReactNode } from "react";

function inline(text: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern = /(\*\*[^*]+\*\*|`[^`]+`|\[\d+\])/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let key = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith("**")) {
      nodes.push(<strong key={key++}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("`")) {
      nodes.push(<code key={key++}>{token.slice(1, -1)}</code>);
    } else {
      nodes.push(
        <span
          key={key++}
          className="mx-0.5 inline-flex h-[17px] min-w-[17px] items-center justify-center rounded bg-signal/15 px-1 align-[2px] text-[10px] font-semibold text-signal"
        >
          {token.slice(1, -1)}
        </span>,
      );
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

export function Markdown({ content }: { content: string }) {
  const lines = content.split("\n");
  const blocks: ReactNode[] = [];
  let paragraph: string[] = [];
  let list: string[] = [];
  let quote: string[] = [];

  function flushParagraph() {
    if (paragraph.length) {
      blocks.push(<p key={`p${blocks.length}`}>{inline(paragraph.join(" "))}</p>);
      paragraph = [];
    }
  }
  function flushList() {
    if (list.length) {
      blocks.push(
        <ul key={`u${blocks.length}`} className="mb-3 ml-5 list-disc space-y-1 text-muted">
          {list.map((item, i) => (
            <li key={i}>{inline(item)}</li>
          ))}
        </ul>,
      );
      list = [];
    }
  }
  function flushQuote() {
    if (quote.length) {
      blocks.push(<blockquote key={`q${blocks.length}`}>{inline(quote.join(" "))}</blockquote>);
      quote = [];
    }
  }

  for (const raw of lines) {
    const line = raw.trimEnd();
    if (!line.trim()) {
      flushParagraph();
      flushList();
      flushQuote();
      continue;
    }
    if (line.startsWith("> ")) {
      flushParagraph();
      flushList();
      quote.push(line.slice(2));
      continue;
    }
    if (/^[-*]\s+/.test(line)) {
      flushParagraph();
      flushQuote();
      list.push(line.replace(/^[-*]\s+/, ""));
      continue;
    }
    if (/^#{1,6}\s+/.test(line)) {
      flushParagraph();
      flushList();
      flushQuote();
      blocks.push(
        <p key={`h${blocks.length}`} className="mb-1 mt-3 text-sm font-semibold text-ink">
          {inline(line.replace(/^#{1,6}\s+/, ""))}
        </p>,
      );
      continue;
    }
    flushList();
    flushQuote();
    paragraph.push(line);
  }
  flushParagraph();
  flushList();
  flushQuote();

  return <div className="answer-body text-sm leading-relaxed text-[#cfd5dc]">{blocks.map((b, i) => <Fragment key={i}>{b}</Fragment>)}</div>;
}
