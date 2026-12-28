# 64 · Recuperación del filtro por proyecto

Recuperar localmente task-a482b61388 sobre 51deb6c. El filtro afecta solo a las conversaciones ya devueltas por la API. Sin persistencia, cambios de servidor ni nuevos permisos.

- CA-1 · new-seam-test · La lista completa incluye hilos generales. El selector Proyecto ofrece repositorios únicos y permite filtrar, combinar búsqueda y restablecer. Sin hilos no se ofrece el selector.
- CA-2 · new-seam-test · Al desaparecer el último hilo del proyecto seleccionado, el selector y los resultados vuelven a Todos los proyectos sin perder la búsqueda. Si reaparece el proyecto no se reactiva solo. Conservar la selección ante actualizaciones que mantienen el proyecto.
- CA-3 · visual-check · Comprobar navegación y filtro en móvil y escritorio con nombres accesibles y sin desbordamiento.
- CA-4 · existing-test · Aislar en commit independiente las dos pruebas de construcción de comandos de OpenCode. Simular solo la localización de bwrap. Sin cambios en el aislamiento real ni en sus pruebas de integración.

## Registro de Cobertura Pendiente

La ventana de la API limita los proyectos y resultados disponibles. El despliegue y la entrega del worker quedan fuera.
