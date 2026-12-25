# Spec 53 · Enseñar capturas al agente

Base: rama `claude/52-avisos-en-el-movil`.

## Problema
Desde el móvil, lo más rápido para contar un fallo es una captura. Hoy hay que describirla con palabras.

## Solución
Adjuntar hasta 4 imágenes a un mensaje. El agente las ve junto con el texto, y se quedan en el hilo.

## Criterios (binarios, observables)

- **CA-1** · Un mensaje puede llevar hasta 4 imágenes, con texto o sin él, al empezar un hilo o dentro de uno. El agente las recibe. Vehículo: `new-seam-test`.
- **CA-2** · Antes de salir del móvil se reducen y pierden sus datos ocultos, como el lugar de la foto. Vehículo: `new-seam-test`.
- **CA-3** · Si el modelo en uso no ve imágenes, ese hilo pasa a uno gratuito que sí, y se dice cuál. Si no hay ninguno, se dice; el agente nunca contesta como si las hubiera visto. Vehículo: `new-seam-test`.
- **CA-4** · Reintentar, reenviar, editar un envío fallido o recargar la página no pierde las imágenes ni las duplica. Vehículo: `new-seam-test`.
- **CA-5** · Un agente que perdió su memoria recibe otra vez las últimas imágenes. Vehículo: `new-seam-test`.
- **CA-6** · Borrar el hilo borra sus imágenes. Las que se subieron y no se enviaron se borran al día siguiente. Vehículo: `new-seam-test`.
- **CA-7** · Solo se aceptan JPEG, PNG y WebP reales, con un tope por imagen y otro para el conjunto. Solo las ve quien tiene sesión. Vehículo: `new-seam-test`.
- **CA-8** · Se ve bien a 375 y 1280 px, en claro y oscuro, y una imagen se puede ampliar. Con un servicio de chat anterior no se ofrece adjuntar. Vehículo: `visual-check`.
- **CA-9** · Un agente real lee lo que pone en una captura. Vehículo: `existing-command`, ensayo local.

## Fuera de alcance
Documentos y vídeos; guardar la captura en una ficha del backlog; que el agente devuelva imágenes; elegir el modelo a mano.

## Registro de Cobertura Pendiente
- Elegir una foto en un iPhone real.
- Si se pierde la respuesta al crear un hilo y luego se cambia el texto, la imagen ya es de aquel hilo: se pide adjuntarla otra vez.
- Si una imagen termina de subir después de borrar su hilo, queda su identificador en el navegador; la imagen se borra al día siguiente.
- Los modelos gratuitos cambian: la lista se pregunta a opencode, no está escrita en kband, salvo el orden de preferencia.
