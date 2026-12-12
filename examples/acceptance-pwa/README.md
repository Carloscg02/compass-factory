# Evaluar la PWA de kband con Chromium

La raíz de cada candidato es el contenido de un build de Vite. El evaluador arranca un servidor de previsualización local, abre `/login` en Chromium móvil y comprueba HTTP 200, el botón de entrada visible y el campo editable. La copia sin assets conserva el mismo HTML y devuelve 200, pero el formulario no aparece.

Con la CLI `factory`, dependencias de `web` y Chromium de Playwright instalados, desde la raíz de la fábrica:

```bash
npm --prefix web run build
export KBAND_PROBE="$PWD/web/scripts/acceptance-pwa.mjs"
# Solo si Playwright utiliza bibliotecas locales como en web/playwright.config.ts
export LD_LIBRARY_PATH="$HOME/.local/lib:${LD_LIBRARY_PATH:-}"
factory evals --repo examples/acceptance-pwa --candidate web/dist --repeat 3

tmp=$(mktemp -d)
cp -r web/dist "$tmp/broken"
mv "$tmp/broken/assets" "$tmp/missing"
factory evals --repo examples/acceptance-pwa --candidate "$tmp/broken" --repeat 3
```

El primer comando de evaluación debe salir con 0 y el segundo con 1. Para ver la observación directa, ejecuta `(cd web/dist && node "$KBAND_PROBE")`. El valor esperado es `200 login-ready`.

Usa solo artefactos de prueba de confianza. El navegador bloquea el service worker y simula la API sin sesión. La prueba cubre el arranque en frío de la interfaz. La autenticación, las actualizaciones de caché y el despliegue en el VPS requieren pruebas separadas.
