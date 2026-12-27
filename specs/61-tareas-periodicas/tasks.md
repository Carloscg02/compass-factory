# Tareas · Spec 61

- [x] T1 · Calendario y guardado (CA-1, CA-3, CA-8, CA-9)
  - **Prueba Observada**: `pytest tests/test_chat_schedule.py` → 38 pasan, con cambios de hora, zonas, pausa y migración de una base anterior.
- [x] T2 · Ejecución a su hora (CA-2, CA-4, CA-5, CA-6, CA-7)
  - **Prueba Observada**: los mismos 38, con kband y el servicio reales y un agente simulado.
- [x] T3 · Pantalla (CA-1, CA-8, CA-9, CA-10, CA-11)
  - **Prueba Observada**: `vitest run` → 293 pasan. `playwright test` → 205 pasan y una se salta; de ellas, 4 nuevas a 375 y 1280 px, en claro y oscuro, con todo apagado cuando le toca.
- [x] T4 · Regresión y ensayo real (CA-12)
  - **Prueba Observada**: suite de Python → 1.875 pasan; `ruff`, `tsc`, `eslint` y `check:tokens` limpios; 35 roturas a propósito, todas detectadas. opencode real en la jaula, con un modelo gratuito: 4 ensayos seguidos se lanzaron solos a su hora, buscaron en la web y contestaron en 10-16 s. Antes, en otros 2, la respuesta programada no llegó: uno terminó en `silent` y el otro se cortó sin esperar bastante. No se ha encontrado la causa.
- [x] T5 · Correcciones de la primera auditoría (`REQUEST_CHANGES`: 1 medio, 5 menores) (CA-2, CA-7, CA-9)
  - **Prueba Observada**: `pytest tests/test_chat_schedule.py tests/test_chat_schedule_sender.py` → 45 pasan, con casos nuevos: un fallo cualquiera no frena a las demás, el reloj que retrocede, el cambio de texto con la hora ya vencida y el hilo al que un servicio anterior dejó cambiar código. 45 roturas a propósito, todas detectadas. La prueba de navegador inestable: 20 de 20. Una prueba de la spec 50 reiniciaba antes de que el agente recibiera el mensaje; ahora espera a que conteste.
- [x] T6 · Segunda auditoría
  - **Prueba Observada**: `VERDICT: APPROVED` en `3eaaf2c`, sin hallazgos nuevos. En ese commit: 1.882 pruebas de Python, 293 de web y 205 de navegador (una se salta) pasan.
- [x] T7 · Entrega: primero el servicio de chat y después `master`, pedida por el operador el 27-12-2026
  - **Prueba Observada**: `6ab95f3` en los dos, CI correcta y servicios activos; kband pregunta cada 30 s qué toca. Con el código instalado, en una carpeta temporal del VPS y sin cuenta, opencode hizo una tarea a su hora y buscó en la web.
- [ ] T8 · Una tarea creada desde la app con la cuenta de la persona, y su aviso en el móvil (`manual-only`)
- [ ] T9 · Correcciones tras la primera tarea del operador en su iPhone (CA-13, CA-14)
  - Falló lo siguiente: la primera respuesta no sabía que la tarea ya estaba programada; a su hora el agente pasó 120 s callado y se cortó; y la franja «Recargar» salía sin versión nueva.
  - Sin causa probada para el silencio. No se reprodujo en 79 turnos con un modelo simulado y opencode real, y el registro del puente no muestra datos retenidos. Se responde con más espera (300 s) y un segundo intento.
