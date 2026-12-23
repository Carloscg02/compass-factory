# Plan · Spec 33

Seguir ADR 0001–0003, los puertos del núcleo, el adaptador SQLite y el diseño de kband. Reutilizar la composición del brief y el encolado del orquestador. Mantener los comandos sin origen compatibles. Comprobar en la transacción de escritura la vigencia de sesión, ficha y vínculos antes de publicar la tarea. No mantener transacciones durante llamadas a proveedores.

Separar la reparación histórica de la creación. Usar solo identificadores persistidos y rutas normalizadas. El diagnóstico y la escritura utilizan las mismas comprobaciones. Evitar la búsqueda por título. Conservar el acceso al hilo existente en la PWA. Validar en servicios, CLI, REST y navegador con base temporal y dobles locales. Revisar de forma independiente antes de cerrar.
