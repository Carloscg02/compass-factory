import { useState } from "react";
import type { BaseRedEvidence, BaseRedStatus } from "@/api/types";
import type { SignalTone } from "@/domain/status";
import { Disclosure } from "@/ui/Disclosure";
import { RowList, Section } from "@/ui/Layout";
import { SignalLabel } from "@/ui/Status";

const OUTCOME = {
  fail_then_pass: { tone: "pass", label: "Falla en base · pasa en candidato" },
  pass_then_pass: { tone: "idle", label: "Pasa en base y candidato" },
  inconclusive: { tone: "attention", label: "No concluyente" },
  skipped: { tone: "idle", label: "Omitida" },
} satisfies Record<BaseRedStatus, { tone: SignalTone; label: string }>;

const duration = new Intl.NumberFormat("es", {
  style: "unit",
  unit: "second",
  maximumFractionDigits: 2,
});

const PYTHON_RUNNER_MISSING_RE = /\bpython[\d.]*(?:\.exe)?:\s*No module named\b/i;
const PYTHON_MISSING_MODULE_RE = /\bModuleNotFoundError:\s*No module named\s+['"]([^'"]+)['"]/gi;
const JS_MISSING_MODULE_RE =
  /\b(?:Failed to resolve import|Cannot find module)\s+['"]([^'"]+)['"]/gi;

const INFRA_MODULES = new Set([
  "pytest",
  "_pytest",
  "unittest",
  "pip",
  "venv",
  "virtualenv",
  "poetry",
  "uv",
  "ruff",
  "mypy",
  "flake8",
  "black",
  "pluggy",
  "packaging",
  "iniconfig",
  "vitest",
  "jest",
  "mocha",
  "playwright",
  "@playwright/test",
  "vite",
  "tsx",
  "ts-node",
  "typescript",
  "eslint",
  "node",
  "npm",
  "pnpm",
  "yarn",
  "jsdom",
  "happy-dom",
]);

function isInfraModule(specifier: string): boolean {
  const normalized = specifier.trim().toLowerCase();
  if (!normalized) return true;
  if (INFRA_MODULES.has(normalized)) return true;
  const pyRoot = normalized.split(".")[0];
  if (INFRA_MODULES.has(pyRoot)) return true;
  const jsRoot = normalized.startsWith("@")
    ? normalized.split("/").slice(0, 2).join("/")
    : normalized.split("/")[0];
  return INFRA_MODULES.has(jsRoot);
}

