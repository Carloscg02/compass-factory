# 66 · Fallo anterior al cambio

Primer incremento de 3.5 y caso de 4.2, en commit aparte. Reproduce la primera verificación de task-a482b61388: faltaba bwrap también en la base y se pagó otro turno de constructor.

- CA-1 · new-seam-test · Al fallar pytest se repiten solo sus pruebas fallidas sobre un checkout intacto de la base. Otra orden no se repite: podría cambiar las dependencias que comparte con el candidato. No se copian pruebas del candidato.
- CA-2 · new-seam-test · Se distinguen misma causa, causa distinta, fallo exclusivo del candidato, intermitencia e inconcluso. Una prueba que no existe en la base es del candidato. Ante la duda se actúa como hasta ahora.
- CA-3 · new-seam-test · Si todo lo que falla ya fallaba igual en la base y la causa es del entorno (herramienta, módulo o servicio ausente), la tarea se detiene sin otro turno del constructor ni auditoría, conserva el trabajo y recomienda repetir la comprobación. El recibo sigue fallido y no autoriza entrega.
- CA-4 · new-seam-test · Una prueba que ya estaba en rojo puede ser lo que pide el encargo. Si no es del entorno sigue el constructor, avisado de qué fallaba antes, dentro del freno y los topes de siempre.
- CA-5 · new-seam-test · Cubre SDD y ODD. Un error al preparar la base no cambia el resultado de la verificación.

Fuera: reparar la base, repetir solo por intermitencia y añadir el caso al banco de regresiones.
