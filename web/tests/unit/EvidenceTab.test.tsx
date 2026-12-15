import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Outlet, Route, Routes } from "react-router";
import { expect, it } from "vitest";
import type { VerificationEvidence } from "@/api/types";
import { EvidenceTab } from "@/features/evidence/EvidenceTab";
import task from "../fixtures/api/task-completed.json";

const digest = "f1".repeat(32);
const image = {
  ...task.verification_evidence.artifacts[0],
  path: "móvil/entrada 1.png",
  sha256: digest,
  build_digest: "ab".repeat(32),
};
const receipt = {
  ...task.verification_evidence,
  candidate_digest: "cd".repeat(32),
  attempt: 2,
  artifacts: [image],
};
const imageUrl = "/api/tasks/task-completed-004/artifacts/m%C3%B3vil/entrada%201.png?v=";

function tab(verification: VerificationEvidence | null, stale = false) {
  const detail = { ...task, verification_evidence: verification, evidence_stale: stale };
  return (
    <MemoryRouter>
      <Routes>
        <Route element={<Outlet context={{ detail }} />}>
          <Route index element={<EvidenceTab />} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
}

it("only shows receipt media and replaces the open image when its bytes change", () => {
  const { rerender } = render(tab(receipt));
  expect(screen.queryByAltText("home-mobile.png")).toBeNull();
  expect(screen.getByText("Intento 2")).toBeVisible();
  expect(screen.getByText("Fuentes cdcdcdcdcdcd")).toBeVisible();
  expect(screen.getByText("Build abababababab")).toBeVisible();
  expect(screen.getByAltText(image.path)).toHaveAttribute("src", imageUrl + digest);
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  const viewer = within(screen.getByRole("dialog"));
  expect(viewer.getByAltText(image.path)).toHaveAttribute("src", imageUrl + digest);

  const changed = digest.slice(0, -1) + "0";
  rerender(tab({ ...receipt, artifacts: [{ ...image, sha256: changed }] }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByAltText(image.path)).toHaveAttribute("src", imageUrl + changed);
});

it.each(["task", "receipt"])("hides stale media and closes the viewer on a %s update", (scope) => {
  const { rerender } = render(tab(receipt));
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  expect(screen.getByRole("dialog")).toBeVisible();

  rerender(tab({ ...receipt, evidence_stale: scope === "receipt" }, scope === "task"));
  expect(screen.getByRole("alert")).toHaveTextContent("Evidencia desactualizada");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByAltText(image.path)).toBeNull();
  expect(screen.getByText("pytest")).toBeVisible();
});

it("identifies historical media without a digest in the preview and viewer", () => {
  render(tab(task.verification_evidence));
  const images = within(screen.getByRole("region", { name: "Capturas" }));
  expect(images.getByText("Histórico sin huella")).toBeVisible();
  expect(images.getByAltText("home-mobile.png")).toHaveAttribute(
    "src", "/api/tasks/task-completed-004/artifacts/home-mobile.png",
  );
  fireEvent.click(images.getByRole("button", { name: /Ampliar/ }));
  expect(within(screen.getByRole("dialog")).getByText("Histórico sin huella")).toBeVisible();
});

it.each(["failed checks", "diagnostic artifact"])("marks %s as diagnostic", (reason) => {
  render(tab({
    ...receipt,
    all_checks_passed: reason !== "failed checks",
    artifacts: [{ ...image, diagnostic: reason === "diagnostic artifact" }],
  }));
  expect(screen.getByText("Diagnóstico")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  expect(within(screen.getByRole("dialog")).getByText("Diagnóstico")).toBeVisible();
});

it("offers retry for broken thumbnails and the full image without falling back to unversioned bytes", () => {
  render(tab(receipt));
  fireEvent.error(screen.getByAltText(image.path));
  expect(screen.getByRole("alert")).toHaveTextContent("Archivo no disponible");
  fireEvent.click(screen.getByRole("button", { name: "Reintentar" }));
  expect(screen.getByAltText(image.path)).toHaveAttribute("src", imageUrl + digest);
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  const viewer = within(screen.getByRole("dialog"));
  fireEvent.error(viewer.getByAltText(image.path));
  fireEvent.click(viewer.getByRole("button", { name: "Reintentar" }));
  expect(viewer.getByAltText(image.path)).toHaveAttribute("src", imageUrl + digest);
});

it("uses the video digest on first load and retry and marks diagnostic videos", () => {
  const video = { ...image, path: "demo.mp4", kind: "video", mime_type: "video/mp4", diagnostic: true };
  render(tab({ ...receipt, artifacts: [video] }));
  const videos = within(screen.getByRole("region", { name: "Vídeos" }));
  const url = "/api/tasks/task-completed-004/artifacts/demo.mp4?v=" + digest;
  expect(videos.getByLabelText(video.path)).toHaveAttribute("src", url);
  expect(videos.getByText("Diagnóstico")).toBeVisible();
  fireEvent.error(videos.getByLabelText(video.path));
  fireEvent.click(videos.getByRole("button", { name: "Reintentar" }));
  expect(videos.getByLabelText(video.path)).toHaveAttribute("src", url);
});

it("closes the viewer when the stage changes even if the same bytes are reused", () => {
  const { rerender } = render(tab(receipt));
  fireEvent.click(screen.getByRole("button", { name: /Ampliar/ }));
  rerender(tab({ ...receipt, stage_id: "verify" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByText("Etapa verify")).toBeVisible();
});

it("clears the gallery when the task detail withdraws the receipt", () => {
  const { rerender } = render(tab(receipt));
  rerender(tab(null));
  expect(screen.queryByRole("region", { name: "Capturas" })).toBeNull();
  expect(screen.getByText("Esta tarea aún no tiene evidencias visuales")).toBeVisible();
});

it("surfaces an unobserved capture without claiming a failed technical check", () => {
  render(tab({ ...receipt, missing_captures: ["filtro-movil"] }));
  expect(screen.getByText(/Falta la captura/)).toHaveTextContent("filtro-movil");
  expect(screen.getByText("Superadas")).toBeVisible();
});

it("renders Base-Red in a separate section from ordinary verification checks", () => {
  render(
    tab({
      ...receipt,
      base_red: {
        mode: "shadow",
        status: "inconclusive",
        base_ref: "main",
        test_files: ["tests/test_shadow.py"],
        command: "pytest -q tests/test_shadow.py",
        base_exit_code: 124,
        candidate_passed: true,
        duration_sec: 5.0,
        reason: "Base-Red execution timed out.",
        error_excerpt: null,
      },
    }),
  );
  const ordinary = within(screen.getByRole("region", { name: "Recibo de verificación" }));
  expect(ordinary.getByText("Superadas")).toBeVisible();
  expect(ordinary.queryByText("No concluyente")).toBeNull();

  const baseRed = within(screen.getByRole("region", { name: "Base-Red" }));
  expect(baseRed.getByText("No concluyente")).toBeVisible();
  expect(baseRed.getByText("tests/test_shadow.py")).toBeVisible();
});

it("omits Base-Red section for historical receipts without base_red", () => {
  render(tab(receipt));
  expect(screen.queryByRole("region", { name: "Base-Red" })).toBeNull();
});
