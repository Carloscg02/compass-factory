# Tareas
- [x] CA-1 TDD configuración y Docker
  - **Prueba Observada**: 5 fallos de configuración y 6 de ejecución antes. `.venv/bin/pytest -q tests/test_docker*.py tests/test_verify_docker_config.py` → 93 passed.
- [x] CA-2 Prueba VPS ARM64
  - **Prueba Observada**: el binario suelto devolvió OK sin archivo por ausencia de codex-code-mode-host. Paquete completo y SETFCAP con Docker rootless → sandbox rw 0, ro 2 (Read-only file system). Runner real → success gpt-6-luna@low 25452 69 OK, proof.txt OK, Logged in using ChatGPT en contenedor nuevo.
