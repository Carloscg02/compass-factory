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
