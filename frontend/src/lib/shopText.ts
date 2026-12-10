/** Turns the admin's plain-text description into blocks: paragraphs and bullet lists. A blank line starts a new paragraph; lines starting "- " or "• " are bullets. */
export type TextBlock = { type: "p"; text: string } | { type: "ul"; items: string[] };

export function parseDescription(text: string): TextBlock[] {
  const blocks: TextBlock[] = [];
  let para: string[] = [];
  let list: string[] = [];
  const flushPara = () => {
    if (para.length) blocks.push({ type: "p", text: para.join(" ") });
    para = [];
  };
  const flushList = () => {
    if (list.length) blocks.push({ type: "ul", items: list });
    list = [];
  };
  for (const raw of text.replace(/\r/g, "").split("\n")) {
    const line = raw.trim();
    const bullet = /^[-•*]\s+(.+)$/.exec(line);
    if (!line) {
      flushPara();
      flushList();
    } else if (bullet) {
      flushPara();
      list.push(bullet[1]);
    } else {
      flushList();
      para.push(line);
    }
  }
  flushPara();
  flushList();
  return blocks;
}

/** "How to use": one step per line (a leading "1." or "-" is ignored). */
export function parseSteps(text: string): string[] {
  return text
    .replace(/\r/g, "")
    .split("\n")
    .map((l) => l.trim().replace(/^(\d+[.)]|[-•*])\s*/, ""))
    .filter(Boolean);
}
