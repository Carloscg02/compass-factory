import { describe, expect, it } from "vitest";
import { groupDiffFiles } from "@/features/diff/groupDiffFiles";
import type { DiffFileData } from "@/features/diff/parseUnifiedDiff";

function diffFile(path: string, additions = 1, deletions = 0): DiffFileData {
  return {
    id: path,
    oldPath: path,
    newPath: path,
    displayPath: path,
    status: "modified",
    binary: false,
    additions,
    deletions,
    lineCount: additions + deletions,
    hunks: [],
  };
}

describe("groupDiffFiles", () => {
  it("classifies product code, tests and docs/specs with counters", () => {
    const groups = groupDiffFiles([
      diffFile("src/app.py", 3, 1),
      diffFile("web/src/features/App.tsx", 2, 0),
      diffFile("tests/test_app.py", 4, 2),
      diffFile("web/tests/unit/App.test.tsx", 1, 0),
      diffFile("frontend/src/Button.spec.tsx", 1, 0),
      diffFile("docs/brain/design.md", 2, 1),
      diffFile("specs/92-ux/spec.md", 1, 0),
      diffFile("odd/tasks/task-1.md", 1, 0),
    ]);

    expect(groups.map((group) => [group.id, group.label, group.files.length])).toEqual([
      ["code", "Código de producto", 2],
      ["tests", "Pruebas", 3],
      ["docs", "Documentación y specs", 3],
    ]);
    const code = groups[0];
    expect(code.additions).toBe(5);
    expect(code.deletions).toBe(1);
    expect(groups[1].additions).toBe(6);
    expect(groups[1].deletions).toBe(2);
    expect(groups[2].additions).toBe(4);
    expect(groups[2].deletions).toBe(1);
  });

  it("keeps every group open for small diffs and collapses tests/docs for large diffs", () => {
    const small = groupDiffFiles([
      diffFile("src/a.py"),
      diffFile("tests/test_a.py"),
      diffFile("docs/a.md"),
    ]);
    expect(small.every((group) => group.defaultOpen)).toBe(true);

    const files = [
      ...Array.from({ length: 4 }, (_, i) => diffFile(`src/file${i}.ts`)),
      ...Array.from({ length: 4 }, (_, i) => diffFile(`tests/test_file${i}.py`)),
      ...Array.from({ length: 3 }, (_, i) => diffFile(`docs/doc${i}.md`)),
    ];
    const large = groupDiffFiles(files);
    expect(large.find((group) => group.id === "code")?.defaultOpen).toBe(true);
    expect(large.find((group) => group.id === "tests")?.defaultOpen).toBe(false);
    expect(large.find((group) => group.id === "docs")?.defaultOpen).toBe(false);
  });

  it("returns no groups for an empty diff", () => {
    expect(groupDiffFiles([])).toEqual([]);
  });
});
