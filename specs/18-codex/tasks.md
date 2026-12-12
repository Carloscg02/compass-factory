# Tareas

- [x] CA-1 Playwright móvil y escritorio
  - **Prueba Observada**: `npm --prefix web run test:e2e -- --workers=3` → backlog.spec.ts 4 passed en claro y oscuro, 375 y 1280, ariaSnapshot, overflow y consola. El selector antes incluía fast. Estados de carga, vacío y error en la suite de Fábrica. check:tokens 0 violaciones.

- [x] CA-3 CLI y NDJSON
  - **Prueba Observada**: `.venv/bin/pytest -q tests/test_claude_and_codex_runners.py` → 8 passed.

- [x] CA-4 Docker y operación
  - **Prueba Observada**: `.venv/bin/pytest -q tests/test_docker*.py tests/test_verify_docker_config.py` → 82 passed. Docker ARM64 → codex-cli 0.177.1.

- [x] CA-2 API y ejemplo
  - **Prueba Observada**: `.venv/bin/pytest -q` → 425 passed, 1 warning. Antes el catálogo solo devolvía default.

- [x] CA-3 Auditoría. Conservar errores permanentes aunque haya reconexión posterior.
  - **Prueba Observada**: `.venv/bin/pytest -q tests/test_claude_and_codex_runners.py` → 1 failed, 8 passed antes y 9 passed tras separar los errores de los avisos.
