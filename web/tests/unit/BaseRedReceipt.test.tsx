import { fireEvent, render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { BaseRedEvidence, BaseRedStatus } from "@/api/types";
import { BaseRedReceipt } from "@/features/evidence/BaseRedReceipt";

const sampleBaseRed: BaseRedEvidence = {
  mode: "shadow",
  status: "fail_then_pass",
  base_ref: "abc1234",
  test_files: ["tests/test_feature.py"],
  command: "pytest -q tests/test_feature.py",
  base_exit_code: 1,
  candidate_passed: true,
  duration_sec: 0.42,
  reason: "Candidate tests failed on base_ref and passed on candidate.",
  error_excerpt: "AssertionError: expected 2 == 1",
};

it.each([
  ["fail_then_pass", "Falla en base · pasa en candidato"],
  ["pass_then_pass", "Pasa en base y candidato"],
  ["inconclusive", "No concluyente"],
  ["skipped", "Omitida"],
] as [BaseRedStatus, string][])("renders status %s with label %s", (status, expectedLabel) => {
  render(<BaseRedReceipt baseRed={{ ...sampleBaseRed, status }} />);
  const region = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(region.getByText(expectedLabel)).toBeVisible();
  expect(region.getByText(/Modo observación \(shadow\)/)).toBeVisible();
  expect(region.getByText("tests/test_feature.py")).toBeVisible();
});

it("reveals base_ref, command, and base exit code in technical details disclosure", () => {
  render(<BaseRedReceipt baseRed={sampleBaseRed} />);
  const region = within(screen.getByRole("region", { name: "Base-Red" }));
  fireEvent.click(region.getByRole("button", { name: /Detalles técnicos Base-Red/ }));
  expect(region.getByText("abc1234")).toBeVisible();
  expect(region.getByText("pytest -q tests/test_feature.py")).toBeVisible();
  expect(region.getByText("exit 1")).toBeVisible();
});

it("explains missing module in base_ref when exit 2 has a compatible import diagnostic", () => {
  render(
    <BaseRedReceipt
      baseRed={{
        ...sampleBaseRed,
        status: "inconclusive",
        base_exit_code: 2,
        test_files: ["tests/test_new_module.py"],
        reason: "Pytest collection failed on base_ref (exit 2).",
        error_excerpt: "ModuleNotFoundError: No module named 'sample_pkg.core.new_module'",
      }}
    />,
  );
  const region = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(region.getByText("No concluyente")).toBeVisible();
  expect(region.getByText(/módulo ausente en la base/i)).toBeVisible();
  expect(region.getByText("Pytest collection failed on base_ref (exit 2).")).toBeVisible();
});

it("explains dotted project python module when traceback references local src package", () => {
  render(
    <BaseRedReceipt
      baseRed={{
        ...sampleBaseRed,
        status: "inconclusive",
        base_exit_code: 2,
        test_files: ["tests/test_feature.py"],
        reason: "Pytest collection failed on base_ref (exit 2).",
        error_excerpt:
          'src/demo_pkg/adapters/web_api.py:12: in <module>\nModuleNotFoundError: No module named \'demo_pkg.core.summary\'',
      }}
    />,
  );
  const region = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(region.getByText(/módulo ausente en la base/i)).toBeVisible();
});

it("does not show missing-module explanation for exit 2 with an unrelated cause", () => {
  render(
    <BaseRedReceipt
      baseRed={{
        ...sampleBaseRed,
        status: "inconclusive",
        base_exit_code: 2,
        reason: "Pytest usage error on base_ref (exit 2).",
        error_excerpt: "ERROR: unrecognized arguments: --strict-markers",
      }}
    />,
  );
  const region = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(region.getByText("No concluyente")).toBeVisible();
  expect(region.queryByText(/módulo ausente en la base/i)).toBeNull();
  expect(region.getByText("Pytest usage error on base_ref (exit 2).")).toBeVisible();
});

it.each([
  [
    "circular import",
    "ImportError: cannot import name 'foo' from partially initialized module 'compass_factory.core.bar' (most likely due to a circular import)",
  ],
  [
    "missing symbol in existing module",
    "ImportError: cannot import name 'resolve_tampering_audit_verdict' from 'compass_factory.core.verification'",
  ],
  [
    "missing python pytest runner",
    "/usr/bin/python: No module named pytest",
  ],
  [
    "missing pytest package in ModuleNotFoundError",
    "ModuleNotFoundError: No module named 'pytest'",
  ],
  [
    "missing vitest runner dependency",
    "Error: Cannot find module 'vitest'",
  ],
  [
    "missing playwright runner dependency",
    'Failed to resolve import "@playwright/test" from "web/tests/e2e/attention.spec.ts"',
  ],
  [
    "missing external python dependency (yaml)",
    "ModuleNotFoundError: No module named 'yaml'",
  ],
  [
    "missing external python dependency (pydantic)",
    "ModuleNotFoundError: No module named 'pydantic'",
  ],
  [
    "missing external dotted python dependency (google.cloud)",
    "ModuleNotFoundError: No module named 'google.cloud'",
  ],
  [
    "missing external dotted python dependency (sqlalchemy.orm)",
    "ModuleNotFoundError: No module named 'sqlalchemy.orm'",
  ],
  [
    "dotted package under site-packages/src",
    '/venv/lib/python3.14/site-packages/src/google/cloud.py:1: in <module>\nModuleNotFoundError: No module named \'google.cloud\'',
  ],
])("does not misclassify %s as a missing module in base_ref", (_label, excerpt) => {
  render(
    <BaseRedReceipt
      baseRed={{
        ...sampleBaseRed,
        status: "inconclusive",
        base_exit_code: 2,
        test_files: ["tests/test_cloud.py"],
        reason: "Pytest collection failed on base_ref (exit 2).",
        error_excerpt: excerpt,
      }}
    />,
  );
  const region = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(region.getByText("No concluyente")).toBeVisible();
  expect(region.queryByText(/módulo ausente en la base/i)).toBeNull();
});

it("explains missing local JS/TS module in base_ref when import resolution fails", () => {
  render(
    <BaseRedReceipt
      baseRed={{
        ...sampleBaseRed,
        status: "inconclusive",
        base_exit_code: 1,
        reason: "Vitest collection failed on base_ref.",
        error_excerpt: 'Failed to resolve import "@/features/approval/summary" from "tests/unit/approval.test.tsx"',
      }}
    />,
  );
  const region = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(region.getByText("No concluyente")).toBeVisible();
  expect(region.getByText(/módulo ausente en la base/i)).toBeVisible();
});

it("explains missing top-level project python module when it matches the test file stem", () => {
  render(
    <BaseRedReceipt
      baseRed={{
        ...sampleBaseRed,
        status: "inconclusive",
        base_exit_code: 2,
        test_files: ["tests/test_helper_mod.py"],
        reason: "Pytest collection failed on base_ref (exit 2).",
        error_excerpt: "ModuleNotFoundError: No module named 'helper_mod'",
      }}
    />,
  );
  const region = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(region.getByText("No concluyente")).toBeVisible();
  expect(region.getByText(/módulo ausente en la base/i)).toBeVisible();
});
