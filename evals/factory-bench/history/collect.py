"""Freeze the size and paths of each change on the main line. Needs the full history.

cd evals/factory-bench/history && python collect.py <first> <last> > diffs.json
"""

import json
import subprocess
import sys


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def number(value: str) -> int | None:
    return None if value == "-" else int(value)


def main() -> None:
    first, last = sys.argv[1:]
    changes = []
    log = git("log", "--reverse", "--first-parent", "--format=%H %cs", f"{first}~1..{last}")
    for line in log.splitlines():
        revision, date = line.split()
        rows = git("diff", "--no-renames", "--numstat", "-z", f"{revision}~1", revision)
        files = []
        for row in filter(None, rows.split("\0")):
            added, deleted, name = row.split("\t")
            files.append([name, number(added), number(deleted)])
        changes.append(dict(revision=revision, date=date, files=files))
    head = dict(
        base_version=git("rev-parse", last).strip(),
        absent=[
            "Contenido de los diffs. No se puede evaluar aquí si un cambio debilita tests.",
            "Decisión humana sobre cada cambio. La clasificación antigua no es una verdad.",
            "Archivos binarios, sin recuento de líneas.",
        ],
    )
    rows = ",\n".join(json.dumps(change, ensure_ascii=False) for change in changes)
    print(json.dumps(head, ensure_ascii=False, indent=2)[:-2] + f',\n  "changes": [\n{rows}\n]}}')


if __name__ == "__main__":
    main()
