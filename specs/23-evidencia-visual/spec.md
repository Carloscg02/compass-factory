# 23 · Evidencia visual en kband

Desde el móvil quiero saber qué se comprobó, sobre qué versión y cómo se veía. Una captura ilustra un estado que las aserciones ya han observado. La aprobación y la aceptación externa mantienen sus políticas.

- CA1. Un test Playwright de kband sobre un build limpio y el servidor con SQLite temporal distingue dos tareas por identidad, resultado y criterio. Solo se exportan una o dos vistas móviles seleccionadas con datos de prueba. El piloto de paquete sintético sigue separado.
- CA2. El recibo del worker conserva huella de fuentes, etapa e intento incluso sin aceptación externa. Identifica los bytes de cada captura con SHA-256 y distingue el build de la fuente. Las salidas ajenas al intento y los diagnósticos quedan fuera de las capturas verificadas.
- CA3. La API autenticada comprueba los bytes servidos, también con Range. Una versión anterior o sustituida falla de forma explícita. Los archivos históricos conservan su condición y el diff sigue disponible.
- CA4. Un nuevo intento interrumpido, un cambio de candidato durante la verificación, consolidación, pausa o sincronización invalidan la vigencia. Se conserva la identidad comprobada tras la poda del directorio de trabajo.
- CA5. Evidencias muestra la selección del recibo, distingue diagnóstico, histórico y evidencia desactualizada, y renueva las imágenes y el visor al cambiar la versión. Comprobar recarga y una segunda sesión con Chromium y un worker aislado.
