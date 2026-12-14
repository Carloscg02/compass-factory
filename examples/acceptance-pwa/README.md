# Arranque del paquete estático de kband con Chromium sin backend

La API de este piloto es sintética. Para comprobar los recibos de SQLite y las capturas del worker, consultar la [Spec 23](../../specs/23-evidencia-visual/spec.md).

La raíz de cada candidato es el contenido de un build de Vite. El evaluador arranca un servidor de previsualización local, abre Chromium móvil bloqueando conexiones externas y ofrece dos escenarios:

- `mobile-login` (base): abre `/login` y comprueba HTTP 200, el botón de entrada visible y el campo editable (`200 login-ready`).
- `session-evidence` (`on_request: true`, `[eval:session-evidence]`): valida `/manifest.webmanifest`, inicia sesión contra una API sintética en memoria, navega a Evidencias de una tarea sintética y comprueba el recibo de aceptación sin desbordamiento horizontal (`200 evidence-ready`).

La copia sin JavaScript (se excluyen `*.js` y `*.mjs` y se mantienen estilos y fuentes) conserva `index.html` y devuelve HTTP 200, pero ambos escenarios imprimen `200 unavailable` y fallan funcionalmente (código 1). El control exige el resultado esperado para cada escenario seleccionado en todas las repeticiones.

Con la CLI `factory`, dependencias de `web` y Chromium de Playwright instalados, desde la raíz de la fábrica:

```bash
npm --prefix web run build
export KBAND_PROBE="$PWD/web/scripts/acceptance-pwa.mjs"
# Solo si Playwright utiliza bibliotecas locales como en web/playwright.config.ts
export LD_LIBRARY_PATH="$HOME/.local/lib:${LD_LIBRARY_PATH:-}"

# Calibración completa (ambos escenarios) sobre el build válido
factory evals --repo examples/acceptance-pwa --candidate web/dist --repeat 3

# Selección aditiva por título (solo base vs base + bajo demanda)
factory evals --repo examples/acceptance-pwa --candidate web/dist --title "PWA"
factory evals --repo examples/acceptance-pwa --candidate web/dist --title "PWA [eval:session-evidence]"

# Control negativo automatizado en copia desechable sin modificar web/dist
python3 examples/acceptance-pwa/negative_control.py --dist web/dist --repeat 3
```

Para ver la observación directa de cada escenario: `(cd web/dist && node "$KBAND_PROBE")` (`200 login-ready`) y `(cd web/dist && node "$KBAND_PROBE" session-evidence)` (`200 evidence-ready`).

Usa solo artefactos de prueba de confianza. El navegador bloquea el service worker y simula la API en memoria. La prueba cubre arranque en frío, navegación autenticada y lectura de evidencias con datos sintéticos. Las actualizaciones reales de caché del service worker y el despliegue en el VPS requieren pruebas separadas.
