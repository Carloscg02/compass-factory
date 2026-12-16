# Relevo de compass-factory

- 16 de diciembre de 2026 · **Spec 29 y soporte `extra_checks` completados** (`task-3e9ce8ec56`):
  - **Arreglo estructural de verificación (`extra_checks`)**: `VerificationCommands.extra_checks`, `CascadeConfigLoader` (`Frontend Unit` / `Frontend Static` desde [`architecture.md`](architecture.md)) y `SubprocessChecker`/`DockerChecker` ya ejecutan y registran las suites web (`Vitest`, `typecheck`, `lint`, `check:tokens`) en `VerificationEvidence.checks` en `sdd`, `compass-odd`, `odd` y `odd-no-rdd`.
  - **Aprobación y explicabilidad comprensibles en `kband`**: `approval_summary` determinista en `core/verification.py` + `GET /api/tasks/{id}`, tarjeta ejecutiva con capturas vigentes en `AttentionBlock.tsx`, diferenciación clara de riesgo/`tampering`/Base-Red en `EvidenceTab.tsx` y `BaseRedReceipt.tsx`, y explicación en lenguaje claro de fallos `FAILED` en `TaskRecoverySection.tsx` (`failureExplain.ts`).
- **Pre-requisitos Bloque 3 y Bloque 2 (Specs 24–28)** completados y desplegados en producción (`f9c6602`, `b6cb477`, `bf630bd`, `ded4056`, `0e3c5bb`, `1637326`, `3917506`).
- **Siguiente paso en [`backlog.md`](backlog.md)**: Bloque 3 (`phase-bloque-3-automerge-y-evals-prod`: `automerge-graduado-modo-sombra` y `telemetria-fabrica-y-etiquetado-movil`).
- La aceptación `queue-dependencies` de la Spec 22 sigue en `shadow` solo para `compass-factory`; `task-e5c1b3b7a6` se conserva intacta como referencia de solo lectura.
- [Codex en el VPS](modules/worktree-and-agent-runners.md#codex-en-el-vps) (Specs 18–20) y [CI/CD en producción](../../deploy/README.md) operativos.
