# Plan técnico

Base local 4030762. ADR 0001 y 0002. Mantener el dominio independiente de adaptadores. La tarea de límites de llamadas se integra por separado.

1. Entrada del planificador. Reutilizar la validación acotada del contrato de core/contract.py y la semántica de core/criteria.py. Evitar importaciones circulares y analizadores YAML paralelos. Reconocer solo declaraciones de criterios inequívocas. El contrato de lanzamiento conserva su precedencia y la variante de compatibilidad no concede autoridad sobre decisiones, alcance ni permisos.
2. Mantener la lectura de Markdown para documentos y ejemplos. Revisar la composición del prompt, el paso de plan a construcción y la unión con los criterios previos. Tocar el orquestador solo donde sea imprescindible. Preferir la ruta existente de validación, cobertura, persistencia y riesgo.
3. Verificar por los resultados públicos del flujo ODD y el lector de criterios. El lector detecta errores de formato, pero no acredita ejecución. El flujo comprueba propagación, test citado y ausente mediante recibos de Verify, pero no el DOM. Mantener el modelo de evidencia, sin migración.
4. Ejecutar regresiones de contrato, SDD, ODD, evidencias y reglas de riesgo. Auditoría independiente sobre el diff exacto. Antes de integrar con la futura entrega del presupuesto, repetir las comprobaciones sobre la base combinada.

## Caso observado reducido

En la salida de explore apareció este formato, sin IDs. Había cuatro filas esenciales y una manual. El contrato de la ficha no contenía criterios estructurados. Tanto el lector del encargo como el lector de Markdown devolvieron cero criterios sobre el texto original.

### Criteria Verification Contract
```yaml
contrato:
  criterios:
    - texto: "Una importación de adaptadores desde el dominio recibe TID251."
      esencial: sí
      prueba: new-seam-test
      objetivo: "tests/test_architecture_lint.py::test_core_import_of_adapter_triggers_tid251"
    - texto: "Observar si un modelo real corrige la infracción."
      esencial: no
      prueba: manual-only
      objetivo: ""
```

### Registro de Cobertura Pendiente

La reacción del modelo se observa en otro encargo.

El nombre propuesto para pytest no llegó a existir en la entrega. Conservarlo como ausente si el constructor escribe otro test. No sustituirlo por coincidencias parciales. La prueba positiva necesita un test que coincida exactamente.

## Ajuste tras la auditoría 7

El objetivo YAML de una prueba identifica una sola prueba. Conservar su origen al guardar y recuperar evidencia para usar el identificador completo hasta el recibo. Reservar la extracción de citas desde prosa para Markdown y evidencia histórica. Si el identificador no se puede interpretar entero, impedir que se acredite otra prueba. No ampliar listas de signos de puntuación. Mantener el formato anterior legible sin migrar la base de datos.

Un ID generado nunca acredita que se haya resuelto una incidencia anterior. Solo una corrección explícita en una etapa posterior puede retirarla.
