# Tareas

- [x] CA-1 a CA-5 · Auditoría con filas sobrantes.
  - **Prueba Observada**: `tests/test_audit_tolerance.py`. Antes del cambio fallaban 36 de 38. El informe sintético con un MAJOR y seis filas ajenas llega al constructor en SDD y ODD con una sola auditoría.
- [x] CA-6 a CA-8 · Pruebas ausentes.
  - **Prueba Observada**: `tests/test_absent_evidence.py`. Antes, un flujo sin comandos se fusionaba solo. `test_low_risk_delivery_respects_auto_merge_policy` lo daba por bueno sin verificación y ahora ejecuta una comprobación real.
- [ ] Auditoría independiente del conjunto.

## Decisión conservada

Lo que otros fusionan mientras tanto no invalida la fusión automática si la auditoría cubre el candidato comprobado. La combinación se comprobará en 3.7.
