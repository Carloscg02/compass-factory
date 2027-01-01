export interface AuditBlocker {
  cause?: string;
  severity: string;
  criterion: string;
  location: string;
  scenario: string;
  evidence: string;
}

export interface AuditVerified {
  scenario: string;
  location: string;
  observed: string;
  evidence: string;
}

export interface AuditReport {
  verdict: string;
  blockers: AuditBlocker[];
  verified: AuditVerified[];
  suggestions: string[];
}

const AUDIT_LINE_RE = /^\s*AUDIT_V1:\s*(.*)$/i;
const VERDICT_LINE_RE = /^\s*VERDICT:\s*(.*)$/i;
const CODE_FENCE_LINE_RE = /^\s*```[a-z0-9_-]*\s*$/i;
const ALLOWED_VERDICTS: ReadonlySet<string> = new Set([
  "APPROVED",
  "REQUEST_CHANGES",
  "REJECTED",
  "ESCALATE_SPEC",
]);

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function hasRequiredStringFields(
  value: unknown,
  required: readonly string[],
): value is Record<string, unknown> {
  if (!isPlainObject(value)) return false;
  return required.every((key) => typeof value[key] === "string");
}

function parseBlockers(value: unknown): AuditBlocker[] | null {
  if (!Array.isArray(value)) return null;
  const required = ["severity", "criterion", "location", "scenario", "evidence"] as const;
  const blockers: AuditBlocker[] = [];
  for (const item of value) {
    if (!hasRequiredStringFields(item, required)) return null;
    if (item.cause !== undefined && typeof item.cause !== "string") return null;
    blockers.push({
      cause: typeof item.cause === "string" ? item.cause : undefined,
      severity: item.severity as string,
      criterion: item.criterion as string,
      location: item.location as string,
      scenario: item.scenario as string,
      evidence: item.evidence as string,
    });
  }
  return blockers;
}

function parseVerified(value: unknown): AuditVerified[] | null {
  if (!Array.isArray(value)) return null;
  const required = ["scenario", "location", "observed", "evidence"] as const;
  const verified: AuditVerified[] = [];
  for (const item of value) {
    if (!hasRequiredStringFields(item, required)) return null;
    verified.push({
      scenario: item.scenario as string,
      location: item.location as string,
      observed: item.observed as string,
      evidence: item.evidence as string,
    });
  }
  return verified;
}

function parseSuggestions(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  if (!value.every((entry) => typeof entry === "string")) return null;
  return value;
}

/**
 * Parse an `AUDIT_V1: <json>` + `VERDICT: <verdict>` pair defensively.
 * Invalid, duplicated or incomplete reports return null so callers fall back
 * to the existing raw rendering without throwing.
 */
export function parseAuditReport(raw: string): AuditReport | null {
  if (!raw) return null;
  const lines = raw.split(/\r?\n/).filter((line) => !CODE_FENCE_LINE_RE.test(line));
  const auditLines = lines
    .map((line) => AUDIT_LINE_RE.exec(line))
    .filter((match): match is RegExpExecArray => match !== null);
  if (auditLines.length !== 1) return null;

  const verdictLines = lines
    .map((line) => VERDICT_LINE_RE.exec(line))
    .filter((match): match is RegExpExecArray => match !== null);
  if (verdictLines.length !== 1) return null;
  const verdict = verdictLines[0][1].trim().toUpperCase();
  if (!ALLOWED_VERDICTS.has(verdict)) return null;

  let parsed: unknown;
  try {
    parsed = JSON.parse(auditLines[0][1].trim());
  } catch {
    return null;
  }
  if (!isPlainObject(parsed)) return null;

  const blockers = parseBlockers(parsed.blockers);
  const verified = parseVerified(parsed.verified);
  const suggestions = parseSuggestions(parsed.suggestions);
  if (!blockers || !verified || !suggestions) return null;

  return { verdict, blockers, verified, suggestions };
}
