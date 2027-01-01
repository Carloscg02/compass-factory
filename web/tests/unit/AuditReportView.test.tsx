import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AuditReportView } from "@/features/task/AuditReportView";
import type { AuditReport } from "@/features/task/parseAuditReport";

describe("AuditReportView", () => {
  it("renders an approved report with counters, verified scenarios and suggestions", () => {
    const report: AuditReport = {
      verdict: "APPROVED",
      blockers: [],
      verified: [
        {
          scenario: "budget-limit-default-10",
          location: "src/compass_factory/core/budget.py:42",
          observed: "DEFAULT_MAX_ORDER_CALLS = 10",
          evidence: "budget-limit-default-10 => El valor por defecto quedó fijado en 10.",
        },
      ],
      suggestions: ["Separar el helper de serialización."],
    };
    const { container } = render(<AuditReportView report={report} />);

    expect(screen.getByText("Veredicto")).toBeVisible();
    expect(screen.getByText("APPROVED")).toBeVisible();
    expect(container.querySelector('svg[data-tone="pass"]')).not.toBeNull();
    expect(screen.getByText("Bloqueantes 0")).toBeVisible();
    expect(screen.getByText("Verificados 1")).toBeVisible();
    expect(screen.getByText("Sugerencias 1")).toBeVisible();
    expect(screen.getByText("budget-limit-default-10")).toBeVisible();
    expect(screen.getByText("src/compass_factory/core/budget.py:42")).toBeVisible();
    expect(
      screen.getByText("budget-limit-default-10 => El valor por defecto quedó fijado en 10."),
    ).toBeVisible();
    expect(screen.getByText("Separar el helper de serialización.")).toBeVisible();
    expect(screen.queryByText(/"blockers"/)).toBeNull();
  });

  it("renders blockers with severity, criterion, location, scenario and evidence", () => {
    const report: AuditReport = {
      verdict: "REQUEST_CHANGES",
      blockers: [
        {
          cause: "missing-validation",
          severity: "CRITICAL",
          criterion: "CA-1",
          location: "src/parser.py:42",
          scenario: "parse([])",
          evidence: "observed exception instead of []",
        },
      ],
      verified: [],
      suggestions: [],
    };
    const { container } = render(<AuditReportView report={report} />);

    expect(screen.getByText("REQUEST_CHANGES")).toBeVisible();
    expect(container.querySelector('svg[data-tone="fail"]')).not.toBeNull();
    expect(screen.getByText("Bloqueantes 1")).toBeVisible();
    expect(screen.getByText("CRITICAL")).toBeVisible();
    expect(screen.getByText("missing-validation")).toBeVisible();
    expect(screen.getByText("CA-1")).toBeVisible();
    expect(screen.getByText("src/parser.py:42")).toBeVisible();
    expect(screen.getByText("parse([])")).toBeVisible();
    expect(screen.getByText("observed exception instead of []")).toBeVisible();
  });
});
