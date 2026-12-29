# Antes de encargar trabajo a cualquier proyecto

La [spec 81](../../../specs/81-preparacion/spec.md) y Harness 11 permiten una inspección local sin invocar agentes, instalar paquetes, ejecutar órdenes del proyecto ni cambiar su configuración. Usar las CLI de confianza instaladas fuera del proyecto. Ningún resultado acredita que una prueba haya pasado.

```bash
compass check --path /ruta/al/proyecto
factory config --repo /ruta/al/proyecto --checks
```

1. **Harness** contrasta declaraciones de tests, lint y navegador entre su configuración y el documento de arquitectura. También puede señalar scripts npm ausentes y valores Python heredados en proyectos Node. Los avisos conviven con el resultado del chequeo documental. Si aparece COMMAND_DRIFT, revisar ambas declaraciones con el responsable del proyecto. Evitar sincronizarlas a ciegas.
2. **Factory** muestra el plan de las etapas de comando habilitadas del flujo configurado. Añadir `--global-config RUTA` para incorporar la misma configuración global que el operador. Se aplican las prioridades habituales, incluida la configuración local. No incluye una selección de flujo posterior por tarea. No imprime las órdenes. Para inspección programática usar **ambas** opciones `--checks --json`. El comando `config --json` por sí solo emite la configuración completa.
3. **Entorno**. Comprobar aparte que herramientas y dependencias existen en el entorno de ejecución autorizado. Comparar después con los recibos de Verify. Una parada temprana puede dejar controles pendientes.

## Interpretar la salida

Cada aparición de test_cmd, lint_cmd, extra_checks o e2e_cmd representa una orden configurada, aunque internamente encadene varios pasos. Una orden literal se muestra como literal. Compass condicional depende de la presencia del arnés al verificar. El plan puede contener etapas que la tarea finalmente no recorra.

- `inactive` incluye controles vacíos, N/A y listas vacías. La ausencia de navegador puede ser correcta para un proyecto CLI.
- `undeclared` indica qué campos básicos no leyó Factory en architecture.md. Pueden proceder de otra configuración o de los valores por defecto. Confirmar que corresponden al proyecto. Una anotación detrás de un comando entre acentos graves puede ser legible para Harness y quedar fuera del formato de Factory. Mantener el comentario en su propia línea.
- `replaced` identifica diferencias con órdenes declaradas en architecture.md tras resolver configuración. Un ajuste intencionado también aparece aquí.
- `unused` señala categorías con alguna orden efectiva ausente en todas las etapas de comando activas. La comparación es textual, sin interpretar shell. Una orden escrita literalmente también cuenta. Si se omite un extra de frontend, comprobar la lista de la etapa antes de confiar en el resultado.
- `executed: false` recuerda que solo se leyó el plan. Revisar además si los valores por defecto tienen sentido para el proyecto.

## Motivo y límites

En la spec 29 una comprobación web declarada quedaba fuera de Verify. El [banco](factory-bench.md) conserva el defecto y un proyecto válido sin frontend. En la [80](../../../specs/80-estabilizar/incident.md) faltaba una dependencia de la imagen. Esa segunda causa exige validar la receta y la imagen real. Las dos herramientas de esta entrega no comparan la CI, no detectan cambios entre revisiones y no autorizan fusiones.

La prueba reproducible vive en tests/test_preparation.py de cada repositorio. La validación adicional sobre seis copias de configuración encontró una divergencia de navegador en un proyecto mixto. En proyectos con npm en raíz o subdirectorio comprobamos que los scripts declarados existían. No se copiaron datos privados a Git.
