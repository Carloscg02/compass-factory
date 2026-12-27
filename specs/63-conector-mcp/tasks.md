# Tareas · 63

- [x] T1 · CA-1, CA-3, CA-7, CA-8, CA-9 y CA-12. Bots, niveles, propuestas y topes.
  - **Prueba Observada**: `tests/test_mcp_bots.py`, sobre la aplicación y SQLite reales, con llamadas simultáneas.
- [x] T2 · CA-2, CA-4, CA-5, CA-6, CA-10 y CA-11. Puerta MCP.
  - **Prueba Observada**: el mismo archivo, con el cliente oficial de MCP contra un servidor arrancado.
- [x] T3 · CA-13. Bots conectados y bandeja de propuestas.
  - **Prueba Observada**: `web/tests/unit/bots.test.tsx` y `web/tests/e2e/bots.spec.ts` a 375 y 1280 px.
- [x] T4 · CA-14. Guía de Muse en `docs/CONECTAR-MUSE.md`.
  - **Prueba Observada**: escrita. Falta seguirla con Muse contra un kband real.
- [x] T5 · Auditoría independiente. La primera ronda encontró tres fallos mayores: una propuesta que se perdía si kband se paraba al aceptarla, preguntas de los agentes que salían hacia el bot y texto invisible que llegaba a los agentes. Aprobada en la segunda. Sus tres menores se corrigieron después.
  - **Prueba Observada**: `tests/test_mcp_bots.py` y las suites completas de Python y web.
