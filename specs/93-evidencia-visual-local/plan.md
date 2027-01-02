# Plan técnico · Spec 93 · Parte A

## Arquitectura y ADR Gate

Los ADR 0001–0004 del [índice](../../docs/brain/decisions/index.md) permiten resolverlo en herramientas web y configuración del arnés. Se mantienen los límites de dominio, pipeline, ArtifactStore y chat. Sin decisión irreversible ni ADR nuevo. [Arquitectura](../../docs/brain/architecture.md) ya declara Playwright y [diseño](../../docs/brain/design.md) sigue vigente. Se observa una vista existente con fixtures, sin cambios de UI ni bootstrap.

## Costura 1 · Instalación de Harness

Comparación real de Factory `98f8115` con `render_project_bundle` de Harness `b637c54`, usando la configuración local. Solo difiere la última línea de §5 de AGENTS.md. Factory detalla FTD/SDD y el ajuste de `e2e_command` si vale `N/A`. Harness adelanta la revisión a planificación, incluye ODD y añade «Dirección web». El archivo local coincide byte por byte con el render anterior a `6c3d250`. No se detectaron personalizaciones. También difieren sdd-workflow y ui-design. project-architect, mentor-guide y tdd coinciden. Los cinco enlaces resuelven. La configuración carece de huellas.

1. En el checkout consultado la Spec 12 todavía era documental. Para sincronizar, usar una versión que ya implemente esa spec, comprobar su procedencia y repetir el diff con la configuración de Factory. El desarrollo del comando local es independiente.
2. Ejecutar `compass update --preview` y revisar por ruta. Sin huella, una plantilla anterior divergente puede dar `TEMPLATE_TRACKING_MISSING` y quedar omitida por `--apply`. Para esas rutas verificadas como versiones antiguas, trasladar solo los renders revisados desde una instalación temporal y adoptar los idénticos con `compass update --apply`. Evitar un `--force` global. Conservar cualquier ajuste nuevo, integrando las reglas compatibles y sin atribuir una huella de plantilla a contenido personalizado.
3. Comparar SHA-256 con los bytes instalados. Excluir memoria, guías, specs, enlaces, CLAUDE.md y auxiliares TDD. Revisar destinos de enlaces, `compass check`, `compass status` y segunda aplicación sin escrituras. La actualización no modifica el cerebro. Comprobar límites de 99 líneas en AGENTS.md, 80 en design.md y 30 en handoff.md.

## Costura 2 · Comando y sistema de archivos

Interfaz propuesta desde la raíz para dos imágenes de una escena real de prueba.

```sh
npm --prefix web run visual:capture -- order-contract.spec.ts --labels=order-contract-ready-light --project=mobile --project=desktop
```

Un script pequeño en `web/scripts/` inicia una sola ejecución de Playwright desde `web/`. Limpiar y recrear exclusivamente `test-results/visual/` antes de validar o arrancar el navegador, incluso si luego falla el build. Nunca derivar el destino de argumentos ni seguir enlaces hacia carpetas ajenas. La regla `test-results` de web/.gitignore ya lo cubre. Playwright puede limpiar su output al arrancar, así que asegurar el directorio al escribir sin volver a vaciarlo.

Pasar spec y proyectos a Playwright como argumentos, y las etiquetas locales explícitas por una variable privada del proceso hijo. Aislar las dos variables de Factory en el hijo. No simular staging. Admitir slugs válidos separados por coma y seleccionar 1–2 imágenes por invocación. Tras cerrar el proceso verificar las salidas locales por etiqueta y proyecto, formato y dimensiones, informar rutas y conservar errores del runner. No confundir JSON internos del runner con `criterion-tests-*.json`.

## Costura 3 · Agent Eyes y compatibilidad

Extender `web/tests/e2e/helpers/agentEyes.ts` en los puntos de captura existentes. En modo local usar `page.screenshot` del viewport con animaciones desactivadas y escala CSS, nombres planos `<label>-<project>.png` y reintentos sin duplicados. Usar escenas controladas con `mockApi` y fixtures, sin sesiones privadas ni servicios reales. La spec `order-contract.spec.ts` ofrece estados ready-light, ready-dark y gaps. Mantener el modo ordinario sin petición y el camino de Factory con su escala original, digest inicial de globalSetup y escritura exclusiva. No mover las aserciones de salud dentro de la rama de captura.

## Verificación

Antes de Vitest o Playwright comprobar `web/node_modules` en este worktree. Faltaba al redactar. Si falta, usar `npm --prefix web ci` y comprobar Chromium. Probar el comando como proceso con disco real, en serie para no competir por la carpeta ni el puerto 4173. Usar Vitest o integración Node para las salidas negativas y comprobar la configuración efectiva de ambos reporteros sin variables. Ejecutar Playwright real para imágenes y dimensiones. Para Factory usar staging temporal aislado y un build desechable para la prueba de deriva.

Ejecutar los controles de arquitectura y la suite E2E antes de la captura final porque Playwright puede vaciar test-results. Documentar el comando y su caducidad en una línea de arquitectura si cabe en presupuesto o en el módulo de PWA. Inspeccionar y mostrar ambas imágenes antes de otra ejecución. Registrar resultados y rutas sin versionar PNG.
