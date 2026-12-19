import * as React from "react";

/**
 * Markdown renderer for model-written prose (the advisor review).
 *
 * Hand-rolled on purpose: the app ships no markdown dependency, and the model
 * only emits the subset the advisor prompt asks for — `##` sections, bullets
 * with `**label:**` lead-ins, numbered questions, inline bold/italic/code and
 * links. The previous renderer dropped every inline marker (the review showed
 * literal `**Cash Position:**`), flattened indented sub-bullets into one level
 * and turned each wrapped line into its own paragraph, which read as a wall of
 * text.
 *
 * It never uses dangerouslySetInnerHTML: every node here is plain text from
 * the model, so there is no HTML injection surface.
 */

type ListItem = { text: string; sub?: MdList };
type MdList = { ordered: boolean; items: ListItem[] };

type Block =
  | { kind: "heading"; level: number; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "list"; list: MdList }
  | { kind: "rule" };

const HEADING = /^(#{1,6})\s+(.*\S)\s*$/;
const RULE = /^\s{0,3}([-*_])(?:\s*\1){2,}\s*$/;
const BULLET = /^([ \t]*)[-*+]\s+(.*\S)\s*$/;
const NUMBERED = /^([ \t]*)\d{1,3}[.)]\s+(.*\S)\s*$/;

function indentWidth(space: string): number {
  let width = 0;
  for (const ch of space) width += ch === "\t" ? 2 : 1;
  return width;
}

/** Group lines into blocks, keeping list nesting from leading indentation. */
function parseBlocks(text: string): Block[] {
  const blocks: Block[] = [];
  const lines = text.replace(/\r\n?/g, "\n").split("\n");
  const stack: { indent: number; list: MdList }[] = [];
  let paragraph: string[] = [];
  let blank = true;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    blocks.push({ kind: "paragraph", text: paragraph.join(" ") });
    paragraph = [];
  };
  const closeList = () => {
    stack.length = 0;
  };
  const flushList = () => {
    flushParagraph();
    closeList();
  };

  const addItem = (content: string, indent: number, ordered: boolean) => {
    while (stack.length && indent < stack[stack.length - 1].indent) stack.pop();
    const top = stack[stack.length - 1];
    if (!top) {
      const list: MdList = { ordered, items: [] };
      blocks.push({ kind: "list", list });
      stack.push({ indent, list });
      list.items.push({ text: content });
      return;
    }
    if (indent === top.indent) {
      top.list.items.push({ text: content });
      return;
    }
    // Deeper than the open item: nest under it.
    const parent = top.list.items[top.list.items.length - 1];
    const sub: MdList = parent.sub ?? (parent.sub = { ordered, items: [] });
    stack.push({ indent, list: sub });
    sub.items.push({ text: content });
  };

  for (const raw of lines) {
    const line = raw.trimEnd();
    if (!line.trim()) {
      flushParagraph();
      blank = true;
      continue;
    }

    const bullet = BULLET.exec(line);
    const numbered = bullet ? null : NUMBERED.exec(line);
    const heading = !bullet && !numbered ? HEADING.exec(line) : null;

    if (heading) {
      flushList();
      blocks.push({ kind: "heading", level: heading[1].length, text: heading[2] });
    } else if (!bullet && !numbered && RULE.test(line)) {
      flushList();
      blocks.push({ kind: "rule" });
    } else if (bullet || numbered) {
      flushParagraph();
      const match = (bullet ?? numbered)!;
      addItem(match[2], indentWidth(match[1]), Boolean(numbered));
      blank = false;
    } else if (!blank && stack.length) {
      // Lazy continuation of the item above (no blank line, no marker).
      const list = stack[stack.length - 1].list;
      const item = list.items[list.items.length - 1];
      item.text = `${item.text} ${line.trim()}`;
      blank = false;
      continue;
    } else {
      // A plain line ends any open list but keeps the paragraph accumulating,
      // so wrapped source lines join instead of becoming one <p> each.
      closeList();
      paragraph.push(line.trim());
    }
    blank = false;
  }
  flushParagraph();
  return blocks;
}

const INLINE = /(\*\*[^*\n]+\*\*|__[^_\n]+__|`[^`\n]+`|\*[^*\n]+\*|_[^_\n]+_|\[[^\]\n]+\]\([^)\s]+\))/g;

const LINK = /^\[([^\]\n]+)\]\(([^)\s]+)\)$/;

/** Split a line into bold / emphasis / code / link / text nodes. */
function renderInline(text: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const re = new RegExp(INLINE.source, "g");
  let last = 0;
  let match: RegExpExecArray | null;

  while ((match = re.exec(text))) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    const key = `t${nodes.length}`;
    if (token.startsWith("**") || token.startsWith("__")) {
      nodes.push(
        <strong key={key} className="font-semibold text-foreground">
          {renderInline(token.slice(2, -2))}
        </strong>,
      );
    } else if (token.startsWith("`")) {
      nodes.push(
        <code key={key} className="rounded bg-muted px-1 py-0.5 font-mono text-[0.85em] text-foreground">
          {token.slice(1, -1)}
        </code>,
      );
    } else if (token.startsWith("[")) {
      const link = LINK.exec(token);
      if (!link) {
        nodes.push(token);
      } else {
        nodes.push(
          <a
            key={key}
            href={link[2]}
            target="_blank"
            rel="noreferrer"
            className="underline decoration-1 underline-offset-2 hover:text-foreground"
          >
            {renderInline(link[1])}
          </a>,
        );
      }
    } else {
      nodes.push(
        <em key={key} className="italic">
          {renderInline(token.slice(1, -1))}
        </em>,
      );
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function renderList(list: MdList, depth: number): React.ReactNode {
  const items = list.items.map((item, i) => (
    <li key={i}>
      {renderInline(item.text)}
      {item.sub && renderList(item.sub, depth + 1)}
    </li>
  ));

  if (list.ordered) {
    return (
      <ol className="list-decimal space-y-1.5 pl-5 marker:font-medium marker:text-muted-foreground">
        {items}
      </ol>
    );
  }
  return (
    <ul
      className={
        depth === 0
          ? "list-disc space-y-1.5 pl-5 marker:text-muted-foreground/70"
          : "mt-1.5 list-[circle] space-y-1 pl-4 marker:text-muted-foreground/60"
      }
    >
      {items}
    </ul>
  );
}

/** Render the model's markdown with readable measure, spacing and hierarchy. */
export function Markdown({ text, className }: { text: string; className?: string }) {
  const blocks = React.useMemo(() => parseBlocks(text), [text]);

  return (
    <div
      className={["max-w-[76ch] space-y-3 text-sm leading-relaxed text-foreground/90", className ?? ""]
        .join(" ")
        .trim()}
    >
      {blocks.map((block, i) => {
        switch (block.kind) {
          case "heading":
            return block.level <= 2 ? (
              <h3
                key={i}
                className="mt-6 border-t pt-4 text-[0.95rem] font-semibold tracking-tight text-foreground first:mt-0 first:border-t-0 first:pt-0"
              >
                {renderInline(block.text)}
              </h3>
            ) : (
              <h4
                key={i}
                className="mt-4 text-2xs font-semibold uppercase tracking-wide text-muted-foreground"
              >
                {renderInline(block.text)}
              </h4>
            );
          case "paragraph":
            return <p key={i}>{renderInline(block.text)}</p>;
          case "list":
            return <React.Fragment key={i}>{renderList(block.list, 0)}</React.Fragment>;
          case "rule":
            return <hr key={i} className="border-border" />;
        }
      })}
    </div>
  );
}
