# Comprobación local

- [x] CA-1 · Plan sin ejecutar ni mostrar valores de las órdenes.
  - **Prueba Observada**: la CLI rechazó la opción nueva antes de implementarla. Después, ODD muestra Compass condicional sin crear el marcador de prueba, y el error de YAML no muestra el argumento.
- [x] CA-2 · Contrastar controles sustituidos, omitidos, desactivados y sin declaración.
  - **Prueba Observada**: fallos iniciales por campos ausentes. Con el cambio pasan 17 pruebas de preparación, CLI y configuración. En seis copias de configuración se distinguió un proyecto que heredaría comandos sin declararlos en su arquitectura. El original y los cinco restantes mantuvieron sus archivos sin cambios.
- [x] CA-3 · Regresiones, auditoría y consolidación.
  - **Prueba Observada**: 55 de 55 lotes, 2.356 pruebas de Python correctas, Ruff y compass check. El primer intento con un enlace al entorno virtual dio 12 fallos de montaje en bwrap. La ruta física resolvió la causa sin cambiar pruebas. Claude aprobó el código y revisó de nuevo el aviso para comandos no reconocidos. El parser del backlog mantuvo 39 entradas con las mismas claves, estados y prioridades.
