# Coordinación entre `compass-harness` y `compass-factory`

Mapa corto de los tres planos en que se coordinan ambos repositorios (principios en [pirámide de Lauren Tan](../ejecucion-bloques-3-4.md#preparación-y-aprendizaje-sin-nuevas-fases)). Cada plano enlaza a su módulo detallado para evitar reglas duplicadas.

## Los tres planos de sincronización

| Plano | Qué gobierna | Dónde vive | Qué cambia solo y qué exige acción |
|---|---|---|---|
| **1. Reglas del repo** | `AGENTS.md`, `.compass/skills/*/SKILL.md` y huellas `managed_file_hashes` en `.compass/config.json` | `compass-harness` (`Spec 12`) → cada repo consumidor (`Spec 93`) | `compass check` detecta deriva (`TEMPLATE_OUTDATED`, `TEMPLATE_CUSTOMIZED`, `TEMPLATE_TRACKING_MISSING`) sin bloquear ni sobrescribir ajustes locales. Actualizar requiere ejecutar `compass update --preview` / `--apply`. |
| **2. Evidencia y verificación** | Vocabulario cerrado (`visual-check`), objetivo `capture:<slug>`, DOM vs. píxeles, capturas locales vs. Factory y poda de medios | Contrato compartido (`Specs 12, 93, 94`) | En local: `npm --prefix web run visual:capture` limpia y escribe `web/test-results/visual/` (fuera de Git, sin `COMPASS_ARTIFACTS_DIR`). En Factory: el contrato fija etiquetas, `criterion_evidence` acredita sin aprobar estética (`captured` vs. `pass`), `risk_gate` veta `auto_merge` si es esencial o falta captura, y `auto_prune_on_complete: true` borra medios en `COMPLETED`/`CANCELLED`. |
| **3. CLI en `verify` (VPS)** | Versión exacta de `compass-harness` dentro de `compass-factory-verify` | `docker/compass-harness.json`, `docker/Dockerfile.verify-harness`, `scripts/verify_image.py`, `scripts/release.py` (`Spec 97`) | La entrega automática solo reconstruye la capa fina si cambia el SHA fijado, el ID de la base o la receta (idempotente, validación `--network none`). Activar el mecanismo y actualizar la base de Chromium o `/opt/kband-delivery/release.py` siguen siendo pasos manuales autorizados. |

## Dónde profundizar

- **Preparación antes de delegar y comprobaciones declaradas**: [project-preparation.md](project-preparation.md).
- **Feedback temprano mientras el agente edita (`Ruff`, `TID251`)**: [early-feedback.md](early-feedback.md).
- **Criterios verificables, `capture:<slug>` y paso del plan a Verify**: [criteria-contract.md](criteria-contract.md).
- **Capturas multimedia, `COMPASS_ARTIFACTS_DIR`, retención y poda**: [multimedia-evidence-and-artifact-store.md](multimedia-evidence-and-artifact-store.md).
- **Imagen Docker de verificación aislada**: [isolated-docker-verify.md](isolated-docker-verify.md).
- **Despliegue y activación manual en VPS**: [deploy/README.md](../../../deploy/README.md).
- **Evaluación de `auto_merge`, recibos y `evidence_gap`**: [verification-harness-and-evidence-loop.md](verification-harness-and-evidence-loop.md).

## Regla de mantenimiento

- Actualizar `compass-harness` no modifica automáticamente repositorios consumidores ni la imagen Docker de la VPS: cada salto ocurre por una decisión explícita (`compass update` para reglas, cambio de SHA fijado en `docker/compass-harness.json` para la imagen de `verify`, y cambio de código/PR en `compass-factory` para el motor).
- Los pantallazos son efímeros: no se versionan en Git; en local se sobrescriben en cada ejecución y en la VPS se limpian al cerrar/cancelar con `auto_prune_on_complete: true` (y el resto mediante `factory prune`).
