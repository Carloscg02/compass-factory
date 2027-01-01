import type { DiffFileData } from "./parseUnifiedDiff";

export type DiffFileCategoryId = "code" | "tests" | "docs";

export interface DiffFileGroup {
  id: DiffFileCategoryId;
  label: string;
  files: DiffFileData[];
  additions: number;
  deletions: number;
  defaultOpen: boolean;
}

const LARGE_DIFF_THRESHOLD = 10;

const LABELS: Record<DiffFileCategoryId, string> = {
  code: "Código de producto",
  tests: "Pruebas",
  docs: "Documentación y specs",
};

const ORDER: readonly DiffFileCategoryId[] = ["code", "tests", "docs"];

function filePath(file: DiffFileData): string {
  if (file.newPath && file.newPath !== "/dev/null") return file.newPath;
  if (file.oldPath && file.oldPath !== "/dev/null") return file.oldPath;
  return file.displayPath;
}

function isTestPath(path: string): boolean {
  if (path.startsWith("tests/") || path.includes("/tests/")) return true;
  return (
    /\.(?:test|spec)\.[^/]+$/.test(path) ||
    /_test\.[^/]+$/.test(path) ||
    /(?:^|\/)test_[^/]+$/.test(path)
  );
}

function isDocsPath(path: string): boolean {
  if (
    path.startsWith("docs/") ||
    path.startsWith("specs/") ||
    path.startsWith("odd/")
  ) {
    return true;
  }
  return /\.(?:md|mdx|rst|txt)$/.test(path);
}

function categorize(file: DiffFileData): DiffFileCategoryId {
  const path = filePath(file).replace(/\\/g, "/").toLowerCase();
  if (isTestPath(path)) return "tests";
  if (isDocsPath(path)) return "docs";
  return "code";
}

/**
 * Group diff files into product code, tests and docs/specs. Large diffs start
 * with tests and docs collapsed so product changes remain visible first.
 */
export function groupDiffFiles(files: readonly DiffFileData[]): DiffFileGroup[] {
  const buckets: Record<DiffFileCategoryId, DiffFileData[]> = {
    code: [],
    tests: [],
    docs: [],
  };
  for (const file of files) {
    buckets[categorize(file)].push(file);
  }
  const collapseSecondary = files.length > LARGE_DIFF_THRESHOLD;
  return ORDER.filter((id) => buckets[id].length > 0).map((id) => {
    const groupFiles = buckets[id];
    return {
      id,
      label: LABELS[id],
      files: groupFiles,
      additions: groupFiles.reduce((sum, file) => sum + file.additions, 0),
      deletions: groupFiles.reduce((sum, file) => sum + file.deletions, 0),
      defaultOpen: id === "code" || !collapseSecondary,
    };
  });
}
