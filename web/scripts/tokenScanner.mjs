import fs from 'node:fs';
import path from 'node:path';

const HEX_RE = /#[0-9a-fA-F]{3,8}\b/g;
const COLOR_FN_RE = /\b(?:rgba?|hsl)\(/g;
const ARBITRARY_PX_RE = /\[\d+(?:\.\d+)?px\]/g;

function stripCommentsPreservingLines(source) {
  let out = '';
  let i = 0;
  let quote = null; // "'", '"', '`'
  let inLineComment = false;
  let inBlockComment = false;

  while (i < source.length) {
    const ch = source[i];
    const next = source[i + 1];

    if (inLineComment) {
      if (ch === '\n') {
        inLineComment = false;
        out += '\n';
      }
      i += 1;
      continue;
    }

    if (inBlockComment) {
      if (ch === '*' && next === '/') {
        inBlockComment = false;
        i += 2;
        continue;
      }
      if (ch === '\n') {
        out += '\n';
      }
      i += 1;
      continue;
    }

    if (quote) {
      out += ch;
      if (ch === '\\' && i + 1 < source.length) {
        out += source[i + 1];
        i += 2;
        continue;
      }
      if (ch === quote) {
        quote = null;
      }
      i += 1;
      continue;
    }

    if (ch === '/' && next === '/') {
      inLineComment = true;
      i += 2;
      continue;
    }

    if (ch === '/' && next === '*') {
      inBlockComment = true;
      i += 2;
      continue;
    }

    if (ch === "'" || ch === '"' || ch === '`') {
      quote = ch;
    }

    out += ch;
    i += 1;
  }

  return out;
}

function collectStringRanges(line, startInTemplate) {
  const ranges = [];
  let quote = startInTemplate ? '`' : null;
  let start = startInTemplate ? 0 : -1;

  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (quote) {
      if (ch === '\\') {
        i += 1;
        continue;
      }
      if (ch === quote) {
        ranges.push([start, i]);
        quote = null;
        start = -1;
      }
    } else if (ch === "'" || ch === '"' || ch === '`') {
      quote = ch;
      start = i;
    }
  }

  if (quote === '`') {
    ranges.push([start, line.length - 1]);
  }

  return { ranges, endInTemplate: quote === '`' };
}

function isInsideRanges(index, ranges) {
  return ranges.some(([start, end]) => index >= start && index <= end);
}

/**
 * Scan source text for hardcoded design-token violations.
 * @param {string} content
 * @param {string} filePath
 * @returns {Array<{file: string, line: number, match: string, rule: string}>}
 */
export function scanContent(content, filePath) {
  const rawLines = content.split(/\r?\n/);
  const cleanLines = stripCommentsPreservingLines(content).split(/\r?\n/);
  const violations = [];
  let inTemplate = false;

  for (let i = 0; i < cleanLines.length; i += 1) {
    const cleanLine = cleanLines[i];
    const rawLine = rawLines[i] ?? '';
    const { ranges, endInTemplate } = collectStringRanges(cleanLine, inTemplate);
    inTemplate = endInTemplate;

    if (rawLine.includes('// tokens-ok')) {
      continue;
    }

    const lineMatches = [];

    for (const m of cleanLine.matchAll(HEX_RE)) {
      if (isInsideRanges(m.index, ranges)) {
        lineMatches.push({ index: m.index, match: m[0], rule: 'hex-color' });
      }
    }

    for (const m of cleanLine.matchAll(COLOR_FN_RE)) {
      lineMatches.push({ index: m.index, match: m[0], rule: 'color-function' });
    }

    for (const m of cleanLine.matchAll(ARBITRARY_PX_RE)) {
      lineMatches.push({ index: m.index, match: m[0], rule: 'arbitrary-px' });
    }

    lineMatches.sort((a, b) => a.index - b.index);
    for (const item of lineMatches) {
      violations.push({
        file: filePath,
        line: i + 1,
        match: item.match,
        rule: item.rule,
      });
    }
  }

  return violations;
}

/**
 * Recursively collect .ts/.tsx files under rootDir, excluding excludedDirs.
 * @param {string} rootDir
 * @param {string[]} excludedDirs
 * @returns {string[]}
 */
export function collectSourceFiles(rootDir, excludedDirs = []) {
  if (!fs.existsSync(rootDir)) {
    return [];
  }
  const results = [];
  const entries = fs.readdirSync(rootDir, { withFileTypes: true });
  for (const entry of entries) {
    const fullPath = path.join(rootDir, entry.name);
    if (entry.isDirectory()) {
      const normalized = path.resolve(fullPath);
      if (excludedDirs.some((ex) => normalized === path.resolve(ex))) {
        continue;
      }
      results.push(...collectSourceFiles(fullPath, excludedDirs));
    } else if (entry.isFile() && /\.(ts|tsx)$/.test(entry.name)) {
      results.push(fullPath);
    }
  }
  return results.sort();
}
