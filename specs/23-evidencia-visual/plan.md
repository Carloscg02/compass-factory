# Plan de verificación visual

Mantener los puertos de la Spec 13 y el recibo JSON de la Spec 11. Reutilizar la huella de fuentes de la Spec 22. Conservar compatibilidad al leer recibos anteriores. Separar las imágenes que llegan por el directorio temporal de las que encuentra el escáner. La API enlaza el recibo con los bytes y revalida la versión en cada petición multimedia. La PWA usa los tokens del contrato visual y el detalle de tarea como fuente de verdad.

## Interfaces de prueba

- Worker y Git con SQLite y almacén locales. Verificar los cambios de candidato e intento, incluida la interrupción. Un comando determinista sustituye el trabajo de modelos en el ensayo.
- REST con autenticación. Contrastar contenido, huella y rangos, incluida la sustitución en disco.
- Playwright sobre el build del candidato, con servidor real y datos desechables. Observar el árbol accesible, el ancho y la consola a 375 y 1280 px. La imagen ilustra el requisito y la revisión estética queda en manos del usuario.
