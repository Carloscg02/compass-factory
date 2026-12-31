# Avisos durante la edición · Claude y OpenCode

[Spec 82, Claude](../../../specs/82-feedback-temprano/spec.md) · [Spec 84, OpenCode](../../../specs/84-feedback-opencode/spec.md) · [Diseño](../../../specs/82-feedback-temprano/plan.md) · [Comprobar el plan de Verify](project-preparation.md)

## Qué cambia

En un proyecto Python que ya usa Ruff, Claude Code y OpenCode pueden recibir el archivo, la línea y el motivo de un error al editar. Así puede corregirlo dentro del mismo turno de construcción. El piloto está apagado por defecto. No añade llamadas de Factory, aunque el aviso y la respuesta pueden consumir contexto y tokens. El agente puede ignorarlo. Solo los resultados independientes de Verify sirven de evidencia.

El proyecto elige sus reglas en la configuración habitual de Ruff. Una tienda puede restringir las dependencias de su dominio y una utilidad pequeña limitarse a errores de Python. Harness ayuda a contrastar los controles declarados. Factory entrega la señal al proveedor que la entiende. No se instala nada en la cuenta del usuario ni en el repositorio de destino.

## Activación explícita del operador

Solo en la configuración global de Factory, fuera del repositorio. Ejemplo ilustrativo para el entorno de ejecución del agente:

```yaml
early_feedback:
  tienda:
    repo_path: /srv/repos/tienda
    check: ruff
    binary: /opt/compass-venv/bin/ruff
```

- El alias identifica la entrada. La selección usa la ruta del repositorio registrado, no la copia temporal de la tarea. Para desactivarlo retirar la entrada global. No se admiten declaraciones en el factory.yaml del producto.
- Usar únicamente herramientas de confianza. En local indicar la ruta absoluta de Ruff del host. En Docker indicar su ruta dentro de la imagen. Se necesita /usr/bin/python3: con el piloto activo, sin él el agente no arranca. La imagen runner lo incluye. Antes de activar en otro entorno comprobar el ejecutable, la versión y los ajustes con una copia desechable.
- El piloto es optativo, únicamente en el constructor con escritura. No cambia el chat, los permisos ni los presupuestos. Antigravity y Codex siguen sin aviso. No se evalúan los comandos de shell declarados en la documentación para generar el aviso.

## Qué probar y qué queda fuera

Sembrar un nombre inexistente, comprobar que el modelo recibe F821 tras editar y que la edición correcta deja de generar ese aviso. Repetir con el piloto apagado. Una edición por shell queda fuera del hook Write/Edit. Se evalúa el archivo completo, así que puede aparecer deuda previa. Se omite F401 durante una edición parcial. La verificación final aplica las reglas ordinarias del producto.

Un diagnóstico solo informa. Un fallo de infraestructura o una edición no cubierta pueden dejar al agente sin aviso. Una regla modificada por el candidato o una supresión local pueden ocultar un error. Proteger los controles pertenece a C. No ampliar a otros proveedores antes de comparar los defectos corregidos a tiempo, avisos inútiles y fallos aún detectados por Verify en encargos reales.

## Ver los avisos de una tarea

El Hilo muestra una línea por cada turno del constructor con el piloto activo, justo antes de su resultado. Por ejemplo: «Avisos durante la edición: 14 comprobaciones en 3 archivos. 3 defectos distintos: 2 desaparecidos en una comprobación posterior y 1 por confirmar». Al abrir la salida completa aparece cada defecto y la lista de comprobaciones en orden.

- **Un defecto se cuenta una vez**: es una regla y su mensaje en un archivo, aunque se repita o cambie de línea. Dos usos del mismo nombre inexistente en un archivo cuentan como uno.
- **Desaparecido** significa que una comprobación completa posterior del mismo archivo ya no lo encontró. No demuestra que el aviso fuera la causa.
- **Por confirmar** significa que seguía en la última comprobación completa, o que no hubo otra. Una comprobación con errores de sintaxis no es completa, porque Ruff deja de buscar lo demás. Verify lo dirá.
- **Sin comprobaciones registradas** significa que el agente no editó archivos cubiertos, los editó por consola o no admite avisos.

La comprobación deja una línea `KBAND_CHECK` en la salida de error del agente. Con el piloto activo, `runner_common.py` aparta las que son eventos válidos antes de buscar errores o cuotas, `core/early_feedback.py` la resume y el orquestador la guarda como `early_feedback`. Ese paso no cuenta como llamada, intento ni evidencia, aunque sí suma en «pasos» y en su media. Si falla cualquier parte solo se pierde el registro. Un proveedor nuevo solo tiene que emitir la misma línea. El agente podría falsificarla: sirve para observar, nunca para decidir.

## Límites de OpenCode

Solo se cubren las herramientas `write` y `edit`. Los modelos que editan con `apply_patch` o desde la consola no reciben aviso. Probado con OpenCode 1.19.6: al actualizarlo, repetir el ensayo de la [spec 84](../../../specs/84-feedback-opencode/spec.md). Su carpeta de configuración debe tener instalado `@opencode-ai/plugin`, o el primer uso intentará descargarlo.

## Ensayo de Claude en la VPS

El 31 de diciembre de 2026 se ejecutó Claude Code 2.1.358 en la imagen runner de Harness a031a41. Se montó solo el binario en lectura durante la prueba. El contenedor usó un directorio temporal, sin red externa ni credenciales. Un servidor local simuló dos ediciones consecutivas. Con B1 activo, Ruff señaló F821 después de escribir `print(missing)` y dejó de avisar tras escribir `print(42)`. Con B1 apagado no hubo aviso en ninguna edición.

Esto valida el transporte. No demuestra que un modelo decida corregir el defecto, que la cuenta esté conectada ni que se ahorren tokens. En el siguiente encargo registrar herramienta usada, diagnóstico, corrección dentro del turno, resultado de Verify y reintentos. Si no hubo edición cubierta o defecto observable, declarar el ensayo inconcluso.
