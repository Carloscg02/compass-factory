# Recuperación de Spec 32

Base `713ae6f`. Candidato recuperado del intento fallido de 3.2. Se conservó su trabajo y se añadieron pruebas de regresión para los bloqueos.

### [x] T1 · Anclar la base y comprobar la entrega repetida (CA-1, CA-2 y CA-4)
- **Prueba Observada**: `tests/test_orchestrator_git_sync.py` reproduce la pérdida del diff con base HEAD tras el commit. El reintento conserva el SHA inicial y pausa ante el archivo protegido. Una base simbólica antigua impide la entrega remota.

### [x] T2 · Consolidar la autorización para la PR y revisión comprobadas (CA-3, CA-4 y CA-5)
- **Prueba Observada**: `tests/test_human_approval_merge.py` reproduce la aceptación de etiquetas de agente y el cambio del recibo tras un rechazo. Verificados rechazo, conservación del candidato, identidad CLI, API y Telegram, revisión remota y fusión condicionada al SHA sin programar auto-merge. GitHub simulado.

### [x] T3 · Aislar procesos y conservar las operaciones Git (CA-6)
- **Prueba Observada**: `tests/test_docker_checker.py` cubre un worktree Git real con más de 1.100 entradas y cuatro regresiones de credenciales en el directorio montado. Los cuatro casos fallaron antes del ajuste y pasaron después. La prueba de ambos adaptadores comprueba salida 125 sin arrancar Docker. Se validaron vectores de comandos y procesos locales, sin daemon real.

### [x] T4 · Validar la interacción de aprobación en kband (CA-7)
- **Prueba Observada**: `npm --prefix web run test -- --maxWorkers=2` dio 111 pruebas correctas. `npm --prefix web run test:e2e -- --workers=2` dio 83 correctas y una omisión prevista del selector de tema en móvil. Verificados envío de PR y revisión, tarjeta protegida, error 409 y presentación móvil y escritorio. Typecheck, lint y comprobación de tokens de diseño correctos.

### [x] T5 · Comprobaciones integradas y revisión independiente
- **Prueba Observada**: `.venv/bin/pytest -q --tb=short` dio 736 pruebas correctas con un aviso de obsolescencia de Starlette. `.venv/bin/ruff check .` pasó. El auditor independiente pidió corregir el montaje del worktree en Docker y emitió `APPROVED` tras comprobar el cambio. La fusión requiere autorización del operador.
