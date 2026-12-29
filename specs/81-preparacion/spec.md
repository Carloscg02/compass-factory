# 81 · Qué se comprobaría antes de delegar (A)
Como operador quiero contrastar la arquitectura declarada con los controles que selecciona Factory para el proyecto, sin ejecutar sus órdenes ni gastar una llamada.
- CA-1 · new-seam-test · factory config --checks muestra el plan estático de las etapas de comando habilitadas, con categorías, cantidad de órdenes, controles inactivos y condición de Compass. Admite --json sin revelar comandos ni crear estado.
- CA-2 · new-seam-test · Distingue controles declarados sustituidos por la configuración, configurados sin uso y omitidos por N/A. Respeta las comprobaciones adicionales y el flujo seleccionado, sin ejecutar el proyecto ni su instalación.
- CA-3 · existing-test · El contrato de config normal, la ejecución, límites y permisos permanecen iguales.
## Registro de Cobertura Pendiente
Sin criterios manuales. Un plan correcto no prueba que exista el entorno o que la ejecución vaya a pasar. Harness 11 diagnostica por separado los manifiestos y contradicciones locales.
