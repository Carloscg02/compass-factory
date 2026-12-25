# Tareas · 43

La primera versión (`41a1705` a `0f9687e`) recibió tres `REQUEST_CHANGES` y se sustituye por esta. Límite: tres auditorías por entrega.

## Entrega A

- [x] T1 · CA-10. Pausa ante una decisión mal explicada, en commit propio.
  - **Prueba Observada**: cinco casos en rojo antes del cambio y 18 pruebas en verde después. Commit `987617d`.
- [x] T2 · CA-1, CA-2. Términos estructurados, validación y huella.
  - **Prueba Observada**: `tests/test_order_contract.py` (CA-1, CA-2). Doce textos fuera de los campos cerrados no conceden nada.
- [x] T3 · CA-3, CA-4, CA-5. Borrador de Discovery, confirmación, concurrencia y repetición.
  - **Prueba Observada**: `tests/test_order_contract.py` y `tests/test_order_contract_channels.py`. Cuatro confirmaciones a la vez dejan una sola tarea.
- [x] T4 · CA-6, CA-7, CA-8. Ejecución frente a fusión, criterios, alcance y prohibiciones.
  - **Prueba Observada**: las mismas suites. Con la gobernanza real, un repo protegido espera aprobación aunque el contrato esté confirmado.
- [x] T5 · CA-9, CA-11, CA-12. Decisiones abiertas, contrato efectivo y cambios posteriores.
  - **Prueba Observada**: las mismas suites. La respuesta cambia `revision` y no el original.
- [x] T6 · CA-13. kband.
  - **Prueba Observada**: `LaunchSheet.test.tsx`, `backlog.test.tsx` y `order-contract.spec.ts` a 375 y 1280 px, claro y oscuro, sin desbordes ni errores de consola.
- [x] T7 · Suite completa, auditoría independiente y commit candidato.
  - **Prueba Observada**: `7b817bd`. 1338 pruebas de Python, 174 de Vitest y 145 de Playwright. APPROVED en la tercera auditoría, tras dos REQUEST_CHANGES.

## Entrega B

- [x] T8 · CA-14, CA-15. División que conserva criterios y restricciones.
  - **Prueba Observada**: `tests/test_order_split.py` (CA-14, CA-15). Siete divisiones que pierden o amplían algo no crean ninguna parte.
- [x] T9 · CA-16. Origen protegido y división atómica.
  - **Prueba Observada**: la misma suite (CA-16). Cuatro divisiones a la vez dejan dos partes, y un fallo a mitad no deja ninguna.
- [x] T10 · CA-17. Informe conjunto.
  - **Prueba Observada**: la misma suite (CA-17). El informe dice cuántas partes no tienen riesgo evaluado y si el coste está incompleto.
- [x] T11 · Suite completa, auditoría independiente y commit candidato.
  - **Prueba Observada**: `6212437`. 1382 pruebas de Python, 175 de Vitest y 147 de Playwright. APPROVED en la tercera auditoría, tras dos REQUEST_CHANGES.
