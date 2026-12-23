# Tareas
- [x] T1 · CA-1, CA-2. Persistencia, lectura y migración repetible.
  - **Prueba Observada**: 13 pruebas de SQLite, migración y entrega superadas. Lectura de base anterior sin inicializar y eventos duplicados con campos nulos.
- [x] T2 · CA-3, CA-4. Consumo por intento y causas.
  - **Prueba Observada**: 5 pruebas de test_delivery_usage.py superadas con causas entre etapas y coste desconocido, cero y suscripción.
- [x] T3 · CA-1 a CA-5. Entrega, cohortes, CLI y rescate.
  - **Prueba Observada**: 25 pruebas de delivery y acceptance_report superadas. El primer ciclo mostró tres fallos de CLI. El segundo detectó dos fallos en históricos y aprobación intermedia antes de corregirlos.
- [x] T4 · Auditoría, contraste en copia y relevo.
  - **Prueba Observada**: 814 pruebas Python superadas con un aviso de deprecación de Starlette, 28 pruebas dirigidas, Ruff y compass check correctos. Auditoría independiente APPROVED tras corregir git_sync, trazabilidad de autonomía y ceros sin acreditar. Migración doble de 27 tareas y dos importaciones de 45 fichas, una actualización y luego ninguna, cero conflictos. Ver plan.md.
