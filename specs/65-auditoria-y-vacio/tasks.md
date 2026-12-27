# Tareas

- [x] CA-1 a CA-5 · Auditoría con filas sobrantes.
  - **Prueba Observada**: `tests/test_audit_tolerance.py`. Antes del cambio fallaban 36 de 38. El informe sintético con un MAJOR y seis filas ajenas llega al constructor en SDD y ODD con una sola auditoría.
- [x] CA-6 a CA-8 · Pruebas ausentes.
  - **Prueba Observada**: `tests/test_absent_evidence.py`. Antes, un flujo sin comandos se fusionaba solo. `test_low_risk_delivery_respects_auto_merge_policy` lo daba por bueno sin verificación y ahora ejecuta una comprobación real.
- [x] Primera auditoría de Codex, sobre 6807bdd: siete hallazgos en las specs 65 y 66, comprobados y corregidos con prueba en rojo previa. En esta: reintento de entrega con la auditoría desactivada, hallazgo anterior perdido al refutar, causa mal clasificada por palabras citadas y veredicto escrito en una fila sobrante.
- [x] Revisión por dos ejes, sobre c171563. Corregido: una prueba pedida que cita código parecido a un veredicto vuelve a cerrar su hallazgo.
- [x] Segunda auditoría de Codex, sobre bf31a54. Corregido con prueba en rojo previa: un recibo ya caducado en la puerta que revivía al sincronizar, credenciales cortadas antes de taparlas, un informe con sangría que perdía sus bloqueos y criterios de explore mostrados como históricos.
- [ ] Auditoría de Codex sobre estas últimas correcciones: sin solicitudes disponibles.

## Decisión conservada

Lo que otros fusionan mientras tanto no invalida la fusión automática si la auditoría cubre el candidato comprobado. La combinación se comprobará en 3.7.
