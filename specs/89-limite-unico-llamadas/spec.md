# Spec 89 · Un único límite de llamadas por tarea

## Problema

Hoy se superponen un tope por tarea, un tope mensual, una reserva de experimentos y un
número de correcciones. Al agotarse, la tarea falla, la web ofrece reintentos que volverán a
fallar y ampliar exige la consola del servidor.

## Requisitos

- **Un solo límite, por tarea** (`S1` / CA-1): 10 llamadas por defecto y configurable desde los
  ajustes de la fábrica en la web. Desaparecen el límite mensual y la bolsa de experimentos de
  la web, la consola y los mensajes. Discovery registra sus llamadas sin descontar las de la tarea.
- **Pausa al agotar** (`S2` / CA-2): la tarea queda en `FAILED` recuperable sin lanzar otro agente,
  conserva su trabajo y el Hilo muestra usadas y restantes.
- **Continuar en un paso** (`S3` / CA-3): desde la web amplía y reanuda desde la etapa pendiente
  conservando los modelos de la tarea. Repetir no amplía dos veces. Solo una persona (no agentes
  ni bots) puede ampliar.
- **Pausa de revisión unificada** (`S4` / CA-4): el freno por rechazos repetidos usa la misma
  pantalla sin pedir un número. Continuar autoriza una corrección más y añade las llamadas que
  falten; nunca falla al momento por falta de llamadas.
- **Compatibilidad** (`S5` / CA-5): una configuración con `max_month_calls`, `experiment_calls`
  y `experiment` sigue cargando con esos campos ignorados para las tareas. Las tareas y registros
  anteriores se leen y se pueden continuar.
- **Reserva y chat** (`S0`): cada llamada se reserva antes de hacerse y las inciertas siguen
  contando. El chat mantiene su comportamiento actual. Se reutilizan los estados de tarea y el Hilo.
  Comprobar la pantalla en móvil de 375 px. Actualizar `call-budget.md` y `review-breaker.md`.

## Criterios de Aceptación

- **CA-1** [new-seam-test]: El único límite es el de llamadas por tarea, 10 por defecto y configurable desde los ajustes de la web. No hay límite mensual ni bolsa de experimentos, y Discovery no descuenta de la tarea.
- **CA-2** [new-seam-test]: Al agotar las llamadas, la tarea queda en pausa sin iniciar otro agente, conserva su trabajo y muestra las usadas y lo que falta.
- **CA-3** [new-seam-test]: Continuar desde la web amplía y reanuda en un solo paso desde la etapa pendiente. Repetir la petición no amplía dos veces y un agente o bot no puede hacerlo.
- **CA-4** [new-seam-test]: La pausa por rechazos repetidos usa la misma pantalla, sin pedir un número, y continuar nunca falla al momento por falta de llamadas.
- **CA-5** [new-seam-test]: Una configuración con los campos antiguos sigue cargando y las tareas anteriores se pueden leer y continuar.

## Registro de Cobertura Pendiente

- **Chat regression guard**: `tests/test_chat_budget.py` (existing-test) must remain green after removing monthly/experiment task caps so chat keeps its current behavior.
- **UI seam tests**: Add unit/Playwright checks in `web/tests/unit/TaskRetry.test.tsx`, `web/tests/e2e/call-budget.spec.ts`, and `web/tests/e2e/review-pause.spec.ts` covering the unified pause screen, absence of monthly/experiment labels and correction-count selector, and 375 px viewport. No `manual-only` criteria required.
