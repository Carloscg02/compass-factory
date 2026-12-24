# Spec 40 · Chat de solo lectura dentro de kband (fase A)

Base: `origin/master` `a51637d`. Diseño de partida: [ADR 0004](../../docs/brain/decisions/0004-agent-chat-and-model-gateway.md) y prototipo `labs/chat` de la rama `claude/chat-lab`.

## Problema
Para preguntar algo sobre un repositorio hay que abrir una sesión de Discovery, que espera la respuesta completa sin mostrar avance, o salir de kband y usar la herramienta de un proveedor concreto. No existe un chat en vivo, propio e independiente del agente.

## Solución
Un **servicio de chat aparte** (`factory chat-serve`) guarda los hilos y ejecuta el agente encerrado en solo lectura. kband (`factory serve`) es la única entrada: comprueba la sesión y reenvía `/api/chat/*` al servicio. La PWA añade el espacio **Chat**.

Va aparte porque cada despliegue reinicia kband y cortaría las respuestas en curso, y porque el agente debe correr con un usuario sin acceso a los datos de la fábrica.

## Criterios (binarios, observables)

- **CA-1** · Una respuesta llega por trozos mientras se escribe y queda guardada entera: texto, herramientas usadas y motivo de fin. Vehículo: `new-seam-test`.
- **CA-2** · Repetir un envío con el mismo `client_id` (crear hilo o mandar mensaje) no crea otro hilo ni otro mensaje. Vehículo: `new-seam-test`.
- **CA-3** · Con cortes de conexión en momentos arbitrarios, el cliente que reanuda desde su última revisión termina con exactamente el mismo contenido que el servidor. Vehículo: `new-seam-test`.
- **CA-4** · Cancelar, agente mudo, agente caído y reinicio del servicio cierran el turno con su motivo, conservan lo escrito y permiten seguir el hilo. Un fallo al guardar tampoco deja el chat bloqueado. Si el agente perdió su sesión, continúa con el historial de kband. Vehículo: `new-seam-test`.
- **CA-5** · El agente no puede modificar el repositorio ni ver los archivos, el entorno o los procesos del servidor; la configuración que traiga el repositorio se ignora; nada de lo que el agente escribe se ejecuta fuera de la jaula; toda petición de permiso se rechaza; `chat.db` no guarda los datos en bruto de las herramientas. Vehículo: `new-seam-test`.
- **CA-6** · Con el máximo de agentes ocupado, otro hilo recibe un aviso (429) sin guardar el mensaje; un agente ocioso se cierra y cede su sitio. Vehículo: `new-seam-test`.
- **CA-7** · El servicio no arranca sin un token de al menos 32 caracteres ni fuera de `127.0.0.1`/`::1`, y rechaza toda petición sin ese token salvo `/api/health`, que solo dice que está vivo. Vehículo: `new-seam-test`.
- **CA-8** · Por kband: sin sesión, 401; solo pasan las rutas conocidas del chat; el token interno nunca llega al navegador; los trozos se reenvían sin acumularse; con el servicio caído, 503 con un mensaje claro y el resto de kband sigue igual. Vehículo: `new-seam-test`.
- **CA-9** · Sin `COMPASS_CHAT_URL`, kband se comporta como antes: no aparece el espacio Chat. Vehículo: `new-seam-test`.
- **CA-10** · La pantalla cubre sus cuatro estados, conserva al salir o recargar tanto el borrador como un mensaje sin confirmar, ofrece reenviarlo sin duplicarlo y no desborda a 375 ni 1280 px, en claro y oscuro. Vehículo: `new-seam-test` y `visual-check`.
- **CA-11** · Una pregunta real a opencode, desde la pantalla de kband, se responde leyendo el repositorio. Vehículo: `manual-only`.

## Fuera de alcance
Fichas del backlog (fase B), lanzar tareas (C), preguntar por tareas (D), editar (E), puerta de modelos (2.5), más agentes que opencode, borrar o buscar hilos, instalación en el VPS.

## Registro de Cobertura Pendiente
- El agente comparte la red del equipo: alcanza los puertos locales. kband y el servicio exigen token; con `--insecure-dev` no hay esa protección y se avisa al arrancar.
- opencode guarda sus propias sesiones, con lo que haya leído, en `agent-home`. Falta decidir cuánto se conservan.
- iPhone real: fluidez con wifi y datos, y vuelta tras bloquear la pantalla.
- Convivencia con una tarea de la fábrica en marcha.
- Quién actualiza la copia del repositorio que lee el agente: en esta fase, el operador.
- Las pruebas de navegador con el servicio real necesitan Python y no corren en la CI actual, igual que el resto de Playwright.
