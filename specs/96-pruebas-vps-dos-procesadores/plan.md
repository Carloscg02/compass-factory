# Plan Técnico · Spec 96 (`pruebas-vps-dos-procesadores` / `bl-b1fde58679`)

## Diseño mínimo y mantenible
1. **`src/compass_factory/core/base_failure.py`**:
   - Añadir `_XDIST_DIST_MODES` (`load`, `loadscope`, `loadfile`, `loadgroup`, `worksteal`, `each`, `no`) y `_XDIST_WORKERS` (`auto|logical|[0-9]+`).
   - Endurecer `_FLAG` y validar en `base_command()` que las opciones con valor (`_VALUED`, `--dist`, `--dist=`) reciban un valor válido (sin prefijos `-`/`@`, ni `@archivo`, ni `files` vacíos o iniciados por `-`/`@`).
2. **`src/compass_factory/core/criterion_tests.py` y `src/compass_factory/core/orchestrator.py`**:
   - Mantener `with_report()` y `read_report()` sin cambios (ya compatibles con `-n 2 --dist loadfile` y `xunit1`).
   - Añadir `_has_partial_selection(tokens)` para detectar filtros/cortes habituales (`-k`, `-m`, `-x`, `-o`, `-c`, `--deselect`, `--lf`, `--ff`, `--nf`, `--lfnf`, `--sw`, `--exitfirst`, `--maxfail`, `--ignore`, `--ignore-glob`, `--override-ini`, `@archivo`, `::...[...]` y valores ausentes o iniciados por `-` en `-n`/`-p`/`-W`/`-r` y equivalentes largos).
   - Ampliar `ran_every_case(stdout, command="")` (retrocompatible) para revisar `PYTEST_ADDOPTS` y los argumentos de `command`; pasar `original_cmd` desde `orchestrator.py`.
3. **Pruebas rápidas**: solo unit tests en memoria en `tests/test_base_failure.py` y `tests/test_criterion_tests.py` (sin añadir subprocesos lentos de `pytest`/`git` al CI).

## Decisión operativa en VPS
- Elegir `2.0` CPU solo si mejora `>= 10 %` frente a `1.5` CPU manteniendo `100 %` HTTP `200` y baja latencia en `kband` y `kband-chat`; en caso contrario elegir `1.5` CPU para dejar margen a los servicios del servidor.
- Resultado medido (`T3`, digest histórico `sha256:958176ddd4263b10f108552627455be27639e6b363568acf2a97e818e250747e`): `Run B` (`2.0` CPU: `519.98 s`) solo reduce un `7.3 %` respecto a `Run C` (`1.5` CPU: `561.08 s`, `< 10 %`). Se fija `verify_docker.cpus = 1.5`, `commands.test_cmd = 'PYTHONPATH=src pytest -q -n 2 --dist loadfile'` y `timeouts.command_timeout_sec = 1200` (`> 2.1×` sobre la suite limpia revalidada en el digest activo `sha256:0dc5c505048f1a0d0d2b5051797c494a097b583a9425801237329e0674c31754`).
- Backups `.bak-bl-b1fde58679` preservados (`factory:factory`, `0600`): global (`/home/factory/factory.yaml.bak-bl-b1fde58679`, con `verify_docker.cpus: 1.0`, `command_timeout_sec: 180`) y repositorio movido fuera del clon de trabajo (`/home/factory/compass-factory.factory.yaml.bak-bl-b1fde58679`, con `commands.test_cmd: 'PYTHONPATH=src pytest -q'`, `command_timeout_sec: 1500`) para que `scripts/release.py` pueda adelantar el clon limpiamente. Se preserva intacta la edición concurrente externa `artifacts.auto_prune_on_complete: True` en `/home/factory/factory.yaml`.
