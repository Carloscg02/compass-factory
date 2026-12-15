# Aceptación funcional · Spec 22

La fábrica ejecuta un programa que observa el resultado solicitado y compara su salida con una expectativa fijada por el operador. El agente puede anunciar éxito y aun así incumplir el criterio. La suite es optativa, se configura por proyecto y funciona con SDD, ODD y compass-odd. No añade llamadas a modelos para evaluar.

## Estado en kband

La [primera política](../../../examples/factory-shadow/README.md) se activa solo en el YAML de control de compass-factory. Verificador externo versionado, montado en solo lectura en Docker. Tres pases de calibración con la instalación de producción, sin escritura en la cola. Ver [qué se ha comprobado y por dónde continuar](../../EVALS-Y-ENTREGA.md).

## Empezar con una prueba reproducible

1. Ejecuta uno de los [pilotos desechables en shadow](#pilotos-desechables-en-shadow) con un candidato válido y sus controles negativos.
2. Elige un defecto real del proyecto. Conserva una versión que lo reproduzca y otra corregida. Escribe una comprobación externa con una observación estable, por ejemplo, que la revisión servida coincida con el artefacto esperado.
3. Configura `acceptance` en el `factory.yaml` de control del proyecto. Empieza en `shadow`, compara cada resultado con una inspección independiente y revisa costes y errores antes de cambiar a `enforce`. Las rutas de este ejemplo representan programas que debes instalar en el verificador.

```yaml
acceptance:
  mode: shadow
  scenarios:
    - id: package
      criterion: El paquete se instala y expone la interfaz pública.
      command: /opt/evals/v1/package
      expected_stdout: "installed"
    - id: deploy
      on_request: true
      criterion: El despliegue de prueba sirve la revisión candidata y conserva los datos.
      command: /opt/evals/v1/deploy
      expected_stdout: "current preserved"
```

El título `Publicar CI [eval:deploy]` activa ambos escenarios desde el móvil, la CLI o una incidencia. Las tareas sin la etiqueta solo ejecutan los básicos. Puedes añadir varias etiquetas. Una referencia desconocida con la suite activa produce un error. Debe haber al menos un escenario básico. El título únicamente selecciona identificadores predefinidos. Elige un coste pequeño para las comprobaciones comunes.

| Modo | Efecto |
| --- | --- |
| `off` | Valor predeterminado. Mantiene el flujo anterior. |
| `shadow` | Observa después de pasar los checks. El resultado queda en Evidencias, sin feedback a los agentes ni veto funcional. |
| `enforce` | Comunica los criterios públicos, exige aprobarlos y vuelve a medir el candidato final antes de entregar. |

El YAML global puede exigir escenarios y modo mínimo. La capa del proyecto puede añadirlos y elevar el modo. En ejecución obligatoria se fija la huella SHA-256 de la política seleccionada en el primer arranque. Un cambio incompatible impide continuar con otra política. Antes de cambiar el YAML, termina las tareas en curso. El contenido de un script externo queda fuera de esa huella. Versiona el verificador y su entorno junto con la política.

## Pilotos desechables en shadow

Cada piloto tiene su propio YAML de control. Con `--title` se ejecutan los escenarios básicos y se añaden los solicitados por etiqueta. Sin título, `factory evals` ejecuta la matriz completa sin escribir en la cola.

| Piloto | Escenarios básicos | Escenario bajo demanda |
| --- | --- | --- |
| [Entrega local](../../../examples/acceptance/README.md) | `service-healthy`, `expected-revision` y `local-witness-preserved` verifican salud, revisión y archivo del operador. | `[eval:repeated-delivery]` publica dos veces en el mismo destino temporal. Espera `release-003 preserved` si sobreviven el testigo y el estado creado entre entregas. |
| [PWA móvil](../../../examples/acceptance-pwa/README.md) | `mobile-login` espera `200 login-ready` con el formulario editable. | `[eval:session-evidence]` comprueba el manifiesto, el acceso con API sintética y el recibo visible sin desbordamiento horizontal. Espera `200 evidence-ready`. |

En entrega, `candidate.py` pasa los cuatro escenarios. `stale.py` falla en revisión y `witness_loss.py` en conservación del testigo. Ambos fallan también al repetir la entrega. `repeat_reset.py` pasa los tres básicos y falla solo en la segunda publicación.

En la PWA, `negative_control.py` conserva los estilos y compara el build original con una copia temporal sin JavaScript. Cada escenario seleccionado debe pasar en el original y detectar la ausencia de JS en la copia en cada repetición. El control lee los recibos y rechaza los fallos parciales y los errores de proceso. Los recibos registran la discrepancia de salida. Para ver el texto exacto usa la [sonda directa](../../../examples/acceptance-pwa/README.md). La [prueba Python](../../../tests/test_acceptance_pilot.py) simula Node. La navegación requiere Chromium real con Vite local, orígenes externos y service worker bloqueados. La caché real y el despliegue en producción quedan fuera de esta prueba.

## Contrato de ejecución

El checker usa `verify_docker` cuando está habilitado y un subproceso local en caso contrario. Cada escenario recibe el directorio candidato como directorio de trabajo y el timeout normal de comandos. Usa comandos literales de confianza. El contrato permite ignorar un salto final de línea, conserva los demás espacios y exige salida exacta con código 0.

- `pass` indica que se observó el resultado esperado.
- `fail` indica una discrepancia o una salida no nula ordinaria. En modo obligatorio el constructor recibe un resumen acotado y se respeta el presupuesto de reintentos del workflow.
- `error` indica una observación inválida, timeout, fallo de ejecución, códigos 125 a 127 o cambio detectado en el árbol durante la suite. Reserva el código 125 para problemas de infraestructura de tu script. En modo obligatorio se bloquea la entrega sin pedir a otro modelo que repare el verificador.

La fábrica almacena criterios, estados, motivos, tiempos y huellas. Los recibos omiten comandos, salida cruda y valor esperado. Los criterios son públicos. No pongas datos privados en ellos. El YAML del repositorio podría ser leído por los agentes. Para independencia real coloca el verificador y las referencias en una imagen de confianza, fuera del alcance de escritura del candidato. Usa destinos temporales, datos sintéticos, limpieza y pruebas repetibles. La suite puede ejecutarse varias veces. Nunca apuntes un escenario repetible a producción.

El pipeline compara instantáneas al inicio y final de cada suite e intenta restaurar cambios detectados. La huella del candidato cubre rutas y bytes de archivos del snapshot Git, incluidos nuevos sin ignorar. Quedan fuera permisos, archivos ignorados, cachés y estado externo. Esta comprobación consume memoria proporcional al tamaño de los archivos. El CLI de calibración usa directamente el directorio indicado, sin snapshot ni restauración. Utiliza copias desechables.

## Auditoría y decisión

Cada auditoría empieza limpia y recibe la evidencia actual. Las mejoras no bloqueantes son recomendaciones. Con la aceptación obligatoria superada, `REQUEST_CHANGES` o `REJECTED` puede motivar una corrección automática si el workflow la permite y se incluye una línea como `BLOCKER: deploy Tras publicar se pierde el fichero testigo` o `BLOCKER: RISK Se pierden datos al repetir la migración`. El formato identifica una objeción, su veracidad sigue requiriendo comprobación.

Un segundo rechazo de esa etapa, un rechazo sin fundamento estructurado, un veredicto ambiguo o una aprobación con `BLOCKER:` dejan la tarea en `AWAITING_APPROVAL`. El worktree se conserva. En Hilo puedes aprobar para pasar a la siguiente etapa o dar feedback para otro ciclo. `ESCALATE_SPEC`, la revisión proporcional de ODD y el control de riesgo siguen su flujo habitual.

En modo obligatorio se repite la aceptación después de consolidar y sincronizar, antes de completar localmente, abrir un borrador, publicar o promover una PR. Cambiar el contenido desde la verificación retira el permiso de fusión automática aunque la suite vuelva a pasar. Los checks ordinarios y la auditoría tienen su propia vigencia. La repetición de aceptación solo prueba los escenarios seleccionados. Un fallo en la entrega final bloquea la publicación y puede dejar la tarea en FAILED. Consulta el [diagnóstico de recuperación](task-retry.md) para elegir la etapa de reintento según la causa.

## Medición y uso con Harness

```bash
factory evals --repo "$CONTROL" --candidate "$CANDIDATE" --repeat 3 --json
factory evals --repo "$CONTROL" --candidate "$CANDIDATE" --title "CI [eval:deploy]"
factory status "$TASK" --db "$DB" --json
factory evals-report --db "$DB" --repo "$CONTROL" --json
```

`evals` permite probar desde cualquier sesión de Harness sin abrir una tarea. Sin `--title` calibra **todos** los escenarios, incluso los opcionales. Devuelve 0 si todo pasa, 1 si hay discrepancias y 2 ante error de evaluación o suite inactiva. No escribe en la cola. En SDD referencia los identificadores en los criterios de aceptación y en ODD en el resultado solicitado. Adjunta el recibo de la ejecución al cierre, conservando el YAML de control fuera del worktree evaluado.

### Trazabilidad explícita en Discovery y calibración `shadow`

Completa manualmente el brief de Discovery (`---DISCOVERY_BRIEF---`) siguiendo la [matriz de cobertura](../../EVALS-Y-ENTREGA.md). Usa esta plantilla para cada criterio.

```markdown
- Criterio: <resultado observable>
  Escenario: <id o [eval:id] | Ninguno (N/A)>
  Evidencia: <salida o recibo esperado en shadow/enforce>
  Cobertura pendiente: <qué aspectos quedan fuera del escenario o requieren revisión manual>
```

Antes de promover una suite de `shadow` a `enforce`, verifica tres repeticiones consistentes por candidato (`factory evals --repeat 3 --json`) y conserva las auditorías independientes (`code_audit` / `review`) como contraste de calibración.

En el pipeline, `verification_evidence.acceptance` contiene la última observación y los `step_runs` con runner `acceptance` guardan los intentos. El informe agrupa por huella y modo. Distingue primer pase, fallo seguido de pase, regresión funcional al entregar, errores y tiempo de los comandos. Un pase posterior puede deberse a intermitencia. Para medir falsos verdes o falsos bloqueos hace falta contrastar con casos etiquetados fuera de la suite. Consulta [investigación y calibración](../../../specs/22-deterministic-acceptance/research.md).