const SRC_PACKAGE_RE = /(?:^|[\s"'(/\\])src[/\\]([a-zA-Z_]\w*)[/\\]/g;
const GENERIC_TEST_DIRS = new Set([
  "tests",
  "test",
  "src",
  "lib",
  "web",
  "unit",
  "e2e",
  "spec",
]);
const GENERIC_MODULE_STEMS = new Set([
  "test",
  "tests",
  "core",
  "utils",
  "helpers",
  "models",
  "api",
  "web",
  "cli",
  "app",
  "main",
  "config",
  "cloud",
  "orm",
]);

function extractProjectModuleHints(
  testFiles: string[],
  errorExcerpt: string,
): { stems: Set<string>; packages: Set<string> } {
  const stems = new Set<string>();
  const packages = new Set<string>();
  for (const rawPath of testFiles) {
    const normalized = rawPath.replace(/\\/g, "/");
    const parts = normalized.split("/").filter(Boolean);
    const filename = parts[parts.length - 1] ?? "";
    if (filename.endsWith(".py")) {
      const stem = filename.slice(0, -3).toLowerCase();
      if (stem.startsWith("test_") && stem.length > 5) {
        stems.add(stem.slice(5));
      } else if (stem.endsWith("_test") && stem.length > 5) {
        stems.add(stem.slice(0, -5));
      }
    }
    for (const dir of parts.slice(0, -1)) {
      const lower = dir.toLowerCase();
      if (!GENERIC_TEST_DIRS.has(lower) && /^[a-z_]\w*$/.test(lower)) {
        packages.add(lower);
      }
    }
  }
  for (const line of errorExcerpt.split(/\r?\n/)) {
    const lowerLine = line.toLowerCase();
    if (lowerLine.includes("site-packages") || lowerLine.includes("dist-packages")) {
      continue;
    }
    for (const match of line.matchAll(SRC_PACKAGE_RE)) {
      const pkg = (match[1] ?? "").toLowerCase();
      if (pkg && !GENERIC_TEST_DIRS.has(pkg) && !isInfraModule(pkg)) {
        packages.add(pkg);
      }
    }
  }
  return { stems, packages };
}

function isProjectPythonModule(
  specifier: string,
  testFiles: string[],
  errorExcerpt: string,
): boolean {
  const trimmed = specifier.trim();
  if (!trimmed || isInfraModule(trimmed)) {
    return false;
  }
  const lower = trimmed.toLowerCase();
  const segments = lower.split(".").filter(Boolean);
  if (segments.length === 0) {
    return false;
  }
  const { stems, packages } = extractProjectModuleHints(testFiles, errorExcerpt);
  if (segments.length === 1) {
    return stems.has(segments[0]) || packages.has(segments[0]);
  }
  if (packages.has(segments[0])) {
    return true;
  }
  const leaf = segments[segments.length - 1];
  return (
    (leaf.includes("_") || leaf.length >= 6) &&
    !GENERIC_MODULE_STEMS.has(leaf) &&
    stems.has(leaf)
  );
}

function isLocalJsImport(specifier: string): boolean {
  const trimmed = specifier.trim();
  return (
    trimmed.startsWith("./") ||
    trimmed.startsWith("../") ||
    trimmed.startsWith("/") ||
    trimmed.startsWith("@/") ||
    trimmed.startsWith("~/") ||
    trimmed.startsWith("src/")
  );
}

function isMissingBaseModuleDiagnostic(baseRed: BaseRedEvidence): boolean {
  if (baseRed.status !== "inconclusive") {
    return false;
  }
  const combined = `${baseRed.reason ?? ""}\n${baseRed.error_excerpt ?? ""}`;
  if (PYTHON_RUNNER_MISSING_RE.test(combined)) {
    return false;
  }
  for (const match of combined.matchAll(PYTHON_MISSING_MODULE_RE)) {
    if (isProjectPythonModule(match[1] ?? "", baseRed.test_files, combined)) {
      return true;
    }
  }
  for (const match of combined.matchAll(JS_MISSING_MODULE_RE)) {
    const specifier = match[1] ?? "";
    if (isLocalJsImport(specifier) && !isInfraModule(specifier)) {
      return true;
    }
  }
  return false;
}

export function BaseRedReceipt({ baseRed }: { baseRed: BaseRedEvidence }) {
  const [detailsOpen, setDetailsOpen] = useState(false);
  const outcome = OUTCOME[baseRed.status];
  const missingBaseModule = isMissingBaseModuleDiagnostic(baseRed);

  return (
    <Section
      id="evidence-base-red"
      title="Base-Red"
      count={baseRed.test_files.length}
      tone={outcome.tone}
      action={<SignalLabel tone={outcome.tone}>{outcome.label}</SignalLabel>}
    >
      <div className="space-y-1 border-b border-border-subtle px-4 py-3 lg:px-6">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <p className="text-body font-medium text-text-primary lg:text-dense">
            Modo observación ({baseRed.mode || "shadow"})
          </p>
          <span className="num ml-auto whitespace-nowrap font-mono text-meta text-text-muted">
            {duration.format(baseRed.duration_sec)}
          </span>
        </div>
        <p className="text-meta text-text-secondary">
          Se ejecuta sobre un checkout aislado de base_ref sin afectar las comprobaciones ordinarias.
        </p>
        {missingBaseModule && (
          <p className="text-meta font-medium text-text-primary">
            La prueba nueva importa un módulo ausente en la base, por lo que no pudo ejecutarse
            allí y no demuestra el fallo previo.
          </p>
        )}
        {baseRed.reason && (
          <p className="text-meta wrap-anywhere text-text-primary">{baseRed.reason}</p>
        )}
      </div>

      {baseRed.test_files.length > 0 && (
        <RowList label="Pruebas evaluadas en Base-Red">
          {baseRed.test_files.map((filePath) => (
            <li
              key={filePath}
              className="min-w-0 border-b border-border-subtle px-4 py-2.5 font-mono text-meta wrap-anywhere text-text-secondary lg:px-6"
            >
              {filePath}
            </li>
          ))}
        </RowList>
      )}

      {baseRed.error_excerpt && (
        <div className="border-b border-border-subtle px-4 py-3 lg:px-6">
          <pre className="overflow-x-auto rounded-control border border-border-strong bg-surface-subtle px-3 py-2 font-mono text-mono text-text-secondary">
            {baseRed.error_excerpt}
          </pre>
        </div>
      )}

      <Disclosure
        summary="Detalles técnicos Base-Red"
        open={detailsOpen}
        onOpenChange={setDetailsOpen}
        className="border-b border-border-subtle px-4 lg:px-6"
      >
        <dl className="space-y-2 pb-3 text-meta">
          <div>
            <dt className="text-text-muted">Referencia base</dt>
            <dd className="font-mono wrap-anywhere text-text-secondary">
              {baseRed.base_ref || "HEAD"}
            </dd>
          </div>
          {baseRed.command && (
            <div>
              <dt className="text-text-muted">Comando ejecutado</dt>
              <dd className="font-mono wrap-anywhere text-text-secondary">{baseRed.command}</dd>
            </div>
          )}
          <div>
            <dt className="text-text-muted">Código de salida en base</dt>
            <dd className="num font-mono text-text-secondary">
              {baseRed.base_exit_code == null ? "Sin ejecutar" : `exit ${baseRed.base_exit_code}`}
            </dd>
          </div>
        </dl>
      </Disclosure>
    </Section>
  );
}
