# Tareas

- [x] Recuperar y probar el Hilo.
  **Prueba Observada**: API de detalle, nueve pruebas de ThreadTab y dos variantes de Playwright de la fila fallida con detalle y sin desbordamiento.
- [x] Restablecer el contrato y el aviso de Discovery.
  **Prueba Observada**: tests/test_order_contract_channels.py comprueba una idea corta y una respuesta vacía. La PWA muestra huecos, revalida las ediciones y permite continuar en asistido. 352 pruebas Vitest en verde.
- [x] Verificar el entorno y evitar el segundo constructor.
  **Prueba Observada**: el chequeo de imagen ejecutó recogida, un cliente MCP, Compass y Chromium sin red. tests/test_base_failure.py comprueba reinicio, reintento y controles negativos. 2.350 pruebas Python locales en 55 lotes.
- [x] Medir, documentar y someter a auditoría.
  **Prueba Observada**: [incidente y consumo](incident.md), [procedimiento](../../docs/brain/modules/isolated-docker-verify.md#comprobación-previa-de-factory). La primera revisión pidió cambios. La aprobación del SHA y la activación de la imagen se deciden aparte.
