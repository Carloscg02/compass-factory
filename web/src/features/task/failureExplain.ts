import type { TaskRetryDiagnostics } from "@/api/types";

export interface ExplainedTaskFailure {
  headline: string;
  summary: string;
  highlights: string[];
  nextStep: string;
  technicalDetail: string | null;
}

const HEADLINE_BY_CAUSE: Record<string, string> = {
  audit: "El Auditor independiente pidió cambios antes de aprobar",
  check: "Falló una comprobación automática",
  agent: "La ejecución se detuvo durante el trabajo de un agente",
  git_sync: "Conflicto al sincronizar con la rama principal",
  delivery: "Falló la entrega del PR o la puerta final",
  dependency: "Bloqueada por una tarea previa sin completar",
  unknown: "La tarea se detuvo con una incidencia",
};

const DEFAULT_SUMMARY_BY_CAUSE: Record<string, string> = {
  audit: "Se conservaron tus cambios en el worktree para corregir los puntos señalados sin empezar de cero.",
  check: "Las pruebas o controles estáticos devolvieron un error que bloquea el avance.",
  agent: "El agente no pudo completar esta etapa por un error técnico o límite operativo.",
  git_sync: "La rama de la tarea chocó con cambios recientes de la rama principal.",
  delivery: "El código está construido, pero falló la publicación o fusión del PR.",
  dependency: "Esta tarea depende de otra que falló o sigue pendiente en la cola.",
  unknown: "Puedes revisar el detalle técnico y reintentar desde la etapa recomendada.",
};

const INCONCLUSIVE_AUDIT_PREFIX = "Auditoría inconclusa:";
const PREEXISTING_FAILURE_PREFIX = "Fallo del entorno anterior al cambio:";
const NUMBERED_FINDING_RE = /^\s*\d+\.\s+(.+)$/;
const COMMAND_FAILED_RE = /Command\s+`([^`]+)`\s+failed(?:\s*\(exit_code=(-?\d+)\))?/g;
const VERDICT_LINE_RE = /^\s*(?:FINAL\s+)?VERDICT\s*:/i;
const QUOTA_EXHAUSTED_RE =
  /\bquota\s+(?:exhausted|exceeded)\b|\bout\s+of\s+quota\b|\binsufficient[_\s]+quota\b|\bexceeded\s+(?:your\s+)?(?:current\s+)?quota\b|\busage\s+limit\b|\bcredit\s+balance(?:\s+is)?\s+(?:too\s+low|exhausted|depleted)\b|\bbilling\s+hard\s+limit\b|\b(?:daily|weekly|monthly|plan|account|token)\s+limit\s+(?:reached|exceeded|exhausted)\b/i;

function cleanMarkdownInline(text: string): string {
  return text
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/[*`#]+/g, "")
    .replace(/\[(CRITICAL|MAJOR|MINOR)\]\s*/gi, "$1 · ")
    .replace(/\s+/g, " ")
    .trim();
}

function truncateLine(text: string, limit = 180): string {
  if (text.length <= limit) return text;
  const sliced = text.slice(0, limit - 1).trimEnd();
  return `${sliced}…`;
}

function extractHighlights(cause: string, rawReason: string): string[] {
  const highlights: string[] = [];
  const seen = new Set<string>();

  const pushUnique = (item: string) => {
    if (highlights.length >= 3) return;
    const cleaned = truncateLine(item.trim());
    if (!cleaned || seen.has(cleaned)) return;
    seen.add(cleaned);
    highlights.push(cleaned);
  };

  for (const line of rawReason.split(/\r?\n/)) {
    if (VERDICT_LINE_RE.test(line)) continue;
    const match = NUMBERED_FINDING_RE.exec(line);
    if (match) {
      pushUnique(cleanMarkdownInline(match[1]));
      if (highlights.length >= 3) break;
    }
  }

  for (const match of rawReason.matchAll(COMMAND_FAILED_RE)) {
    const cmd = match[1]?.trim();
    const code = match[2];
    if (cmd) {
      pushUnique(code ? `Comprobación fallida: ${cmd} (código ${code})` : `Comprobación fallida: ${cmd}`);
      if (highlights.length >= 3) break;
    }
  }

  if (cause === "agent" && highlights.length === 0) {
    const lower = rawReason.toLowerCase();
    if (lower.includes("429") || lower.includes("cooldown") || lower.includes("quota")) {
      pushUnique("Se alcanzó un límite temporal de cuota del modelo.");
    } else if (lower.includes("timed out") || lower.includes("timeout")) {
      pushUnique("Se agotó el tiempo máximo configurado para la etapa.");
    } else if (lower.includes("auth") || lower.includes("unauthorized") || lower.includes("401")) {
      pushUnique("Las credenciales del runner devolvieron un error de acceso.");
    }
  }

  return highlights;
}

