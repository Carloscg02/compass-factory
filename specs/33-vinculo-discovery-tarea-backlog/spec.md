# Spec 33 · Vincular ficha, Discovery y tarea

Ficha 3.2a, `vinculo-discovery-tarea-backlog`. Base integrada `3b465f7`. Al recuperar 3.2 se observó una sesión confirmada que conocía la tarea y una ficha sin enlace. La importación pudo cerrar la ficha sin reflejar el rescate en la tarea.

## Criterios esenciales

- CA-1 · Al confirmar una hija, la tarea muestra su título y repositorio. El encargo conserva identificador y clave de la hija, contexto de fase y brief confirmado. La ficha y la sesión apuntan a la misma tarea, consultable en sentido inverso. Se conservan opciones de ejecución y sesiones sin origen. Vehículo `new-seam-test`.
- CA-2 · En SQLite la creación de tarea, confirmación y vínculo son atómicos. Tras error intermedio no queda una tarea huérfana. Una confirmación repetida devuelve el resultado original. Dos procesos, incluso lanzamiento directo frente a confirmación, crean como máximo una tarea por encargo. No reutilizar una tarea ajena. Rechazar referencias inconsistentes. Vehículo `new-seam-test`.
- CA-3 · Lanzamiento directo y confirmación comparten transiciones. Fallo recuperable mantiene vínculo tras importar dos veces y permite reintentar la misma tarea. Una sesión antigua confirmada y sin vínculo en la ficha impide un lanzamiento duplicado. Vehículo `new-seam-test`.
- CA-4 · El comando `factory backlog repair-link` diagnostica una ficha sin escribir por defecto. Solo `--apply` puede restaurar una relación recíproca e inequívoca en el mismo repositorio con una única tarea existente. Revalidar dentro de una transacción. Dos candidatos, otra ficha, otra sesión, una fase o un vínculo contradictorio impiden la reparación. Mantener el historial, el estado de rescate y el cierre importado. Repetir no cambia nada. Vehículo `new-seam-test`.
- CA-5 · La API permite recuperar desde la ficha la tarea exacta confirmada y su estado tras el fallo. Confirmar dos veces no genera otro trabajo. Vehículo `new-seam-test`.
- CA-6 · En móvil y escritorio el enlace de una ficha fallida abre el hilo de esa tarea y no ofrece lanzar otra. Vehículo `visual-check`.

## Cobertura pendiente

Simular los datos históricos y los fallos sin proveedores ni mutación de producción. Comprobar la navegación con Playwright. La reparación de registros de producción se decide por separado tras revisar el diagnóstico y aprobar la integración.
