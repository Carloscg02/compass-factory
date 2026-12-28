# 65 · Hallazgos conservados y pruebas ausentes

Primer incremento de 3.4 sobre e880e8b. Reproduce sin modelos ni red el informe de task-a482b61388 y el recibo vacío de explore. No cambia topes, el freno de revisión, el permiso de fusión ni la tarea remota.

## Auditoría

- CA-1 · new-seam-test · Un REQUEST_CHANGES coherente con bloqueos válidos conserva esos bloqueos aunque `verified` traiga filas ajenas, repetidas o incompletas. Las filas descartadas quedan anotadas con su motivo y el texto original se guarda. Vuelve al constructor con el hallazgo, sin otra auditoría.
- CA-2 · new-seam-test · Si se descarta alguna fila no se cierra ni se cambia ningún hallazgo anterior, y la siguiente auditoría es completa. Una aprobación con filas ajenas sigue inconclusa. Un informe con filas descartadas no pasa por el refutador: sus bloqueos van al constructor.
- CA-3 · new-seam-test · Contradicción, bloqueo defectuoso, escenario ambiguo, bloqueo escrito dentro de `verified`, truncado e interrupción siguen inconclusos. Los bloqueos legibles se muestran como «sin confirmar». No pasan a pendientes ni al constructor.
- CA-4 · new-seam-test · Una resolución válida sin filas sobrantes cierra como antes. El freno sigue contando igual un hallazgo sin verificar.
- CA-5 · new-seam-test · El resumen, el error y kband distinguen auditoría inconclusa de petición de cambios. El reintento recomienda repetir la auditoría y no el constructor. Cubre SDD y ODD.

## Pruebas ausentes

- CA-6 · new-seam-test · Sin comprobaciones ejecutadas el recibo no afirma que pasaron. Se distinguen ausencia, fallo y éxito. Un recibo histórico con `all_checks_passed=true` y cero comprobaciones se lee como ausencia.
- CA-7 · new-seam-test · Datos vacíos, caducados, de otra revisión o sin huella no habilitan la fusión automática, tampoco al reintentar solo la entrega. Unas comprobaciones de otra revisión solo valen si una auditoría habilitada cubre ambas. Consolidar solo documentación después de auditar no rompe esa cobertura. Cubre SDD y ODD. La revisión y la aprobación humanas siguen disponibles.
- CA-8 · new-seam-test · Guardar criterios en explore no exige pruebas de producto y se presenta como pendiente, no como fallo.

## Fuera

Vincular cada criterio con su aserción, reparar un informe truncado y contrastar el fallo de verify con la base. Siguen en 3.4, 3.5 y 4.2.

## Registro de Cobertura Pendiente
Todos los criterios tienen prueba automatizada, sin modelos reales. Falta medir con qué frecuencia llegan informes con filas sobrantes.
