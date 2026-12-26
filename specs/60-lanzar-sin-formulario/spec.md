# 60 · Lanzar sin rellenar un formulario

La pantalla de la [spec 43](../43-contrato-de-encargo/spec.md) pedía criterios, tipos de prueba y rutas a quien lanzaba una ficha sin pasar por Discovery. Ese trabajo es de la fábrica.

## Criterios

- CA-1 · new-seam-test · Una frase basta. «Lanzar» funciona aunque falten resultado, criterios, pruebas, alcance o respuestas.
- CA-2 · new-seam-test · Solo frena lo que no se puede usar: una ruta inválida, un criterio sin texto o sin identificador, una forma de comprobar desconocida, un identificador repetido o una ruta permitida y prohibida a la vez. El mensaje dice qué corregir.
- CA-3 · new-seam-test · La fase de spec recibe la lista de lo que falta y la orden de resolverlo con el código. No pregunta por rutas, pruebas ni decisiones técnicas.
- CA-4 · new-seam-test · Lo que la persona sí escribió se sigue cumpliendo. Un criterio esencial sin prueba conserva su texto. La fábrica elige la prueba y, si no lo hace, lo mira una persona.
- CA-5 · new-seam-test · Un encargo incompleto nunca se fusiona solo. Uno completo se confirma al lanzarlo, como antes con «Confirmar y lanzar».

## Decisiones

- **Un botón.** Si el proyecto permite la fusión automática aparece otro, «Lanzar sin fusión automática».
- **El alcance vacío no concede fusión autónoma.** Lanzar sin rutas permite trabajar en cualquier archivo. Fusionar solo sigue exigiendo un encargo completo. En Factory y Harness decide siempre una persona.
- **Las preguntas de producto en blanco** se hacen antes de construir, como ya ocurría.
- **La fábrica no confirma por la persona.** Lo que propone queda en la spec y en la PR. No amplía permisos.

## Registro de Cobertura Pendiente

- No se comprueba con un modelo real si la spec completa bien los huecos.
- Un encargo lanzado sin alcance no avisa si toca archivos inesperados. Los ven el Auditor y quien aprueba.
