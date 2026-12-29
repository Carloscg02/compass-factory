# Incidente del Hilo · 29 de diciembre de 2026

La tarea `task-ed2d6e15dd` salió de Discovery con los criterios en prosa, sin contrato confirmado. El asistente guardó «Brief updated. Ready to launch.» sin resumen estructurado. No se conserva la salida original del proveedor para determinar dónde se perdió. Verify no pudo importar MCP en 14 archivos de prueba. En cada intento pasaron cuatro comandos y se omitió Playwright por el fallo anterior. La base reprodujo los errores. El límite de dos rechazos detuvo la tarea antes de la auditoría.

| Etapa | Entrada declarada | Salida | Lecturas de caché |
|---|---:|---:|---:|
| Discovery | 16.330 | 694 | sin analizar |
| Explore · Codex | 196.602 | 2.907 | 174.944 |
| Implement · OpenCode 1 | 126.739 | 15.705 | 6.796.416 |
| Implement · OpenCode 2 | 46.105 | 3.522 | 535.040 |

Las cuatro llamadas son invocaciones de agentes. OpenCode agrega lecturas de caché de pasos internos. Los proveedores contabilizan de forma distinta. No sumar caché a entrada para calcular coste. No se dispone de una traza por petición para explicar todas las lecturas. El segundo constructor es la parte concreta que la nueva parada puede evitar. Sus cifras son una referencia histórica, sin garantía de ahorro equivalente en otro encargo.

El parche de ocho archivos se recuperó en `e377e6e`. Se mantiene el trabajo original de la VPS. El nuevo Hilo muestra la causa atribuida a cada recibo. La [comprobación previa](../../docs/brain/modules/isolated-docker-verify.md#comprobación-previa-de-factory) detectó además que pytest desde fuentes necesitaba un import compatible con el resto de tests y que el servidor MCP suponía instalado el paquete de Factory. Desde fuentes el servidor anuncia `0+source` si faltan los metadatos de instalación.

No reintentar esta tarea en producción. Su trabajo ya forma parte de la rama recuperada. Tras autorización e integración, comprobar revisión, salud, cola, servicios, imagen y Hilo. Registrar el rescate como manual una vez verificada la entrega. El próximo ensayo debe partir de otra necesidad real expresada en lenguaje cotidiano.

## Comprobaciones de recuperación

- Reproducción del fallo de clasificación en tests de API y Vitest antes de aplicar la parte de producción del parche. Con ella se leen ambas etiquetas y se abre el detalle en 375 y 1280 px. También se ensayó la prueba de Hilo en la imagen ARM de prueba.
- Los dos recibos de pytest del incidente contenían los 14 errores de recogida que reconoce la regla nueva. Las pruebas ODD y SDD reproducen la comparación, la parada y el reintento sin reconstruir. Con un paquete interno sin declarar o una modificación del manifiesto se mantiene el recorrido normal.
- En una prueba local de lectura sobre la base, Claude recibió una sola frase sobre distinguir fallos en el Hilo. El parser recuperó cinco criterios automáticos y dejó dos preguntas abiertas. Tras una respuesta breve acotando el cambio a las comprobaciones, la segunda propuesta contenía cuatro criterios y ningún hueco. Fue una prueba de generación y lectura de borrador, sin encolado ni llamada al proveedor de la VPS. La prueba de API de una frase y contrato completo usa una respuesta simulada.
- La primera auditoría de Claude detectó la desaparición del lanzamiento sin fusión al editar, contradicciones con las pruebas de la hoja y falta de documentación. Se recuperó la opción, se verificó la confirmación explícita de los huecos y se documentó este recorrido.
- La segunda auditoría aprobó el conjunto. Se corrigió además la desaparición de errores al empezar a editar. Queda una limitación previa en Telegram. Si el agente devuelve solo prosa, Telegram puede mostrarla sin el aviso adicional de borrador ausente que presenta la PWA. No se conceden permisos por esa prosa.
