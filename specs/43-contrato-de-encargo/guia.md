# Cómo preparar un encargo

No hace falta escribir nada especial. Cuéntale la idea a Discovery y prepara el contrato en la misma respuesta. Al pulsar **Lanzar a fábrica**, kband enseña el resultado, cómo se comprueba, las decisiones, el alcance, el presupuesto y la entrega.

- **Lanzar.** Basta con una frase. Lo que falte (criterios, pruebas o alcance) lo propone la fábrica al planificar, y ese encargo nunca se fusiona sin ti. Congela lo que ves. Si alguien cambió la ficha mientras la leías, kband avisa y no lanza nada.
- **Lanzar sin fusión automática.** Solo aparece si el proyecto permite fusionar cambios de bajo riesgo sin preguntarte.
- **Decisiones.** Se contestan en esa misma pantalla. Si dejas una en blanco, la tarea se detiene antes de construir y te la pregunta.
- **Hay que corregirlo.** Solo aparece si algo no se puede usar, por ejemplo una ruta mal escrita.
- **Detalles.** Las rutas, los identificadores y el tipo de prueba están en «Ver y editar los detalles».

Lanzar autoriza a trabajar, no a fusionar. Factory y Harness siempre piden tu aprobación de la revisión exacta.

Lo que ves al lanzar es el máximo: si después suben las llamadas permitidas, se activa la entrega por PR o la fusión automática, ese encargo no cambia. Si bajan, sí. Para darle más llamadas usa `factory budget-grant`.

Si aprobaste una tarea y después aparece un archivo fuera de lo acordado o cambia uno que ya habías aceptado, te lo dice y espera. En kband pulsa «Recargar revisión» y aprueba de nuevo. En Telegram usa los botones del último mensaje. En la terminal, añade `--revision` con la que indica el aviso. Un botón antiguo no vale.

Si cancelas una tarea, para relanzar la ficha ábrela y confirma otra vez.

Desde Telegram, la terminal o una incidencia de GitHub la tarea sale siempre asistida.

## Dividir un encargo grande

Si el trabajo tiene resultados que se pueden comprobar por separado, Discovery propone dividirlo y dice qué criterios conserva cada parte. Al aceptarlo, cada parte hereda las prohibiciones y las preguntas pendientes, y se confirma por separado. Si un criterio esencial se quedara fuera, no se crea nada y kband lo nombra. Si en la conversación cambió algo de la ficha, kband te dice qué y no divide todavía: pulsa «Guardar en Backlog» para sustituir la ficha por lo conversado, o pide a Discovery que mantenga lo que decía.

## Escribirlo a mano

Una ficha puede llevar el borrador en un bloque. Es opcional y no concede nada hasta que lo confirmas en kband.

````markdown
```contrato
version: 2
resultado: el informe se descarga en CSV desde el móvil
criterios:
  - id: CA-1
    texto: el archivo contiene una fila por venta
    prueba: new-seam-test
    objetivo: tests/test_export.py
    esencial: sí
decisiones:
  - pregunta: ¿Qué separador se usa?
    respuesta: coma
alcance:
  permitir: [src/export/, tests/test_export.py]
  prohibir: [src/export/claves.py]
dependencias: []
```
````

- Solo valen esos campos. Con uno desconocido o mal escrito se descarta el bloque entero y kband dice por qué.
- `prueba` admite `existing-test`, `new-seam-test`, `visual-check`, `manual-only` o `invariant:<id>`.
- Las rutas son relativas y sin comodines. Una carpeta incluye lo que contiene. Lo prohibido manda sobre lo permitido.
- Una pregunta sin respuesta queda pendiente. Lo que escribas fuera del bloque orienta a los agentes, pero no es un permiso.
