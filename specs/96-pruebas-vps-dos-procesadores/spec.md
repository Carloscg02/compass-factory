# Spec 96 · Repartir las pruebas del VPS entre dos procesadores (`bl-b1fde58679`)

## Contexto del problema
La VPS (`80.225.189.17`) ya fue ampliada de `1` a `2` OCPU ARM (`aarch64`) y `12 GB` de RAM, y `compass-factory-verify:latest` incluye `pytest-xdist 3.9.0`. Antes de esta spec, `verify` ejecutaba `PYTHONPATH=src pytest -q` en serie con `verify_docker.cpus: 1.0`.

Para activar `-n 2 --dist loadfile` de forma segura, simple y mantenible:
1. `src/compass_factory/core/base_failure.py` debe conservar modos `--dist` válidos y validar `-n` sin desactivar el contraste contra `base`.
2. `src/compass_factory/core/criterion_tests.py` y `src/compass_factory/core/orchestrator.py` deben detectar filtros/cortes obvios en `command` y `PYTEST_ADDOPTS` porque `pytest-xdist` omite `"deselected"` en stdout.
3. Medir la suite completa en el VPS (`1.0` CPU serie vs `2.0` y `1.5` CPU paralelo) comprobando paridad exacta y salud de `kband` y `kband-chat`.
4. Aplicar los valores medidos en los `factory.yaml` no versionados del VPS con backups `.bak-bl-b1fde58679`.

## Criterios de Aceptación (CA)
- **CA-1 · `new-seam-test`**: `base_command()` y `can_contrast()` preservan los 7 modos `--dist` válidos de `pytest-xdist` (`--dist <m>` y `--dist=<m>`) y `-n` válido, y rechazan (*fail-closed*) modos desconocidos, valores vacíos o iniciados por `-`/`@` y `@archivo`.
- **CA-2 · `new-seam-test`**: `with_report()` y `read_report()` funcionan con `PYTHONPATH=src pytest -q -n 2 --dist loadfile` y XML `xunit1`; `ran_every_case(stdout, command="")` (invocada desde `orchestrator.py` con `original_cmd`) rechaza filtros, selecciones parciales y cortes tempranos en `command` y `PYTEST_ADDOPTS`.
- **CA-3 · `existing-test`**: `tests/test_dockerfile_verify.py` confirma la instalación de `pytest-xdist` en la imagen `verify`.
- **CA-4 · `manual-only`**: Medición comparativa en contenedor aislado del VPS (`Run A-2` `1.0` CPU serie vs `Run B` `2.0` CPU y `Run C` `1.5` CPU con `-n 2 --dist loadfile`), paridad exacta (`2825` recogidas / `2722` aprobadas / `103` omitidas / `0` fallos) y respuesta `100 %` HTTP `200` de `kband` y `kband-chat`.
- **CA-5 · `manual-only`**: Configuración aplicada en `/home/factory/factory.yaml` (`verify_docker.cpus: 1.5`) y `/home/factory/repos/compass-factory/factory.yaml` (`commands.test_cmd`, `timeouts.command_timeout_sec: 1200`), backups `.bak-bl-b1fde58679`, validación con `CascadeConfigLoader` y servicios sanos sin reinicios.

## Alcance explícito
Esta spec asume un `test_cmd` normal de proyecto configurado por el operador y previene falsos positivos por filtros o cortes habituales de `pytest`/`pytest-xdist`. **No** modela ni pretende blindar la fábrica frente a código malicioso arbitrario (symlinks circulares, `conftest.py` adversarial o reimplementación interna del parser de `pytest`).

## Registro de Cobertura Pendiente
- **CA-4 (`manual-only`)**: depende del Docker *rootless* del VPS y de las latencias reales de `kband` y `kband-chat`.
- **CA-5 (`manual-only`)**: actúa sobre archivos `factory.yaml` no versionados del VPS y servicios activos.
