export type DiffLineType = "context" | "add" | "del" | "meta";

export interface DiffLine {
  type: DiffLineType;
  oldNum: number | null;
  newNum: number | null;
  text: string;
}

export interface DiffHunk {
  header: string;
  lines: DiffLine[];
}

export type DiffFileStatus = "modified" | "added" | "deleted" | "renamed";

export interface DiffFileData {
  id: string;
  oldPath: string;
  newPath: string;
  displayPath: string;
  status: DiffFileStatus;
  binary: boolean;
  /** What changes in it besides its text: it becomes a link, or a program. */
  mode?: string;
  additions: number;
  deletions: number;
  lineCount: number;
  hunks: DiffHunk[];
}

export interface ParsedDiff {
  files: DiffFileData[];
  truncated: boolean;
}

const HUNK_RE = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;
const DIFF_GIT_RE = /^diff --git (?:"a\/(.+?)"|a\/(\S+)) (?:"b\/(.+?)"|b\/(\S+))$/;
/** A name with spaces comes without quotes, and then the two are known to be the same. */
const DIFF_GIT_SAME_RE = /^diff --git a\/(.+) b\/\1$/;
const TRUNCATED_RE = /^\s*(?:\.\.\.\s*\(truncated|\[truncated\b|diff truncated)/i;

function stripDiffPrefix(rawPath: string, prefix: "a/" | "b/"): string {
  let clean = rawPath.trim();
  if (clean.startsWith('"') && clean.endsWith('"') && clean.length >= 2) {
    clean = clean.slice(1, -1);
  }
  const tabIndex = clean.indexOf("\t");
  if (tabIndex >= 0) {
    clean = clean.slice(0, tabIndex);
  }
  if (clean === "/dev/null") return "/dev/null";
  return clean.startsWith(prefix) ? clean.slice(prefix.length) : clean;
}

interface MutableFile {
  oldPath: string;
  newPath: string;
  status: DiffFileStatus;
  binary: boolean;
  mode?: string;
  additions: number;
  deletions: number;
  lineCount: number;
  hunks: DiffHunk[];
}

/** What a mode of git means, when it is not that of any other file. */
function modeLabel(mode: string): string | undefined {
  if (mode === "120000") return "enlace";
  return mode === "100755" ? "ejecutable" : undefined;
}

function createEmptyFile(oldPath = "", newPath = ""): MutableFile {
  return {
    oldPath,
    newPath,
    status: "modified",
    binary: false,
    additions: 0,
    deletions: 0,
    lineCount: 0,
    hunks: [],
  };
}

function finalizeFile(file: MutableFile, index: number): DiffFileData {
  let displayPath: string;
  if (file.status === "renamed" && file.oldPath && file.newPath && file.oldPath !== file.newPath) {
    displayPath = `${file.oldPath} → ${file.newPath}`;
  } else if (file.status === "deleted") {
    displayPath = file.oldPath && file.oldPath !== "/dev/null" ? file.oldPath : file.newPath;
  } else {
    displayPath = file.newPath && file.newPath !== "/dev/null" ? file.newPath : file.oldPath;
  }

  return {
    id: `${index}-${displayPath || "file"}`,
    oldPath: file.oldPath,
    newPath: file.newPath,
    displayPath: displayPath || "(sin ruta)",
    status: file.status,
    binary: file.binary,
    mode: file.mode,
    additions: file.additions,
    deletions: file.deletions,
    lineCount: file.lineCount,
    hunks: file.hunks,
  };
}

/**
 * Pure parser for standard git/unified diffs into structured per-file hunks.
 */
export function parseUnifiedDiff(diffText: string): ParsedDiff {
  if (!diffText || !diffText.trim()) {
    return { files: [], truncated: false };
  }

  const lines = diffText.replace(/\r\n/g, "\n").split("\n");
  // Drop trailing empty element from final newline.
  if (lines.length > 0 && lines[lines.length - 1] === "") {
    lines.pop();
  }

  const files: DiffFileData[] = [];
  let currentFile: MutableFile | null = null;
  let currentHunk: DiffHunk | null = null;
  let oldCursor = 0;
  let newCursor = 0;
  let oldRemaining = 0;
  let newRemaining = 0;
  let truncated = false;

  const flushHunk = () => {
    if (currentFile && currentHunk) {
      currentFile.hunks.push(currentHunk);
      currentHunk = null;
    }
  };

  const flushFile = () => {
    flushHunk();
    if (currentFile) {
      files.push(finalizeFile(currentFile, files.length));
      currentFile = null;
    }
  };

  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];

    const inActiveHunk = currentHunk !== null && (oldRemaining > 0 || newRemaining > 0);

    if (!inActiveHunk && TRUNCATED_RE.test(line)) {
      truncated = true;
      continue;
    }

    if (line.startsWith("diff --git ")) {
      flushFile();
      const match = DIFF_GIT_RE.exec(line);
      const same = match ? "" : (DIFF_GIT_SAME_RE.exec(line)?.[1] ?? "");
      const oldP = match ? (match[1] ?? match[2] ?? "") : same;
      const newP = match ? (match[3] ?? match[4] ?? "") : same;
      currentFile = createEmptyFile(oldP, newP);
      oldRemaining = 0;
      newRemaining = 0;
      continue;
    }

    if (!inActiveHunk && line.startsWith("--- ")) {
      if (!currentFile || currentFile.hunks.length > 0) {
        flushFile();
        currentFile = createEmptyFile();
      }
      const parsedOld = stripDiffPrefix(line.slice(4), "a/");
      currentFile.oldPath = parsedOld;
      if (parsedOld === "/dev/null") {
        currentFile.status = "added";
      }
      continue;
    }

    if (!inActiveHunk && currentFile && line.startsWith("+++ ")) {
      const parsedNew = stripDiffPrefix(line.slice(4), "b/");
      currentFile.newPath = parsedNew;
      if (parsedNew === "/dev/null") {
        currentFile.status = "deleted";
      }
      continue;
    }

    const hunkMatch = HUNK_RE.exec(line);
    if (hunkMatch && (!inActiveHunk || currentHunk === null)) {
      if (!currentFile) {
        currentFile = createEmptyFile();
      }
      flushHunk();
      oldCursor = Number(hunkMatch[1]);
      oldRemaining = hunkMatch[2] !== undefined ? Number(hunkMatch[2]) : 1;
      newCursor = Number(hunkMatch[3]);
      newRemaining = hunkMatch[4] !== undefined ? Number(hunkMatch[4]) : 1;
      currentHunk = { header: line, lines: [] };
      continue;
    }

    if (currentHunk !== null) {
      if (line.startsWith("\\")) {
        currentHunk.lines.push({
          type: "meta",
          oldNum: null,
          newNum: null,
          text: line,
        });
        currentFile!.lineCount += 1;
        continue;
      }

      if (oldRemaining > 0 || newRemaining > 0) {
        if (line.startsWith("+")) {
          currentHunk.lines.push({
            type: "add",
            oldNum: null,
            newNum: newCursor,
            text: line.slice(1),
          });
          newCursor += 1;
          if (newRemaining > 0) newRemaining -= 1;
          currentFile!.additions += 1;
          currentFile!.lineCount += 1;
          continue;
        }
        if (line.startsWith("-")) {
          currentHunk.lines.push({
            type: "del",
            oldNum: oldCursor,
            newNum: null,
            text: line.slice(1),
          });
          oldCursor += 1;
          if (oldRemaining > 0) oldRemaining -= 1;
          currentFile!.deletions += 1;
          currentFile!.lineCount += 1;
          continue;
        }
        if (line.startsWith(" ") || line === "") {
          currentHunk.lines.push({
            type: "context",
            oldNum: oldCursor,
            newNum: newCursor,
            text: line.startsWith(" ") ? line.slice(1) : "",
          });
          oldCursor += 1;
          newCursor += 1;
          if (oldRemaining > 0) oldRemaining -= 1;
          if (newRemaining > 0) newRemaining -= 1;
          currentFile!.lineCount += 1;
          continue;
        }
      }

      // If we reach here outside expected hunk line counts, close current hunk and re-evaluate.
      if (TRUNCATED_RE.test(line)) {
        truncated = true;
        continue;
      }
    }

    if (currentFile && currentHunk === null) {
      if (line.startsWith("new file mode")) {
        currentFile.status = "added";
        currentFile.mode = modeLabel(line.slice("new file mode ".length).trim());
      } else if (/^index \S+ 120000$/.test(line)) {
        currentFile.mode = modeLabel("120000");
      } else if (line.startsWith("new mode ")) {
        currentFile.mode = modeLabel(line.slice("new mode ".length).trim()) ?? "ya no ejecutable";
      } else if (line.startsWith("deleted file mode")) {
        currentFile.status = "deleted";
      } else if (line.startsWith("rename from ")) {
        currentFile.status = "renamed";
        currentFile.oldPath = line.slice("rename from ".length).trim();
      } else if (line.startsWith("rename to ")) {
        currentFile.status = "renamed";
        currentFile.newPath = line.slice("rename to ".length).trim();
      } else if (line.startsWith("Binary files ") || line === "GIT binary patch") {
        currentFile.binary = true;
      }
    }
  }

  flushFile();

  return { files, truncated };
}
