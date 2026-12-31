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
- Usar únicamente herramientas de confianza. En local indicar la ruta absoluta de Ruff del host. En Docker indicar su ruta dentro de la imagen. Se necesita /usr/bin/python3. Antes de activar en otro entorno comprobar el ejecutable, la versión y los ajustes con una copia desechable.
- El piloto es optativo, únicamente en el constructor con escritura. No cambia el chat, los permisos ni los presupuestos. Antigravity y Codex siguen sin aviso. No se evalúan los comandos de shell declarados en la documentación para generar el aviso.

## Qué probar y qué queda fuera

Sembrar un nombre inexistente, comprobar que el modelo recibe F821 tras editar y que la edición correcta deja de generar ese aviso. Repetir con el piloto apagado. Una edición por shell queda fuera del hook Write/Edit. Se evalúa el archivo completo, así que puede aparecer deuda previa. Se omite F401 durante una edición parcial. La verificación final aplica las reglas ordinarias del producto.

Un diagnóstico solo informa. Un fallo de infraestructura o una edición no cubierta pueden dejar al agente sin aviso. Una regla modificada por el candidato o una supresión local pueden ocultar un error. Proteger los controles pertenece a C. No ampliar a otros proveedores antes de comparar los defectos corregidos a tiempo, avisos inútiles y fallos aún detectados por Verify en encargos reales.

## Ver los avisos de una tarea con OpenCode

El aviso va dentro de la respuesta de la herramienta, así que queda en el registro en vivo de la tarea. Buscar «Corrige solo los defectos introducidos por esta edicion» y comparar con la edición siguiente del mismo archivo y con el lint de Verify. Si aparece «No se pudo ejecutar la comprobacion temprana», el agente trabajó sin aviso en esa edición.

Solo se cubren las herramientas `write` y `edit`. Los modelos que editan con `apply_patch` o desde la consola no reciben aviso. Probado con OpenCode 1.19.6: al actualizarlo, repetir el ensayo de la spec 84. Su carpeta de configuración debe tener instalado `@opencode-ai/plugin`, o el primer uso intentará descargarlo.