function extractPlainSummary(cause: string, rawReason: string, highlights: string[]): string {
  if (highlights.length > 0) {
    return cause === "audit"
      ? "Se conservaron tus cambios en el worktree. Puntos principales señalados:"
      : cause === "check"
        ? "Una o más comprobaciones fallaron sobre el candidato actual:"
        : DEFAULT_SUMMARY_BY_CAUSE[cause] ?? DEFAULT_SUMMARY_BY_CAUSE.unknown;
  }

  const usefulLines = rawReason
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(
      (line) =>
        line.length > 0 &&
        !line.startsWith("##") &&
        !VERDICT_LINE_RE.test(line) &&
        !line.startsWith("```"),
    )
    .map(cleanMarkdownInline)
    .filter(Boolean);

  if (usefulLines.length > 0 && usefulLines[0] !== "Sin detalle de error") {
    return truncateLine(usefulLines.slice(0, 2).join(" "), 220);
  }
  return DEFAULT_SUMMARY_BY_CAUSE[cause] ?? DEFAULT_SUMMARY_BY_CAUSE.unknown;
}

export function explainTaskFailure(
  diagnostics: Pick<
    TaskRetryDiagnostics,
    "failure_cause" | "failed_stage" | "failure_reason" | "recommended_reason" | "pause"
  > & { task_status?: string },
): ExplainedTaskFailure {
  const pause = diagnostics.pause;
  if (pause) {
    return {
      headline: "Revisión en pausa antes de otra construcción",
      summary: `Construcciones rechazadas: ${pause.rejections} (límite ${pause.limit}). Motivo: ${pause.explanation}.`,
      highlights: extractHighlights(diagnostics.failure_cause, pause.detail ?? ""),
      nextStep: "Elige cómo seguir. El trabajo se conserva y nada se ejecuta ni se fusiona hasta que decidas.",
      technicalDetail: pause.detail,
    };
  }
  const cause = diagnostics.failure_cause.trim().toLowerCase();
  const rawReason = (diagnostics.failure_reason ?? "").trim();
  const isCancelled = diagnostics.task_status === "CANCELLED";
  // Both quote the reviewer or the tests, so they can neither prove a rejection nor a quota.
  const isInconclusiveAudit = cause === "audit" && rawReason.startsWith(INCONCLUSIVE_AUDIT_PREFIX);
  const isPreexisting = cause === "check" && rawReason.startsWith(PREEXISTING_FAILURE_PREFIX);
  const hasQuotaSignal = !isInconclusiveAudit && !isPreexisting && QUOTA_EXHAUSTED_RE.test(rawReason);
  const isQuotaExhausted = !isCancelled && hasQuotaSignal;

  const headline = isCancelled
    ? `La tarea se canceló en ${diagnostics.failed_stage}`
    : isQuotaExhausted
      ? "Se agotó la cuota del modelo"
      : isInconclusiveAudit
        ? "La auditoría no fue concluyente"
        : isPreexisting
          ? "El entorno ya fallaba antes del cambio"
          : cause === "check"
            ? `${HEADLINE_BY_CAUSE.check} en ${diagnostics.failed_stage}`
            : (HEADLINE_BY_CAUSE[cause] ?? HEADLINE_BY_CAUSE.unknown);

  const highlights = extractHighlights(cause, rawReason);
  const summary = isCancelled
    ? "La ejecución se canceló pero conserva el trabajo, la rama y los consumos previos."
    : isInconclusiveAudit && highlights.length > 0
      ? "El informe del Auditor no se pudo validar. Señala bloqueos sin confirmar:"
      : isPreexisting
        ? truncateLine(rawReason.split("\n", 1)[0], 260)
        : extractPlainSummary(cause, rawReason, highlights);
  const nextStep = hasQuotaSignal
    ? "Reintenta la tarea cuando vuelva la cuota o cambia de modelo en el panel de reintento sin perder el trabajo hecho."
    : diagnostics.recommended_reason?.trim() ||
      "Pulsa «Reintentar tarea» para retomar desde la etapa recomendada sin perder tus cambios.";

  const hasTechnicalDetail =
    rawReason.length > 0 &&
    rawReason !== "Sin detalle de error" &&
    (highlights.length > 0 ||
      rawReason.includes("\n") ||
      /[`#*]{1,2}/.test(rawReason) ||
      rawReason !== summary);

  return {
    headline,
    summary,
    highlights,
    nextStep,
    technicalDetail: hasTechnicalDetail ? rawReason : null,
  };
}
