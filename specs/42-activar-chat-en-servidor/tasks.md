# Tareas · Spec 42

- [x] T1 · CA-1 a CA-5. Guion, unidades y ensayo.
  - **Prueba Observada**: `test_chat_deploy.py` en verde con los dos servicios reales. El ensayo encontró que `on` no volvía a arrancar el chat después de `off`; corregido. `systemd-analyze verify` sin avisos y `bwrap` operativo bajo `ProtectHome`, `ProtectSystem` y `NoNewPrivileges`.
- [x] T2 · Auditoría independiente.
  - **Prueba Observada**: tres rondas. Dos REQUEST_CHANGES (4 y 2 MAJOR), corregidos con prueba, y APPROVED en la tercera con 1 MINOR y 2 NIT, corregidos después y no revisados por el auditor. Roturas a propósito: 26 de 27 detectadas; la restante es equivalente.
- [ ] T3 · CA-6. Activación en el servidor y prueba en iPhone, con permiso del operador.
