# Tareas · Spec 42

- [x] T1 · CA-1 a CA-5. Guion, unidades y ensayo.
  - **Prueba Observada**: `test_chat_deploy.py` en verde con los dos servicios reales. El ensayo encontró que `on` no volvía a arrancar el chat después de `off`; corregido. `systemd-analyze verify` sin avisos y `bwrap` operativo bajo `ProtectHome`, `ProtectSystem` y `NoNewPrivileges`.
- [x] T2 · Auditoría independiente.
  - **Prueba Observada**: tres rondas. Dos REQUEST_CHANGES (4 y 2 MAJOR), corregidos con prueba, y APPROVED en la tercera con 1 MINOR y 2 NIT, corregidos después y no revisados por el auditor. Roturas a propósito: 26 de 27 detectadas; la restante es equivalente.
- [x] T3 · Activación en el servidor, con permiso del operador.
  - **Prueba Observada**: 24 de diciembre de 2026, commit `4f78067`. Instalado en 14 s y encendido en 14 s, sin reiniciar worker, Telegram ni contenedores. Tres preguntas reales (18, 8 y 31 s) con 501 MB como máximo en las dos primeras. Escribir y ejecutar no fue posible. Respuesta en vivo a través de Cloudflare. La entrega automática siguió funcionando.
- [ ] T4 · CA-6. Prueba en iPhone y convivencia con una tarea de la fábrica.
