import { render, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import type { AcceptanceEvidence } from "@/api/types";
import { AcceptanceReceipt } from "@/features/evidence/AcceptanceReceipt";

const enforceReceipt: AcceptanceEvidence = {
  mode: "enforce",
  status: "error",
  fingerprint: "f1".repeat(32),
  candidate: "",
  results: [],
};

it("reports an enforce error even when no scenarios could run", () => {
  render(<AcceptanceReceipt acceptance={enforceReceipt} />);
  const receipt = within(screen.getByRole("region", { name: "Aceptación funcional" }));
  expect(receipt.getByText("Modo obligatorio")).toBeVisible();
  expect(receipt.getByText("Error de ejecución")).toBeVisible();
  expect(receipt.getByText("Este recibo no contiene resultados por escenario.")).toBeVisible();
});

it.each([
  ["Observed stdout did not match the expected output.", "La salida observada difiere de la esperada."],
  ["Candidate changed while evaluating.", "El candidato cambió durante la evaluación."],
  ["New reason from the API.", "New reason from the API."],
])("renders the reason %s with a translation when available", (reason, expected) => {
  render(
    <AcceptanceReceipt
      acceptance={{
        ...enforceReceipt,
        results: [
          {
            id: "dependency-available",
            criterion: "La dependencia está disponible.",
            status: "error",
            duration_sec: 1.25,
            reason,
          },
        ],
      }}
    />,
  );
  expect(screen.getByText(expected)).toBeVisible();
});
