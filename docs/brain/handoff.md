# Relevo de kband · 1 de enero de 2027, 13:30 UTC

[Rumbo y prioridades](ejecucion-bloques-3-4.md#preparación-y-aprendizaje-sin-nuevas-fases) · [Principios para simplificar](ejecucion-bloques-3-4.md#cinco-pasos-antes-de-añadir-nada) · [Backlog](backlog.md) · [Historial hasta la 80](historial-hasta-80.md)

## Dónde estamos

- **Desplegado:** `03f6e15` (specs 84 a 87) en `master` y en la VPS. Web y worker activos.
- **Hecho en local, sin subir:** [spec 88](../../specs/88-cerrar-fallos-corregidos/spec.md), rama `claude/84-feedback-opencode` en `/home/carlos/kband-factory-83`. 2528 pruebas y Ruff correctos. La primera auditoría pidió cambios (1 MAJOR, 6 MINOR); están aplicados y **falta repetir la auditoría**. Carlos autorizó el 1 de enero subirla, desplegarla y relanzar la tarea desde la revisión.
- **Tarea parada, no en marcha:** `task-45169902be` «Comprobar disponibilidad de agentes antes de iniciar una tarea», ODD, `FAILED` en `review`. Verify pasó entero (23 min) y Gemini aprobó. kband descartó la aprobación porque el código corregido había cambiado de línea. El trabajo está intacto en su copia. Lleva 13 de 17 llamadas.

## Para retomarla

1. Auditar la 88 en solo lectura. Si aprueba, subir a `master` y esperar al despliegue automático (unos 10 min). No subir con una tarea en marcha o en cola.
2. Comprobar que la versión nueva está activa y que web y worker responden.
3. Relanzar **solo `review`**, desde la web o con `factory retry task-45169902be --stage review`. Antes, `--diagnose`. Sin la 88 vuelve a fallar. Con ella, el informe real ya guardado se acepta en una reproducción local.
4. Revisar el resultado antes de que Carlos apruebe. Sugerencias abiertas del revisor: comprobar también el refutador, permisos de la carpeta temporal en Docker y una prueba de compatibilidad más fuerte.
5. Después Carlos lanza `bl-843bac7388`, el límite único de llamadas. Toca los mismos archivos.

## Qué se aprendió con esta tarea

| Parada | Causa | Arreglo |
|---|---|---|
| Informe del revisor ilegible | Se exigían dos líneas exactas | [86](modules/audit-findings.md#texto-alrededor-del-informe) |
| 109 min y tope agotado | El constructor no tenía las dependencias de Verify y cada corrección empezaba de cero | [87](../../specs/87-corregir-en-la-misma-conversacion/spec.md) |
| Aprobación descartada | La corrección debía estar en la misma línea | 88, sin desplegar |

Dos de las tres fueron reglas de la fábrica, no del código entregado. Ninguna auditoría había podido cerrar todavía un fallo anterior en producción.

## Configuración de la VPS

- `docker.image` apunta a `compass-factory-verify:latest`, igual que Verify. Solo se lee al arrancar: tras cambiarla hay que reiniciar el worker. Se reinició el 1 de enero a las 12:57 UTC y **ningún turno la ha estrenado**.
- Topes: 10 llamadas por tarea y 300 al mes. Avisos de Ruff activos solo en compass-factory. Copias previas: `factory.yaml.bak-antes-87`, `.bak-antes-limites` y `.bak-antes-84`.
- No reiniciar worker y web a la vez con una tarea en marcha: la web espera al worker.
- Disco: 18 GB libres de 45. Una imagen sin nombre de 3,7 GB (`9b7b3a2fc2f5`) no se usa. Borrarla necesita el sí de Carlos.
- La credencial de GitHub caduca el 30 de enero de 2027. [Cómo renovarla](../../deploy/README.md).

## Fichas en la PWA

- `bl-843bac7388` · P1 · Un único límite de llamadas por tarea. La siguiente.
- `bl-b1fde58679` · P2 · Repartir las pruebas entre dos procesadores. Antes, Carlos amplía la VPS a 2 CPU.
- `bl-a029e2aadd` · P2 · Un entorno por proyecto, el mismo para los agentes y Verify.
- `bl-6d99584dff` · P2 · Investigar si conviene borrar y reinstalar entornos sin uso. Solo informe.
- `bl-cfa798006f` · P2 · Empaquetado universal. Casi sustituida por `bl-a029e2aadd`. Carlos decide si se archiva.

Pendiente sin autorizar: la nota de reintento se corta a 500 caracteres sin avisar. C y D tampoco están autorizadas.

## Límites

Carlos aprueba cada revisión de Factory y Harness antes de fusionar o desplegar. No lanzar tareas ni cambiar la configuración sin su permiso. Constructor DeepSeek con OpenCode y revisor Gemini con Antigravity. Claude no está preparado en la VPS por decisión suya. Conservar los árboles y registros de task-ed2d6e15dd y task-a482b61388: no relanzarlos ni registrar su resolución.
