# Spec 93 · Evidencia visual local en kband · Parte A

## Necesidad y alcance

En la base `98f8115`, `captureMobileEvidence` termina sin imagen fuera de Factory. Una vista puede superar Agent Eyes sin que nadie vea su composición. Quien trabaja en portátil o VPS con T3 + Harness necesita pedir una escena sintética, inspeccionarla y mostrarla antes de la siguiente ejecución. Este incremento adopta las instrucciones de la Spec 12 de compass-harness y proporciona el comando local en kband.

Las costuras públicas son el paquete instalado de Harness, el comando npm, los puntos de captura de Playwright y el staging existente de Factory.

## Criterios de aceptación

- CA-1 · manual-only · El diff contra el paquete de Spec 12 renderizado para este proyecto acredita la actualización de `AGENTS.md`, `sdd-workflow`, `ui-design` y, si cambian, `project-architect` y `mentor-guide`. Se conservan ajustes locales y configuración previa. `managed_file_hashes` registra el SHA-256 de los renders instalados o idénticos del router y los cinco SKILL.md, incluido `tdd`. Ninguna divergencia omitida se adopta. Los cinco enlaces de `.agents/skills/` apuntan a `../../.compass/skills/<nombre>` y resuelven.
- CA-2 · manual-only · Las reglas instaladas exigen `visual-check` para todo cambio visible, incluidos FTD, SDD y ODD en portátil, VPS con T3 + Harness y Factory. Exigen capturar, inspeccionar y mostrar 1–2 imágenes reales del estado afectado, separar tokens y DOM de píxeles en la Prueba Observada e indicar vista, viewport, acción y resultado. Sin acceso visual queda pendiente. El §5.3 de ui-design exige un único directorio temporal ignorado y limpio por ejecución, sin historial. La captura local sigue disponible sin staging y con Factory se entregan allí las imágenes sin datos privados. Recomiendan `capture:<slug>` o `capture:<slug-a>,capture:<slug-b>` con slugs `[a-z0-9][a-z0-9-]{0,63}`, admiten objetivos anteriores sin inferir etiquetas de rutas y reservan el antes/después para refactors de UX bajo demanda con igual escena y viewport y destinos temporales separados.
- CA-3 · new-seam-test · Sin `COMPASS_ARTIFACTS_DIR` ni `COMPASS_EVIDENCE_LABELS`, `npm --prefix web run visual:capture` permite seleccionar una spec, etiqueta(s) y proyecto(s). Guarda únicamente las combinaciones solicitadas de escenas sintéticas, sin datos reales ni credenciales. No activa staging, sidecars ni informes JSON de criterios de Playwright o Vitest.
- CA-4 · new-seam-test · Cada invocación local limpia automáticamente al inicio la única carpeta de capturas `web/test-results/visual/`, ignorada por Git. Al repetir con otra selección o con una etiqueta ausente desaparece todo PNG anterior. No hay historial, subcarpetas por tarea ni borrado entre workers de la misma ejecución.
- CA-5 · new-seam-test · Una etiqueta en ambos proyectos genera dos PNG distintos del viewport, `mobile` de 375×812 píxeles CSS con `scale: 'css'` pese al DPR 3 y `desktop` de 1280×800. Se puede seleccionar cada proyecto por separado o dos etiquetas en uno.
- CA-6 · new-seam-test · Si la petición no produce ningún PNG válido de esta ejecución, el comando identifica la ausencia y termina con código distinto de cero aunque Playwright pase. Un archivo vacío, corrupto o anterior no acredita la captura. Un fallo de Playwright mantiene el fallo del comando aunque exista imagen.
- CA-7 · new-seam-test · Con Factory, `captureMobileEvidence(page, label)` conserva filtro móvil, primeras dos etiquetas válidas distintas de `COMPASS_EVIDENCE_LABELS`, PNG en `COMPASS_ARTIFACTS_DIR`, sidecar `<label>.png.sha256` con digest del build y reintentos. Si `buildDigest()` difiere del valor inicial falla antes de publicar el par. Los reporteros existentes siguen disponibles.
- CA-8 · existing-test · Con y sin captura, `expectHealthyView` registra `ariaSnapshot` y exige independientemente un único h1, `scrollWidth <= clientWidth` y cero errores del guard de consola. La captura no sustituye ninguna aserción.
- CA-9 · visual-check · Objetivo `capture:order-contract-ready-light`. Tras abrir «Lanzar a fábrica» en la escena sintética de contrato completo, las dos imágenes mostradas permiten leer «Listo para lanzar» en el diálogo de contrato en móvil y escritorio. Registrar por separado lo visto y las comprobaciones semánticas.

## Límites

Quedan para Parte B los cambios de Factory en `src/compass_factory/core/*` (orchestrator, contract, criteria, criterion_evidence, verification, risk_gate y discovery) y de PWA, incluido `web/src/features/evidence/EvidenceTab.tsx`. Mantener `web/playwright.config.ts` salvo necesidad estricta de escala o proyecto local compatible. Sin snapshots dorados, diff de píxeles, antes/después automático, cambios en Harness, despliegue, operaciones en master ni acceso a VPS.

## Registro de Cobertura Pendiente

CA-1 y CA-2 requieren cotejo manual con la salida externa de Spec 12 y revisión de posibles personalizaciones. El chequeo offline por sí solo no acredita la equivalencia de las instrucciones. CA-9 exige inspección humana o de un agente con acceso a las imágenes. CA-3 a CA-8 tienen cobertura automatizada prevista. No se modifica la interfaz de producto ni se certifica una ejecución remota.
