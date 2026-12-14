# Tareas y pruebas de la entrega visual

- [x] CA1 · Captura selectiva con backend real y build limpio.
  - **Prueba Observada**: `npm --prefix web run test:e2e -- smoke-real.spec.ts` pasó en móvil y escritorio. Las tareas de importar y exportar muestran resultados y criterios distintos en Chromium sobre SQLite y HTTP reales. Cambiar el encabezado conservó la prueba. El fichero testigo dejado en el paquete anterior desapareció al recompilar.
- [x] CA2 y CA4 · Vinculación e invalidación en el worker.
  - **Prueba Observada**: `test_worker_binds_only_selected_captures_and_invalidates_on_feedback` detectó que el feedback contaba como intento. Tras corregirlo observó 1 y 2, una captura pendiente y la invalidación al interrumpir. `test_worker_marks_source_mutation_during_checks_even_after_prune` y `tests/test_acceptance_delivery.py` cubren poda, consolidación y sincronización. Una prueba adicional detectó una identidad inconsistente para enlaces simbólicos. Ambas rutas de cálculo ya coinciden en este repositorio.
- [x] CA3 · Lectura verificada en la API.
  - **Prueba Observada**: `test_receipt_binds_exact_bytes_version_attempt_and_live_candidate` obtuvo 200, 206 y 304 con el contenido válido. Una sustitución del mismo tamaño devolvió 409 también con Range e If-None-Match. Se rechazó el medio ajeno al recibo.
- [x] CA5 · Galería y visor versionados.
  - **Prueba Observada**: 66 pruebas de Vitest y 73 de Playwright superadas, una omitida por diseño en móvil. Carga, vacío, fallo con reintento, contenido y evidencia desactualizada comprobados. ARIA con título, secciones y acciones en 375 × 812 y 1280 × 800, sin desbordamiento horizontal ni errores de ejecución inesperados. TypeScript, ESLint, tokens, build y ambos escenarios del piloto estático pasaron.
- [x] CA1–CA5 · Ensayo con worker aislado y control negativo.
  - **Prueba Observada**: el 14 de diciembre de 2026 se ejecutó el [recorrido completo](#ensayo-en-el-vps). La galería recibió la misma segunda versión en dos sesiones y ocultó los medios al reponer el primer PNG.

## Ensayo en el VPS

Se usó un repositorio desechable sin remoto, una base SQLite separada y un `FactoryWorker.run_once` de la rama. El perfil de ensayo ejecuta `verify` con `require_approval` y un gate posterior. La pausa permite inspeccionar y devolver la tarea sin gastar turnos de agentes ni entregar una PR desde el laboratorio. El DockerChecker rootless ejecutó Chromium sin red. En una pasada se probó el comando E2E completo del proyecto (182 s). Para la comparación final se usó solo `smoke-real.spec.ts --project=mobile --workers=1` (31 y 32 s).

1. Encolar una tarea con `[capture:recibo-movil]` y aceptación externa desactivada. Abrir la galería servida por `factory serve` sobre el estado del worker. Comparar el SHA-256 de la respuesta de Chromium con el archivo recogido y el recibo.
2. En la copia temporal, cambiar el texto «Aceptación funcional» por «Validación funcional» sin tocar el criterio. Dejar el build previo y un fichero testigo. Devolver la misma tarea a `verify` mediante `feedback_task` y ejecutar el worker otra vez.
3. Recargar el navegador original y autenticar una segunda sesión. Verificar los bytes, la URL, el ETag y la decodificación de la imagen. Pedir la URL anterior. Reponer el primer PNG en disco manteniendo el segundo recibo. Comprobar HTTP 409, aviso de desactualización y ausencia de imagen.

| Intento | Fuentes | Build de prueba | PNG recibido | Tamaño |
| --- | --- | --- | --- | --- |
| 1 | `e9e0ae44c80c` | `e83d82f771d2` | `9c139888605f` | 119 952 B |
| 2 | `83961bb7f7a1` | `d1cd6b5ebe09` | `aadd607c9156` | 120 332 B |

Se muestran prefijos de huella de las copias del ensayo. La comparación usa los 64 caracteres. La imagen muestra la vista del recibo de una tarea de ejemplo. El ensayo ejercita el canal desde el worker hasta la galería. La capacidad del modelo para elegir la mejor vista en una petición libre queda por medir.
