import { describe, expect, it } from "vitest";
import { parseUnifiedDiff } from "@/features/diff/parseUnifiedDiff";

describe("parseUnifiedDiff", () => {
  it("returns empty files and truncated=false for empty diff", () => {
    expect(parseUnifiedDiff("")).toEqual({ files: [], truncated: false });
    expect(parseUnifiedDiff("   \n\n")).toEqual({ files: [], truncated: false });
  });

  it("parses multi-file unified diff with accurate line numbers and counts", () => {
    const raw = [
      "diff --git a/app.py b/app.py",
      "index 1111111..2222222 100644",
      "--- a/app.py",
      "+++ b/app.py",
      "@@ -1,3 +1,4 @@",
      " print('kband')",
      "-print('old')",
      "+print('new')",
      "+print('ready')",
      " # end",
      "diff --git a/src/new.ts b/src/new.ts",
      "new file mode 100644",
      "index 0000000..3333333",
      "--- /dev/null",
      "+++ b/src/new.ts",
      "@@ -0,0 +1,2 @@",
      "+export const a = 1;",
      "+export const b = 2;",
    ].join("\n");

    const parsed = parseUnifiedDiff(raw);
    expect(parsed.truncated).toBe(false);
    expect(parsed.files).toHaveLength(2);

    const first = parsed.files[0];
    expect(first.displayPath).toBe("app.py");
    expect(first.status).toBe("modified");
    expect(first.binary).toBe(false);
    expect(first.additions).toBe(2);
    expect(first.deletions).toBe(1);
    expect(first.lineCount).toBe(5);
    expect(first.hunks).toHaveLength(1);
    expect(first.hunks[0].lines).toEqual([
      { type: "context", oldNum: 1, newNum: 1, text: "print('kband')" },
      { type: "del", oldNum: 2, newNum: null, text: "print('old')" },
      { type: "add", oldNum: null, newNum: 2, text: "print('new')" },
      { type: "add", oldNum: null, newNum: 3, text: "print('ready')" },
      { type: "context", oldNum: 3, newNum: 4, text: "# end" },
    ]);

    const second = parsed.files[1];
    expect(second.displayPath).toBe("src/new.ts");
    expect(second.status).toBe("added");
    expect(second.additions).toBe(2);
    expect(second.deletions).toBe(0);
    expect(second.hunks[0].lines).toEqual([
      { type: "add", oldNum: null, newNum: 1, text: "export const a = 1;" },
      { type: "add", oldNum: null, newNum: 2, text: "export const b = 2;" },
    ]);
  });

  it("parses deleted, renamed, binary files, and no-newline meta markers", () => {
    const raw = [
      "diff --git a/old_name.ts b/new_name.ts",
      "similarity index 95%",
      "rename from old_name.ts",
      "rename to new_name.ts",
      "--- a/old_name.ts",
      "+++ b/new_name.ts",
      "@@ -1 +1 @@",
      "-const x = 1;",
      "\\ No newline at end of file",
      "+const x = 2;",
      "\\ No newline at end of file",
      "diff --git a/assets/logo.png b/assets/logo.png",
      "new file mode 100644",
      "Binary files /dev/null and b/assets/logo.png differ",
      "diff --git a/legacy.txt b/legacy.txt",
      "deleted file mode 100644",
      "--- a/legacy.txt",
      "+++ /dev/null",
      "@@ -1 +0,0 @@",
      "-bye",
    ].join("\n");

    const parsed = parseUnifiedDiff(raw);
    expect(parsed.files).toHaveLength(3);

    expect(parsed.files[0].status).toBe("renamed");
    expect(parsed.files[0].displayPath).toBe("old_name.ts → new_name.ts");
    expect(parsed.files[0].hunks[0].lines[1]).toEqual({
      type: "meta",
      oldNum: null,
      newNum: null,
      text: "\\ No newline at end of file",
    });

    expect(parsed.files[1].binary).toBe(true);
    expect(parsed.files[1].displayPath).toBe("assets/logo.png");
    expect(parsed.files[1].hunks).toEqual([]);

    expect(parsed.files[2].status).toBe("deleted");
    expect(parsed.files[2].displayPath).toBe("legacy.txt");
    expect(parsed.files[2].deletions).toBe(1);
  });

  it("parses plain unified diff without diff --git header and detects truncation marker", () => {
    const raw = [
      "--- a/notes.md",
      "+++ b/notes.md",
      "@@ -1,2 +1,2 @@",
      " # Title",
      "-old line",
      "+new line",
      "... (truncated after 65536 bytes)",
    ].join("\n");

    const parsed = parseUnifiedDiff(raw);
    expect(parsed.truncated).toBe(true);
    expect(parsed.files).toHaveLength(1);
    expect(parsed.files[0].displayPath).toBe("notes.md");
    expect(parsed.files[0].additions).toBe(1);
    expect(parsed.files[0].deletions).toBe(1);
  });
});
