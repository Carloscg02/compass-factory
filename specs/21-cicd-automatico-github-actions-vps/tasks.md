# Tareas · Spec 21 · CI/CD automático en GitHub Actions hacia la VPS

> Diseño histórico del ensayo. La [entrega vigente](../../deploy/README.md) sustituye la copia por SSH por versiones independientes que el VPS descarga y valida. Las PR ejecutan pruebas sin publicar.

- [x] CA-1 · Disparador `push` a `master`, concurrencia y compuerta de compilación en `.github/workflows/deploy.yml`
  - **Prueba Observada**: `pytest tests/test_deploy_workflow_and_scripts.py -k test_deploy_workflow_triggers_concurrency_build_and_security_invariants` + `test_deploy_vps_aborts_if_web_dist_index_missing_without_touching_vps` → incluido en `pytest tests/test_deploy_workflow_and_scripts.py` (`15 passed in 5.19s`). Verifica `on.push.branches == ["master"]`, exclusión de `pull_request`, `concurrency.cancel-in-progress: false`, orden `build_idx < deploy_idx` sin `continue-on-error` ni `if: always()`/`failure()`, y aborto sin invocar `rsync`/`ssh` si falta `web/dist/index.html`.

- [x] CA-2 · Publicación de artefacto `web/dist/` y código fuente preservando estado local de VPS en `scripts/deploy_vps.sh`
  - **Prueba Observada**: `pytest tests/test_deploy_workflow_and_scripts.py` (`15 passed in 5.19s`), cubriendo `test_deploy_vps_syncs_with_exclusions_verified_ssh_and_runs_remote_script`, `test_deploy_vps_publishes_bundle_deletes_stale_and_preserves_vps_local_data`, `test_deploy_vps_stops_if_rsync_fails_without_calling_ssh`, `test_vps_remote_deploy_real_http_health_endpoint_and_ownership` y `test_vps_remote_deploy_enforces_and_verifies_ownership_for_non_root_ssh_users`.

- [x] CA-3 · Sincronización condicional de dependencias Python por hash de `pyproject.toml` y reintento tras fallo
  - **Prueba Observada**: `pytest tests/test_deploy_workflow_and_scripts.py` (`15 passed in 5.19s`), cubriendo `test_vps_remote_deploy_runs_uv_only_on_pyproject_change_and_retries_after_failure`.

- [x] CA-4 · Actualización `git pull --ff-only origin master` con detección estricta de archivos sin seguimiento (`--untracked-files=normal`)
  - **Prueba Observada**: RED inicial: `test_vps_remote_deploy_skips_git_pull_on_untracked_files_even_if_show_untracked_no` falló (`AssertionError: assert 'stage=git_pull result=skipped reason=dirty_working_tree' in ...`). Tras añadir `--untracked-files=normal` en `scripts/vps_remote_deploy.sh`, GREEN: `pytest tests/test_deploy_workflow_and_scripts.py` → `15 passed in 5.19s`.

- [x] CA-5 y CA-6 · Reinicio systemd con `sudo -n` limitado y validación estricta de código de salida de `curl` en `/api/health`
  - **Prueba Observada**: RED inicial: `test_vps_remote_deploy_fails_health_check_when_curl_exits_nonzero_despite_200_ok` y `test_vps_remote_deploy_uses_sudo_for_systemctl_when_sudo_limited_to_systemctl` fallaron (`3 failed, 12 passed in 4.59s`). Tras capturar `CURL_EXIT` en `curl` y detectar `sudo -n systemctl` en `scripts/vps_remote_deploy.sh`, GREEN: `pytest tests/test_deploy_workflow_and_scripts.py` → `15 passed in 5.19s`; `bash -n scripts/deploy_vps.sh && bash -n scripts/vps_remote_deploy.sh && ruff check --no-cache src tests` → `All checks passed!`.
