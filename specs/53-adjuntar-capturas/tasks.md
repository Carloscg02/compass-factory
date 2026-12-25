# Tareas · Spec 53

- [x] T1 · Guardar, unir al hilo, borrar y limpiar (CA-1, CA-6, CA-7)
  - **Prueba Observada**: `pytest tests/test_chat_images.py` → 20 pasan. El contenido de la imagen no queda en `chat.db` tras borrar el hilo.
- [x] T2 · Modelo que ve imágenes, memoria perdida y parada (CA-1, CA-3, CA-5)
  - **Prueba Observada**: mismo archivo. Las 24 mutaciones, y otras 15 tras la auditoría, se detectan; una de ellas, el tope de los mensajes, en `test_chat_proxy.py`.
- [x] T3 · Adjuntar, pegar, quitar, reenviar y ampliar (CA-2, CA-4, CA-8)
  - **Prueba Observada**: `vitest run chatImages` → 21 pasan.
- [x] T4 · Recorrido en navegador (CA-1, CA-2, CA-4, CA-8)
  - **Prueba Observada**: `playwright test chat-images` → 6 pasan a 375 y 1280 px, en claro y oscuro. Una foto con lugar oculto llega sin él. Capturas revisadas.
- [x] T5 · Ensayo con opencode real (CA-9)
  - **Prueba Observada**: leyó «Error E-4471: la tarjeta terminada en 8820 ha caducado» en 6,6 s, cambiando de `big-pickle` a `hy4-flash-free`, y contestó «8820» a la pregunta siguiente.
- [x] T6 · Suite completa, auditoría independiente y cerebro
  - **Prueba Observada**: suite Python completa sin fallos y `playwright test` → 159 pasan, 1 saltada ajena. Auditoría independiente: `APPROVED` en la tercera pasada, tras corregir tres fallos con prueba.
