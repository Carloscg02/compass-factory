# Tareas · 44

- [x] T1 · CA-1. Registro del candidato y diferencia entre revisiones.
  - **Prueba Observada**: `tests/test_incremental_review.py` compara archivos nuevos, cambiados y borrados sin tocar el índice ni la rama. Una prueba que fallaba a veces descubrió que se perdía un cambio del mismo tamaño hecho en el mismo instante que el índice. Se reprodujo de forma fija y se corrigió.
- [x] T2 · CA-2 y CA-3. Elección entre revisión completa y por cambio.
  - **Prueba Observada**: veinte motivos distintos llevan a la revisión completa. Una corrección local presenta solo su diff, los archivos que la usan y los hallazgos pendientes.
- [x] T3 · CA-4 y CA-5. Auditoría del candidato final.
  - **Prueba Observada**: un alto riesgo corregido paga dos auditorías y ninguna más. Un archivo cambiado al consolidar, o un conflicto resuelto al entregar, repite checks y auditoría una vez antes de publicar. Si el candidato cambia en cada entrega, se detiene. Un conflicto resuelto al aprobar rechaza la petición y vuelve a la auditoría. Mover la referencia remota no esconde un cambio. Perder un cambio auditado, al borrar, revertir o resolver un conflicto, tampoco.
- [x] T4 · CA-6. Sin saldo para la auditoría final.
  - **Prueba Observada**: la tarea se detiene en la auditoría y termina tras ampliar el saldo.
- [x] T5 · CA-7. Caso del banco.
  - **Prueba Observada**: dos correcciones locales presentan 4 de 480 líneas al Auditor. El flujo anterior presentaba las 480. El archivo que combina ambos cambios entra en la revisión.
- [x] T6 · CA-8. Corrección de un check interrumpida.
  - **Prueba Observada**: al reanudar tras la cuota, el Builder vuelve a recibir el fallo.
- [ ] T7 · Auditoría independiente y consolidación.
  - Primera ronda: `REQUEST_CHANGES` con uno crítico, uno alto y dos medios. Corregidos con pruebas que fallaban antes.
  - Segunda ronda: los cuatro confirmados como resueltos. `REQUEST_CHANGES` por uno medio (una auditoría de más cuando otros fusionan dos veces el mismo archivo ajeno). Corregido igual, junto con uno bajo (código que entra por un conflicto en un cambio de solo documentos).
  - Tercera ronda, sobre `0857e48`: `REQUEST_CHANGES` por uno medio que introdujo la corrección anterior. Si el agente fusionaba la rama principal por su cuenta, la sincronización no anotaba nada y `_main_base` devolvía una revisión antigua. Un archivo protegido devuelto a su valor anterior no contaba como de la tarea. Ahora `_sync_before_push` anota también lo que el candidato ya contenía. Con prueba que fallaba antes.
    - Bajo, sin corregir: si el Builder fusiona la rama principal antes de la primera sincronización, un archivo ajeno puede pagar una auditoría de más.
    - Bajo, sin volver a probar: dos aprobaciones casi simultáneas por canales distintos pueden dejar en cola una tarea ya publicada.
