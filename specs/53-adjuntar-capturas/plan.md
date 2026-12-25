# Plan · Spec 53

## Recorrido
1. El móvil reduce la imagen y la sube: `POST /api/chat/images`, los bytes tal cual. Recibe un `id`.
2. El mensaje lleva `images: [id]`. El servicio las une al hilo en la misma operación que guarda el mensaje.
3. El motor las manda al agente como bloques `image` de ACP, detrás del texto.
4. `GET /api/chat/images/{id}` las enseña en el hilo.

## Decisiones
- **Subir antes de enviar**: el mensaje sigue siendo pequeño, se reintenta sin repetir la subida y el borrador sobrevive a que iOS descarte la página.
- **Dentro de `chat.db`** (tabla `images`): se guardan y se borran en la misma operación que el hilo, con el mismo borrado seguro.
- **El modelo**: opencode anuncia que admite imágenes aunque su modelo no las vea (comprobado con `big-pickle`: contesta con un error inventado como si estuviera en la captura). `opencode models --verbose` dice cuáles sí. Se cambia con `session/set_config_option`, solo en los hilos con imágenes y solo a modelos de coste cero.
- **Topes**: 1,5 MB por imagen y 300 MB en total. Una captura sencilla de móvil sale en unos 100 KB.
- Al agente sin memoria se le reenvían como mucho las 4 últimas.

## Contratos
| Quién | Qué cambia |
|---|---|
| `POST images` | `Content-Type: image/jpeg`, `image/png` o `image/webp` → `{id}` |
| Mensajes e hilos nuevos | `images: [id]`, hasta 4; con ellas `text` puede ir vacío |
| `meta.agents[]` | `images: true` si ese agente puede verlas |
| Mensaje guardado | `data.images: [id]` |
| Nota nueva | `data.reason = "sees"`, `data.model` |
