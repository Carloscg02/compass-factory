# Verificación de ODD

- [x] CA-1 · Compatibilidad y migración.
  - **Prueba Observada**: pytest detectó una columna duplicada con cuatro inicios concurrentes y tres fallos de rutas antiguas. Tras serializar la migración y aplicar la herencia por capa, pasaron los cuatro casos del almacén y los seis del orquestador. Las pruebas del cargador cubren alias, perfiles propios y opciones de etapa.
- [x] CA-2 · Cerebro condicional, revalidación y riesgo de entrega.
  - **Prueba Observada**: el comando real de Compass detectó cuatro ficheros ausentes con solo handoff. La prueba con contexto operativo parcial ya no sustituye los comandos. La corrección de alto riesgo queda en AWAITING_APPROVAL tras dos auditorías completas.
- [x] CA-3 · Refutación, informes y límites.
  - **Prueba Observada**: pytest confirmó que una respuesta con texto sobrante ya no aprueba, que los bloqueadores sobreviven a la pausa por cuota y que los límites de llamadas y tokens evitan invocar al refutador. Los siete casos de uso de entrega distinguen revisión, infraestructura y etapas sin coste. En la segunda ronda se simuló la ausencia del runner y el fallo de las dos operaciones de snapshot. Se mantuvo un solo rechazo con los 42 tokens del revisor y, cuando se ejecutó el refutador, sus 17 tokens.
- [x] CA-4 · Formularios, alias y filtros de roles.
  - **Auditoría de cierre**. Se reprodujeron dos discrepancias entre el formulario y la ejecución. Las pruebas comparan las etapas anunciadas con las tareas creadas en dos repositorios y comprueban que el reintento permite cambiar el runner heredado. El auditor independiente aprobó ambas correcciones.
  - **Prueba Observada**: La primera pasada de Vitest cubrió 292 casos en 32 archivos. Tras la auditoría, TestClient confirmó la configuración efectiva sin refutador y Vitest recuperó las seis etapas históricas aunque el repositorio sustituya ODD. Playwright verificó la poda de opciones y los controles etiquetados a 375×812 y 1280×800 en claro y oscuro, sin errores ni desbordamiento. La comprobación de tokens revisó 117 archivos sin infracciones.
