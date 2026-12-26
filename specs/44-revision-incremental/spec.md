# 44 · Revisión por cambio y auditoría del conjunto final (3.3b)

Hoy cada corrección, aunque sea de una línea, paga otra auditoría de todo el candidato. Esta entrega dirige la revisión a lo que cambió desde el rechazo y conserva una auditoría completa donde el riesgo la exige.

## Criterios

- CA-1 · new-seam-test · Tras una corrección, el Auditor recibe el diff desde la revisión rechazada, los archivos que dependen de lo cambiado y los hallazgos por comprobar. El diff incluye archivos nuevos y borrados.
- CA-2 · new-seam-test · La revisión anterior solo se reutiliza si no han cambiado sus entradas: contrato, base, comprobaciones, política de aceptación y Auditor.
- CA-3 · new-seam-test · La revisión vuelve a ser completa si la corrección toca un verificador, una dependencia o código que no estaba en el candidato revisado, si se rehace el plan, si el operador añade instrucciones o si lo cambiado se usa en demasiados sitios.
- CA-4 · new-seam-test · Las automejoras y los cambios de alto riesgo exigen una auditoría completa y aprobada del candidato final, contra la base y el contrato. Si la última ya lo es, no se paga otra.
- CA-5 · new-seam-test · Si después de esa auditoría cambia el candidato, no se entrega: se repiten los checks y la auditoría, también cuando el cambio aparece mientras una persona aprueba. Una revisión obsoleta tampoco permite la fusión automática. Los documentos que escribe la consolidación no la invalidan.
- CA-6 · new-seam-test · Si no queda saldo para la auditoría final, la tarea se detiene en ese punto y se puede retomar. Un crítico nuevo bloquea también en una revisión por cambio.
- CA-7 · new-seam-test · El banco compara dos correcciones locales y una interacción peligrosa. Detecta el defecto cruzado y mide las líneas revisadas frente al flujo anterior.
- CA-8 · new-seam-test · Si la corrección de un check se interrumpe por cuota, al reanudar el Builder recibe el fallo de ese check.

## Decisiones

- **Una sola llamada en alto riesgo.** Si el cambio va a necesitar la auditoría completa, la corrección se revisa ya en modo completo. Hacer antes una parcial sería pagar dos veces.
- **Ante la duda, completa.** Si falta la revisión anterior, Git no puede calcular la diferencia o el informe es antiguo, se revisa todo.
- **Dependencias por nombre.** Los archivos afectados se buscan por el nombre del módulo cambiado. No detecta una relación que solo exista en los datos o en tiempo de ejecución.
- **Repetición sin volver a consolidar.** Si el candidato cambia después de auditarse, se repiten los checks y la auditoría y se pasa a la puerta de riesgo. Consolidar otra vez podría cambiarlo de nuevo.
- **La auditoría se repite sola una vez por construcción.** Si tampoco así cubre el candidato, la tarea se detiene en `FAILED` y se puede reanudar. Evita un bucle de pago.
- **Aprobar no entrega algo sin auditar.** Si al aprobar hay que resolver un conflicto con la rama principal, la petición se rechaza con 409, la tarea vuelve sola a la auditoría y pide otra aprobación. En un cambio de bajo riesgo sigue bastando la persona.
- **Actualizar con la rama principal.** Un archivo que llega tal cual de la rama principal no invalida la auditoría ni sube el riesgo de la tarea. Uno que cambiaron las dos partes sí, porque es contenido que nadie ha revisado. Se compara con la revisión registrada al sincronizar y no con la referencia local, que un agente puede mover. Un cambio propio que se pierde y deja el archivo como en la rama principal también invalida la auditoría, y su riesgo sigue contando hasta que se audite sin él.
- **Una revisión omitida solo cubre documentos.** Si el flujo omite al Auditor por ser un cambio pasivo, se le llama igualmente cuando la entrega vaya a exigir la auditoría completa. Si después aparece código, no se fusiona solo.
- **Un rechazo sin hallazgos estructurados** lleva a la revisión completa, porque el siguiente Auditor no sabría qué comprobar.
- **El contrato efectivo es parte de la revisión.** Una ampliación autorizada obliga a revisar todo otra vez. Permitir o quitar la fusión automática no, porque no cambia lo revisado.
- **Cambiar de Auditor** hace completa la siguiente revisión, porque el nuevo no ha visto el conjunto. No invalida una auditoría ya aprobada. Mientras una persona decide, los ajustes pueden cambiar sin coste: al aprobar solo cuenta si cambió el candidato.
- **La decisión humana prevalece.** Si una persona acepta un candidato que el Auditor discute, no se repite la auditoría. Tampoco se fusiona solo.
- **El trabajo asistido no es alto riesgo por sí mismo.** Espera a una persona, pero no exige la auditoría completa.
- **Los checks no cambian.** La suite completa se sigue ejecutando tras cada corrección. Es la red que cubre las regresiones fuera de la revisión.
- **Pedir otra auditoría a mano** siempre la ejecuta, aunque la anterior siga vigente.

## Registro de Cobertura Pendiente

- No se mide cuánto ahorra con modelos reales. Las cifras son líneas presentadas al Auditor, no dinero ni tokens.
- Un flujo sin etapa de auditoría, como `odd-no-rdd`, no puede exigirla. Un cambio de alto riesgo espera allí a una persona, como hasta ahora.
- Si `master` avanza sin tocar los mismos archivos, no se revisa cómo se combinan los dos cambios. Lo cubren los checks de la PR.
- Las tareas auditadas antes de esta versión no tienen alcance guardado. Si son de alto riesgo y aún no han llegado a la puerta de riesgo, pagan una auditoría más. Las que ya esperaban aprobación se aprueban como antes.
- Si un agente fusiona la rama principal por su cuenta y devuelve un archivo ajeno a un valor anterior, una auditoría completa hecha antes de sincronizar se da por vigente aunque no nombre ese archivo. Ya ocurría antes de esta spec. La persona que aprueba ve el diff de la PR. Conviene cerrarlo antes de permitir fusiones autónomas (3.9b).
- El Auditor puede leer otros archivos del repositorio. La revisión por cambio orienta su trabajo, no lo limita.
