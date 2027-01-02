# Spec 94 · Evidencia visual contractual · Parte B

## Necesidad y alcance

En `c63396c`, Verify selecciona vistas a partir del título y el resumen del Builder antes de leer los criterios. Además cuenta PNG antes de asignar el diagnóstico final. Quien revisa una entrega necesita saber qué vista se pidió, qué captura corresponde a la versión verificada y qué queda por inspeccionar, incluso tras liberar espacio.

Trabajo exclusivamente local sobre contrato, Verify, recibo, riesgo, poda, detalle HTTP y Evidencias de la PWA. Las costuras son la lectura y protección del contrato, la ejecución con configuración local, el recibo JSON, la decisión de entrega, la consulta de tarea, el almacén de artefactos y la vista en Playwright.

## Criterios de aceptación

- CA-1 · new-seam-test · El contrato cerrado conserva `VERSION = 2` y rechaza campos extra. Para `prueba: visual-check`, `objetivo` llega a `AcceptanceCriterion.target` y admite `capture:<slug>` o `capture:<slug-a>,capture:<slug-b>` con cada slug ajustado a `^[a-z0-9][a-z0-9-]{0,63}$`. Vacío, prosa, `[capture:<slug>]`, comandos y rutas `.spec.ts` históricos siguen admitidos sin incidencia ni inferencia por nombre o ruta.
- CA-2 · new-seam-test · Una declaración explícita malformada genera una incidencia determinista identificada por criterio, tanto en contrato como en planificación. Probar `capture:`, `capture:../x`, mayúsculas, guion inicial, subrayado, 65 caracteres y lista parcialmente inválida. Ningún token inválido alcanza `COMPASS_EVIDENCE_LABELS`. Los límites de 1 y 64 caracteres válidos pasan.
- CA-3 · new-seam-test · Si el plan omite, degrada a `manual-only` o sustituye un visual esencial, o pierde una de sus vistas pactadas, `protect_criteria` restaura el compromiso y deja incidencia. Discovery, contexto de invariantes y Builder explican el objetivo canónico y la compatibilidad con etiquetas entre corchetes. El recorrido consume cero llamadas LLM adicionales.
- CA-4 · new-seam-test · Verify exporta como máximo dos slugs distintos en orden de primera aparición, primero los objetivos visuales del contrato efectivo del comando, luego las etiquetas válidas del título y finalmente las del último Builder exitoso. Ignora otros vehículos, pasos fallidos y resúmenes más antiguos. La limpieza del resumen reconoce la misma gramática estricta que la extracción y conserva etiquetas inválidas.
- CA-5 · new-seam-test · El recibo solo acredita PNG seleccionados del intento y etapa actuales con huella de build verificada y diagnóstico final falso. Un comando fallido deja todas las vistas pedidas en `missing_captures` aunque existan PNG. Un diagnóstico previo, un medio ajeno, un vídeo o una captura de otro intento jamás cubren una vista.
- CA-6 · new-seam-test · `VerificationEvidence.captured_labels: tuple[str, ...] = ()` y `missing_captures` sobreviven al ciclo JSON en orden de selección, sin duplicados ni intersección. Un recibo histórico como `task-5a99005c99` sin el nuevo campo se lee con tupla vacía y conserva el tratamiento histórico o pendiente.
- CA-7 · new-seam-test · La proyección de cada visual sigue la tabla inferior, incluida la ausencia parcial y la compatibilidad con artefactos anteriores. Ningún PNG produce `pass`. El detalle HTTP coloca `captured` antes de `pass` y solo expone huella vinculada cuando corresponde. Los resultados de tests e invariantes se conservan.
- CA-8 · new-seam-test · Con cualquier visual esencial, incluso sin objetivo o con todas las capturas, `criteria:essential-visual-check` impone `requires_human_approval=True` y `auto_merge_allowed=False`. Con checks verdes y vigentes se añade `evidence:missing-capture` si falta una vista contractual esencial. Ambas reglas se explican en la PR. Una petición solo opcional, de título o de resumen no genera por sí misma esas reglas. Se conservan nivel de riesgo y demás vetos.
- CA-9 · new-seam-test · Con `auto_prune_on_complete=True`, COMPLETED y CANCELLED eliminan imágenes y vídeos, conservan `diff.patch`, las etiquetas y la proyección vigente tras recargar. Un error de poda no impide cancelar, notificar ni propagar la cancelación. Con el valor predeterminado `False` no hay poda automática.
- CA-10 · new-seam-test · FAILED conserva los medios diagnósticos aun con la opción activa, permite FAILED → QUEUED y respeta la retención y protecciones de `factory prune` para fallos recuperables.
- CA-11 · new-seam-test · Evidencias distingue «Captura acreditada · revisión visual pendiente» con tono `attention` o `idle` de «Superado», identifica las vistas ausentes y conserva las guardas `outdated`, `historicalNoDigest` y `unknownValidity`. Un intento o candidato discordante tampoco muestra acreditación vigente. Tras la poda no hay enlace a un fichero inexistente.
- CA-12 · visual-check · Objetivo `capture:evidencia-visual`. En móvil 375×812, tras abrir Evidencias de la tarea sintética y desplegar el criterio incompleto, se leen la acreditación pendiente y el slug ausente sin cortes, solapamiento ni señal de aprobado en la fila visual.
- CA-13 · visual-check · Objetivo `capture:evidencia-visual`. En escritorio 1280×800, la misma acción deja visibles ambas filas con su texto asociado a la vista correcta, sin confundir la captura acreditada con una aprobación ni tapar la ausencia.
- CA-14 · existing-test · Siguen pasando la barrera hexagonal TID251 y las pruebas de integridad del candidato y del almacén, incluidos rechazo de symlinks, apertura segura y validación del sidecar `.sha256`.

## Estados del recibo

Aplicar en orden a criterios visuales identificables sin ambigüedad. Mantener las defensas generales ante duplicados y huellas incoherentes.

| Condición | state | linked | Significado |
|---|---|---|---|
| Sin objetivo contractual válido, incluido objetivo histórico libre | pending | false | Sin vínculo exigible |
| Con objetivo y recibo sin vigencia | expired | false | Intento, huella o versión sin vigencia |
| Vigente y todas las vistas acreditadas | captured | true | Captura acreditada · revisión visual pendiente |
| Vigente y falta al menos una vista | absent | false | `detail` enumera solo los slugs ausentes en orden contractual |

La acreditación se obtiene de las etiquetas persistidas o de PNG no diagnósticos del mismo recibo con `build_digest` y `all_checks_passed`. Un nombre en disco por sí solo no acredita nada. El límite de selección de dos vistas por ejecución nunca reduce las exigencias de un criterio.

## Límites

Sin Docker, VPS, despliegue, push a master ni cambios en `docker/Dockerfile.*`, `scripts/release.py`, `scripts/promote.py`, `scripts/check_factory_verify.sh`, `deploy/*` o `/opt/kband-delivery`. Spec 96 cubre por separado la opción 2 para `compass-harness@<SHA>`, capa fina `FROM compass-factory-verify-base`, sin bind-mounts de venv y con actualizaciones explícitas en `/opt/kband-delivery/release.py`. Sin automatizar el juicio visual ni modificar Harness.

## Registro de Cobertura Pendiente

CA-12 y CA-13 requieren inspección real de dos imágenes de esta versión y presentación en la entrega. El DOM y la existencia del PNG son insuficientes. Sin acceso visual quedan pendientes. Los demás CA tienen cobertura automatizada prevista. Ningún criterio `manual-only`. La revisión humana de cada entrega con visual esencial sigue siendo obligatoria.
