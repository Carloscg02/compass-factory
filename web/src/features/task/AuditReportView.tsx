import type { SignalTone } from "@/domain/status";
import { MetaSep } from "@/ui/Layout";
import { SignalGlyph, toneTextClass } from "@/ui/Status";
import type { AuditReport } from "./parseAuditReport";

function verdictTone(verdict: string): SignalTone {
  const normalized = verdict.toUpperCase();
  if (normalized === "APPROVED") return "pass";
  if (normalized === "REQUEST_CHANGES" || normalized === "REJECTED") return "fail";
  if (normalized === "ESCALATE_SPEC") return "attention";
  return "idle";
}

function severityTone(severity: string): SignalTone {
  const normalized = severity.toUpperCase();
  if (normalized === "CRITICAL" || normalized === "HIGH") return "fail";
  if (normalized === "MAJOR") return "attention";
  return "idle";
}

/**
 * Flat Anti-Carditis rendering of an AUDIT_V1 report: verdict glyph, counters
 * and divider-separated lists without cards, pills or inline styles.
 */
export function AuditReportView({ report }: { report: AuditReport }) {
  const tone = verdictTone(report.verdict);

  return (
    <div className="min-w-0 border-t border-border-subtle">
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-border-subtle py-2">
        <span className="flex min-w-0 items-center gap-2">
          <SignalGlyph tone={tone} />
          <span className="font-mono text-meta uppercase text-text-muted">Veredicto</span>
        </span>
        <span className={`font-mono text-dense font-medium ${toneTextClass(tone)}`}>
          {report.verdict}
        </span>
        <MetaSep />
        <span className="num font-mono text-meta text-text-secondary">
          Bloqueantes {report.blockers.length}
        </span>
        <MetaSep />
        <span className="num font-mono text-meta text-text-secondary">
          Verificados {report.verified.length}
        </span>
        <MetaSep />
        <span className="num font-mono text-meta text-text-secondary">
          Sugerencias {report.suggestions.length}
        </span>
      </div>

      <div className="border-b border-border-subtle py-2">
        <p className="font-mono text-meta uppercase text-text-muted">Bloqueantes</p>
        {report.blockers.length === 0 ? (
          <p className="mt-1 text-meta text-text-secondary">Sin bloqueantes.</p>
        ) : (
          <ul className="mt-1 min-w-0">
            {report.blockers.map((blocker, index) => (
              <li
                key={`${blocker.criterion}-${blocker.location}-${index}`}
                className="min-w-0 border-t border-border-subtle py-2 first:border-t-0 first:pt-1"
              >
                <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-meta">
                  <SignalGlyph tone={severityTone(blocker.severity)} />
                  <span className="font-mono font-medium uppercase text-text-primary">
                    {blocker.severity}
                  </span>
                  {blocker.cause && (
                    <>
                      <MetaSep />
                      <span className="font-mono text-text-secondary">{blocker.cause}</span>
                    </>
                  )}
                  <MetaSep />
                  <span className="font-mono text-text-secondary">{blocker.criterion}</span>
                  <MetaSep />
                  <span className="font-mono wrap-anywhere text-text-muted">
                    {blocker.location}
                  </span>
                </div>
                <p className="mt-1 text-dense wrap-anywhere text-text-primary">
                  {blocker.scenario}
                </p>
                <p className="mt-0.5 text-meta wrap-anywhere text-text-secondary">
                  {blocker.evidence}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="border-b border-border-subtle py-2">
        <p className="font-mono text-meta uppercase text-text-muted">Escenarios verificados</p>
        {report.verified.length === 0 ? (
          <p className="mt-1 text-meta text-text-secondary">Sin escenarios verificados.</p>
        ) : (
          <ul className="mt-1 min-w-0">
            {report.verified.map((item, index) => (
              <li
                key={`${item.scenario}-${item.location}-${index}`}
                className="min-w-0 border-t border-border-subtle py-2 first:border-t-0 first:pt-1"
              >
                <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                  <SignalGlyph tone="pass" />
                  <span className="font-mono text-dense font-medium wrap-anywhere text-text-primary">
                    {item.scenario}
                  </span>
                  <MetaSep />
                  <span className="font-mono text-meta wrap-anywhere text-text-muted">
                    {item.location}
                  </span>
                </div>
                <p className="mt-1 font-mono text-meta wrap-anywhere text-text-secondary">
                  {item.observed}
                </p>
                <p className="mt-0.5 text-meta wrap-anywhere text-text-secondary">
                  {item.evidence}
                </p>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="border-b border-border-subtle py-2">
        <p className="font-mono text-meta uppercase text-text-muted">Sugerencias</p>
        {report.suggestions.length === 0 ? (
          <p className="mt-1 text-meta text-text-secondary">Sin sugerencias.</p>
        ) : (
          <ul className="mt-1 min-w-0">
            {report.suggestions.map((suggestion, index) => (
              <li
                key={`${suggestion}-${index}`}
                className="min-w-0 border-t border-border-subtle py-1.5 text-meta wrap-anywhere text-text-secondary first:border-t-0"
              >
                {suggestion}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
