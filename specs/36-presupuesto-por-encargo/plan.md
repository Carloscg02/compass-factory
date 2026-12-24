# Plan

ADR 0001–0003. Reutilizar SQLite WAL y transacciones BEGIN IMMEDIATE. Nueva contabilidad por llamada, independiente del cálculo retrospectivo de la Spec 35. Fijar topes al primer uso. Usar mes UTC y partición de experimentos en la misma base. Unificar identidades al encolar desde Discovery y agrupar por dependencia raíz. Nunca liberar reservas inciertas ni extrapolar precios.

Costuras públicas de la ficha 3.5b: SqliteTaskStore, CascadeConfigLoader, DiscoveryService, orquestador con proveedores simulados, CLI, GET de detalle y Playwright en la interfaz existente. No simular el sistema bajo prueba. Pruebas sobre bases desechables. No tocar la VPS para 3.5b.

## Decisiones de implementación

El operador delegó qué hacer si aún no hay topes. El worker exige límites globales positivos. La ejecución manual sigue disponible si no había límites para ese encargo o mes. Si ya hay reservas, omitir la configuración no permite saltarse el control. No se asigna saldo por defecto a producción. Los valores del [ejemplo](guia.md) son para una prueba acotada.

El identificador estable de la ficha se utiliza antes del primer turno de Discovery. Incluso si el proveedor falla antes de crear la sesión, la ficha conserva el cargo. La confirmación y las dependencias se vinculan dentro de la misma escritura que crea la tarea. Las reservas compartidas se conservan al podar sesiones. Los importes de ampliación se identifican por decisión y se fechan en UTC.

En ejecución, el bloqueo deja la etapa en FAILED y permite diagnosticar y reintentar con la misma tarea. Discovery y las preguntas devuelven un conflicto HTTP 409. La aprobación de código, la autorización de fusión y el aumento del presupuesto son decisiones separadas.

## Auditoría

Astra 6.3 Medio detectó saldo sobrante al bajar el total mensual tras gastar en experimentos, dependencias anteriores sin vincular, reinicio de saldo al abrir Discovery de nuevo y HTTP 500 al agotarse el saldo. Se reprodujeron los cuatro casos antes de corregirlos. Segunda revisión APPROVED. La comprobación de REST y la suite completa se ejecutaron desde el agente principal.
