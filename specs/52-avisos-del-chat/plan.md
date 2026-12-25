# Plan · Spec 52

## Reparto
| Pieza | Qué hace | Archivo |
|---|---|---|
| Envío | Clave propia, firma, dispositivos, último aviso | `adapters/web_push.py` |
| Motor | Dice cuándo terminó una respuesta que nadie miraba | `core/chat.py` |
| Almacén | Tabla `devices` | `adapters/sqlite_chat_store.py` |
| Rutas | `POST devices`, `POST notices`, `POST threads/{id}/seen`, `push_key` en `meta` | `chat_service.py`, `chat_proxy.py` |
| Móvil | Enseña el aviso y abre el hilo | `web/public/push-sw.js` |
| Pantalla | Activar, desactivar y explicar | `useNotices.ts`, `Notices.tsx` |

## Decisiones
- **Aviso vacío**. Cifrar contenido exige la biblioteca `cryptography`; firmar se puede con el `openssl` del sistema. Además, así nada de la conversación sale por ese camino. El móvil pide `POST /api/chat/notices` con su dirección y recibe lo que le falta por enseñar: si estuvo apagado, un solo despertar trae los avisos de varios hilos. Safari retira el permiso si un aviso no enseña nada al momento: a los 3 segundos sin respuesta se enseña un texto general.
- **Lo manda el servicio de chat**, que sigue vivo cuando kband se actualiza.
- **«Nadie mira»** = ninguna página visible lo confirma en 5 segundos (`POST threads/{id}/seen`). Un canal en vivo abierto no lo prueba: el de un móvil que perdió la red sigue abierto muchos minutos. La página cierra el suyo al ocultarse y lo reabre al volver, desde la última revisión.
- **Un envío que falla se repite** a los 5 y a los 60 segundos, salvo que el móvil ya lo haya pedido.
- **Lista de servicios admitidos**: la dirección la da el navegador, y sin lista serviría para hacer peticiones a cualquier sitio desde el servidor.
- **La clave** se crea en la carpeta privada del chat. Si se pierde, cada dispositivo tiene que activar los avisos otra vez. Si solo se pierde la lista de dispositivos, se vuelven a apuntar solos al abrir el chat.
- Sin `openssl` no hay avisos; el resto del chat funciona.

## Seams
Servidor de avisos falso que comprueba la firma con `openssl`; los dos servidores reales; navegador real con un aviso inyectado en su service worker.
