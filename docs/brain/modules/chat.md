# Módulo Vertical: `chat` (`Spec 40`, `Spec 41`, `Spec 50`, `Spec 51`, `Spec 52`, `Spec 53`, `Spec 54`, `Spec 55`, `Spec 56`, `Spec 57`, `Spec 59`, `Spec 61`, `Spec 64`)

> **Specs de referencia**: [40 · chat de solo lectura](../../../specs/40-chat-en-kband/spec.md), [41 · fichas desde el chat](../../../specs/41-fichas-desde-el-chat/spec.md), [50 · asistente de proyectos](../../../specs/50-asistente-de-proyectos/spec.md), [51 · buscar, renombrar y borrar](../../../specs/51-gestionar-conversaciones/spec.md), [52 · avisos](../../../specs/52-avisos-del-chat/spec.md), [53 · capturas](../../../specs/53-adjuntar-capturas/spec.md), [54 · agentes y presupuesto](../../../specs/54-agentes-y-presupuesto-del-chat/spec.md), [55 · conectar agentes](../../../specs/55-conectar-agentes/spec.md), [56 · sin tope y con elección de modelo](../../../specs/56-sin-limite-y-modelos/spec.md) y [57 · cambiar código](../../../specs/57-editar-codigo/spec.md)

Chat en vivo sobre un repositorio o sobre cualquier otra cosa, con hilos propios de kband e independiente del agente. Solo lee, salvo en los hilos en que la persona permite cambiar código en una copia. Desde un hilo se discute una ficha del backlog, se actualiza o se crea otra.

**[Filtro por proyecto](../../../specs/64-filtro-proyecto/spec.md).** En la lista de hilos, elige Proyecto para restringir la lista y la búsqueda. Todos los proyectos vuelve a incluir las conversaciones generales. El filtro se guarda solo en la vista y se pierde al recargar o si desaparece el proyecto. No cambia el hilo abierto ni la API. El selector usa las conversaciones recientes disponibles (hasta 200) y filtra las coincidencias que devuelve la búsqueda (hasta 50). No implica una búsqueda exhaustiva en el histórico.

```
PWA ──/api/chat/*──▶ factory serve ──127.0.0.1 + token──▶ factory chat-serve ──ACP──▶ agente en bwrap
```

## Piezas
- [`core/chat.py`](../../../src/compass_factory/core/chat.py): turnos, límites, cancelación, reanudación y difusión. Un solo bucle asyncio; los métodos sin `await` son atómicos y el motor depende de ello.
- [`ports/chat.py`](../../../src/compass_factory/ports/chat.py): contratos del almacén y del proceso del agente.
- [`adapters/sqlite_chat_store.py`](../../../src/compass_factory/adapters/sqlite_chat_store.py): `chat.db` propia, separada de `factory.db`.
- [`adapters/acp_process.py`](../../../src/compass_factory/adapters/acp_process.py) y [`adapters/chat_agents.py`](../../../src/compass_factory/adapters/chat_agents.py): cliente del Agent Client Protocol y jaula.
- [`adapters/chat_service.py`](../../../src/compass_factory/adapters/chat_service.py): API y SSE. [`adapters/chat_proxy.py`](../../../src/compass_factory/adapters/chat_proxy.py): entrada desde kband.
- [`adapters/chat_net.py`](../../../src/compass_factory/adapters/chat_net.py): única salida de la jaula. [`adapters/chat_work.py`](../../../src/compass_factory/adapters/chat_work.py): copias. [`adapters/chat_deliver.py`](../../../src/compass_factory/adapters/chat_deliver.py): de los cambios al PR.
- [`core/chat_draft.py`](../../../src/compass_factory/core/chat_draft.py): formato en que el agente lee y escribe una ficha.
- [`adapters/chat_cards.py`](../../../src/compass_factory/adapters/chat_cards.py): une chat y backlog. Es lo único que conoce los dos.
- [`core/project_state.py`](../../../src/compass_factory/core/project_state.py) y [`adapters/chat_state.py`](../../../src/compass_factory/adapters/chat_state.py): lo que kband sabe de tareas y backlog, en texto, junto a cada mensaje.
- [`web/src/features/chat/`](../../../web/src/features/chat/): pantalla. `threadStore.ts` vive fuera de React y pinta una vez por fotograma.

## Reglas que no se ven en el código
- **Reanudación**: cada cambio toma la siguiente revisión global. El cliente pide lo posterior a N y recibe elementos completos. Los `offset` cuentan unidades UTF-16, como JavaScript.
- **Lo que impide escribir es la jaula**, no los permisos del agente. Añadir un agente exige pasarlo por `jail()`.
- **`chat.db` solo guarda etiquetas de las herramientas**, nunca su entrada ni su salida: pueden llevar secretos del repositorio. La etiqueta la pone cada agente: Antigravity usa la orden que ejecuta, y de Claude se guarda solo para qué es. opencode sí conserva sus sesiones completas en `agent-home`; borrarlo es seguro, los hilos continúan con el historial de kband.
- **El servicio no ejecuta nada sobre carpetas que el agente pueda escribir.** El paquete de opencode se prepara en `opencode-config`, que la jaula ve en solo lectura. npm obedece al `.npmrc` que encuentre: hacerlo en `agent-home` permitía salir de la jaula.
- **La configuración del repositorio se ignora** (`OPENCODE_DISABLE_PROJECT_CONFIG`): puede traer plugins, que son código, y permisos más amplios.
- **Los agentes en JavaScript parten emojis por la mitad.** Todo texto suyo pasa por `clean()` antes de guardarse; SQLite rechaza las mitades.
- **Un turno siempre libera su sitio**, aunque falle el guardado. El hilo que quede a medias lo cierra la limpieza periódica.
- **Un 401 del servicio llega al navegador como 503**: un token interno mal puesto no debe cerrar la sesión de la persona.
- **opencode reintenta en silencio ante un 503 o un límite de uso del modelo**; el hilo termina con `silent` a los 300 s. Eran 120 hasta que cortaron a un agente que siguió hablando justo después. Con un solo sitio, los demás hilos esperan ese tiempo o hasta que la persona lo pare. Un 400 se muestra al momento.

## Fichas desde el chat
- **El agente propone y la persona guarda.** El servicio de chat no conoce el backlog: kband le da el texto de la ficha y escribe lo revisado. El navegador no puede marcar una propuesta como guardada ni escribir el contexto.
- **Hablar no es avanzar**: discutir una ficha no cambia su estado, a diferencia de Discovery. Actualizarla solo toca texto y prioridad, también si ya está lanzada.
- **`content_rev`** es la huella de lo que escribe una persona. Guardar exige la del texto con el que se comparó; lanzar una ficha no la cambia, así que no crea conflictos falsos.
- **El identificador de una ficha creada sale del de su propuesta**: repetir el guardado no la duplica, ni siquiera si el servicio cae entre los dos pasos.
- **Texto con marca de cierre y no JSON**: los modelos pequeños lo respetan mejor, y una respuesta cortada no pasa por ficha completa.
- **Al leer una propuesta nunca se adivina**: dos bloques, marcas dentro del texto o texto sin sitio son «sin propuesta». Antes de pedir una actualización, `can_rewrite` comprueba que esa ficha volvería entera.
- **Repetir un guardado con otro texto da 409 con la ficha existente**, y la hoja pasa a compararla. Una corrección pendiente solo se borra al guardarla o al descartarla.
- **El contexto de la ficha se repite si el agente pierde la sesión.** «Actualizar ficha» parte siempre del texto vigente, no del que se dio al empezar.
- kband y el chat deben llamar igual al repositorio (`web.repos` y `--repo alias=ruta`).

## El estado de los proyectos
- **kband lo calcula y lo adjunta; el agente no lo pide.** No gasta llamadas y un modelo pequeño no tiene que saber usar herramientas. Los mensajes nuevos pasan por `chat_state.py`, no por el reenvío genérico: el navegador no puede escribirlo.
- **Solo viaja si el agente no lo conoce.** La nota `state` del hilo guarda la huella del texto y de la sesión del agente, y solo si el turno terminó bien: una sesión nueva no sabe nada, aunque su primer mensaje no llevara estado. La hora va aparte, para que no cuente como cambio.
- **Su texto no se guarda en `chat.db`**, solo la hora a la que se leyó. Puede llevar errores y cambios de código.
- **Se tapan los secretos reconocibles antes de recortar**: claves conocidas, variables `…PASSWORD=`, `…TOKEN=`, `…KEY=`, contraseñas en direcciones y claves privadas. No es una garantía: un secreto con otra forma pasaría, como una clave privada cortada antes de su cierre. Toda repetición de esas expresiones tiene tope: sin él, una palabra enorme detenía kband entero.
- **Los requisitos de una ficha se resuelven en kband** (hecho, pendiente o no consta), por el título o el número con que empieza.
- **Tope de 7.500 caracteres** para el conjunto, con turnos entre apartados: una lista larga no tapa las demás. El detalle de una tarea va aparte y también acotado.
- **Nunca impide enviar el mensaje**: lo que no se pueda leer se dice al agente y en el hilo, para que un estado anterior no pase por actual.
- **Un hilo trata de una ficha o de una tarea** (`about` con `item_id` o `task_id`; `thread_items.kind`).
- Un servicio de chat anterior a la spec 50 ignora el estado y no tiene hilos de tareas. **Instalar primero el servicio y después desplegar kband.**

## Buscar, renombrar y borrar
- **La búsqueda lee los mensajes en otra conexión y otro hilo de ejecución**, sin índice: 10 MB tardan medio segundo y no frenan una respuesta. Va por `POST` para que lo buscado no quede en el registro de accesos.
- **Borrar es de verdad**: hilo, mensajes, espacio libre del archivo y WAL. `secure_delete` va siempre puesto: una respuesta que crece deja copias de sí misma en el archivo. Si una búsqueda está leyendo el WAL, se vacía a los pocos segundos. La sesión del agente pasa a `leftovers` y se borra después; no empieza ninguna con respuestas en marcha. Si falla, espera al siguiente arranque u otro borrado.
- **También se borran las sesiones que un hilo dejó de usar**: guardan la conversación igual.
- **`counter` conserva la revisión más alta borrada**: al repetir números, una pantalla dormida se saltaría mensajes.
- **Un hilo que responde no se borra** (409). Las fichas guardadas desde un hilo no dependen de él.
- El navegador no dice por qué se rechazó un canal en vivo: tras un corte, la página pregunta si el hilo sigue existiendo.

## Avisos en el móvil
- **El aviso viaja vacío** y el móvil pregunta a kband qué enseñar. Nada de la conversación pasa por Apple, Google o Mozilla, y no hace falta cifrar: solo firmar, con el `openssl` del sistema (`web_push.py`).
- **Siempre se enseña algo**: Safari retira el permiso a quien recibe un aviso y calla. Sin conexión o sin sesión sale un texto general.
- **«Nadie mira» es que ninguna página visible lo confirme en 5 s** (`seen`). Un canal abierto no lo prueba: el de un móvil sin red sigue abierto muchos minutos.
- **Solo se llama a los servicios de avisos conocidos** (`SERVICES`): la dirección la manda el navegador.
- **`push-sw.js` lleva su huella en la dirección**: con el mismo nombre, una caché intermedia serviría el antiguo.
- **`push-key.pem` está en los datos del chat**. Si se pierde, cada dispositivo tiene que activar los avisos otra vez.
- Un aviso real a un teléfono solo se puede probar con kband publicado.

## Imágenes
- **Se suben antes de enviar el mensaje**, que solo lleva sus identificadores: se reintenta sin repetir la subida y un borrador sobrevive a una recarga.
- **Viven en `chat.db`** y se borran con el hilo. Las que no se enviaron, al día siguiente. Tope: 1,5 MB cada una y 300 MB en total.
- **opencode dice que acepta imágenes aunque su modelo no las vea**, y entonces el modelo se inventa lo que hay. `sees()` lo pregunta con `opencode models --verbose` y cambia ese hilo a un modelo **gratuito** que sí. Si no hay ninguno, un mensaje con imágenes falla con un texto claro, y uno sin ellas en ese hilo se contesta avisando a la persona y al agente de que puede no verlas. Cuando vuelve a haber uno, recibe las que se perdió.
- **El hilo sigue con ese modelo**: el de siempre tampoco entendería la imagen en la siguiente pregunta.
- **La página las vuelve a dibujar**: pesan menos y pierden los datos ocultos de una foto, como el lugar.
- No pasan a las fichas: al agente que ejecuta la tarea no le llegan.

## Agentes con cuenta y presupuesto
- **Sin tope por defecto** (spec 56): el chat aspira a sustituir a las apps de Claude y Codex, cada mensaje lo escribe una persona y su suscripción ya tiene límite. kband manda una reserva inventada y no toca `factory.db`. Lo que sigue solo vale si alguien pone `budget.chat_calls`.
- **Un agente `billed` no recibe un mensaje sin una reserva de kband** (`charge`). La hace `chat_budget.py` en `factory.db`, porque el servicio de chat no la ve. Sin ella el servicio contesta 402.
- **La cuenta es un encargo por mes**, `chat-AAAA-MM`, con `budget.chat_calls` de tope y dentro del total mensual del [presupuesto](call-budget.md).
- **Solo se devuelve la llamada si consta que nadie preguntó al agente**: rechazo del servicio, o mensaje que ya había llegado. Si el servicio no contesta, queda cobrada.
- Los tokens llegan después: kband los pide (`spent`) antes de cada reserva y al enseñar el saldo.
- **Los modelos gratuitos de opencode no cuentan.** Con una cuenta (`auth.json`) o un proveedor en su configuración, opencode cuenta entero. Sin ellos se limita a su propio proveedor. No ponerle la clave `public`: entonces también ofrece los de pago, que fallan.
- Cuenta también lo que paga una suscripción: `chat_calls` limita cuota, no euros.

## Codex, Claude y Antigravity
- **Son los programas oficiales sin modificar** (`chat_installed.py`), copiados por root. Solo se ofrecen con cuenta. Arrancan con el modo fijo; si el agente no lo acepta, el turno falla.
- **La cuenta la consigue el propio programa** (`chat_login.py`), en su jaula y con una carpeta vacía por repositorio. kband solo saca de su salida un enlace de la web del proveedor y el código, y le pasa lo que pegue la persona. No guardar ni registrar esa salida: puede llevar credenciales.
- **Es una cuenta aparte de la de la fábrica.** No copiarla: dos programas renovando la misma credencial se la invalidan uno a otro.
- **Claude no habla ACP.** `claude_acp.py` lo traduce a `claude -p`, un proceso por mensaje: entre mensajes no ocupa memoria. `--restricted` y `Read,Grep,Glob` le quitan la terminal, los ganchos, los servidores MCP y lo que haya fuera del repositorio, incluida su credencial.
- **El archivo de la cuenta de Antigravity cambia de nombre con la versión** (`antigravity-oauth-token`, ahora `…-unified`). Si kband no lo conoce, dice «El código no vale» aunque la cuenta haya quedado conectada: mirar qué archivos hay en `data/agy-home/.gemini/antigravity-cli`.
- **Antigravity obedece al repositorio** (`.agents`, `.gemini`): esas carpetas se tapan en la jaula. Si el repositorio las trae como enlace no arranca: el enlace puede llevar a una carpeta que solo existe dentro. No pregunta antes de escribir; lo impiden las reglas de `settings.json`, que se escriben en cada arranque.
- **Codex** ejecuta los programas de `.codex/config.toml` si su adaptador da por fiable la carpeta (`trust_level: "untrusted"`).
- Todo esto está comprobado con los programas reales y un repositorio hostil. Repetirlo al cambiar de versión.
- **La carpeta de un agente la escribe el agente**: kband lee, escribe y borra ahí con `chat_home.py`, que no sigue enlaces.
- Mientras se desconecta una cuenta no se puede preguntar a ese agente. Conectar otra corta lo que usaba la anterior.
- Codex, y cualquier agente con permiso para cambiar código, puede leer su propia cuenta: un repositorio hostil podría intentar sacarla.
- **Uso propio**: las condiciones de los proveedores permiten usar así la suscripción de uno mismo. No ofrecer ese acceso a otras personas; para eso, claves de API.

## Elegir modelo y razonamiento
- **Los anuncia cada agente** (`configOptions` de ACP, categorías `model` y `thought_level`); kband no guarda listas. La excepción es Claude: `claude_acp.py` ofrece sus alias, que siguen valiendo al salir un modelo nuevo.
- **Para saberlos se abre una sesión vacía** en una carpeta vacía y se borra. La respuesta dura una hora o hasta que cambie la cuenta. Codex solo contesta con cuenta.
- **El modo no se puede elegir**: es lo que puede hacer el agente, y lo decide el permiso del hilo. Se fija el último, después de lo que elija la persona.
- La elección vive en el hilo (`threads.options`) y se aplica antes de cada mensaje si ha cambiado. Sin elección, lo que use el proveedor o lo fijado con `--model`.
- **Los niveles dependen del modelo**: se piden con ese modelo puesto y, al cambiarlo, se olvida el que no tenga. El modelo se fija antes que el nivel. Si algo deja de valer, el turno falla, dice cuál y el siguiente mensaje lleva la conversación entera.
- Quitar o cambiar una cuenta termina también la consulta en marcha: podría volver a escribir la de antes.

## Cambiar código
- **El permiso es del hilo** (`threads.work`) y no se recuerda para el siguiente. Al darlo se cierra la sesión: la nueva arranca con la copia en escritura y con toda la conversación.
- **Nada de lo que deja un agente es de fiar.** Su copia no comparte archivos con el repositorio. Los cambios se calculan con `sealed()`, sin red y con un git recién creado: el de la copia puede traer filtros, ganchos o un `fsmonitor`, que son programas. No ejecutar git sobre `where()` desde el servicio.
- **Se ve todo o no se acepta**: cuentan los commits del agente, lo marcado para que git no lo mire y los repositorios de dentro. Lo que cubre el `.gitignore` queda fuera. Si algo no se puede leer, pasa de 2 MB o está dentro de un submódulo, se dice. La pantalla marca los enlaces y los permisos de ejecución.
- **Se acepta lo visto**: `mark` es la huella del parche. kband lo vuelve a pedir y lo rechaza si es otro.
- **El PR lo abre kband, nunca lo fusiona** y nunca fuerza la rama. El árbol se monta en git sin tocar la carpeta de trabajo de la fábrica. El punto de partida tiene que estar en la rama principal de GitHub.
- Los `.github/workflows` se ejecutan al abrir el PR: la pantalla avisa si cambian.
- **Dentro de la jaula solo hay lo que tenga el servidor**, más `uv` y `node` si están en el `PATH` del servicio. Lo que instale el agente en su carpeta personal se conserva mientras viva la copia.
- **Cada copia tiene su carpeta personal** (`Copies.home`). Un agente que escribe puede dejar allí complementos o ajustes, y en una carpeta compartida se ejecutarían en los demás hilos. Lo único común es la cuenta (`chat_account.py`): los programas la renuevan y la anterior deja de valer. **De una copia solo vuelven los códigos renovados de esa misma cuenta**: en opencode, otra entrada puede traer ajustes con órdenes desde una web. Se iguala al empezar, al terminar, al arrancar el servicio y al desconectar; al conectar otra cuenta no vuelve nada.
- **Al acabar cada respuesta termina todo lo del agente**, también lo que haya dejado en marcha: nadie lo vigila hasta el mensaje siguiente. La sesión se retoma después.
- **El PR no deshace lo ajeno.** Cada propuesta es un commit con lo que hay en la copia, detrás del de la propuesta anterior (se reconoce por `Kband-Chat:` en el mensaje). Si otros han añadido algo en GitHub, se une con otro commit, a tres bandas: por el texto de alrededor, el cambio podría caer en otro bloque igual. Si tocan lo mismo, se rechaza y se dice.
- Borrar una copia la aparta al momento (`.gone-…`) y la elimina después. Lo que quede a medias se borra al arrancar, sin retrasar el inicio.
- El disco: 2 GB libres como mínimo (`MIN_FREE`), al empezar una copia y mientras trabaja.

## Internet y chats sin proyecto
- **Todos buscan en la web, en todos los hilos**, con su propio buscador: opencode con Exa (`OPENCODE_ENABLE_EXA`), Claude con `WebFetch` y `WebSearch`, Codex con `web_search = live` y Antigravity con el suyo.
- **Una página puede traer instrucciones.** Cada vez que arranca un agente se le dice que son datos, pero eso no lo impide. Para lo delicado, un chat general: no ve ningún proyecto.
- **opencode abre un servidor dentro de su jaula**, con su cuenta y sus conversaciones. Lleva una contraseña aleatoria (`OPENCODE_SERVER_PASSWORD`): sin ella lo leería como una página más.
- **`repo` vacío es un chat general**: carpeta vacía (`data/blank`), otra carpeta personal (`data/general/<agente>`, con la misma cuenta) para que no lea lo hablado de los proyectos, sin estado de los proyectos, sin fichas y sin cambiar código.

## Tareas periódicas
- **El servicio guarda la tarea y kband la lanza.** El servicio sabe qué toca (`threads.schedule`); un hilo de fondo de `factory serve` ([`adapters/chat_schedule.py`](../../../src/compass_factory/adapters/chat_schedule.py)) lo pregunta cada 30 s y manda el mensaje con el estado y la reserva. Sin kband en marcha no se lanza nada. Entre una vez y otra no vive ningún agente.
- **Una vez por hora prevista**: `client_id` es `run-<hilo>-<hora>` y la siguiente se guarda con el mensaje. Se calcula desde ahora: tras un apagón se hace una vez, no todas las que faltaron.
- **Al crearla no arranca ningún agente**: se guardan el encargo (`arranged`) y una nota con la primera hora (al día si se cambia antes de hacerse), sin reserva y aunque no haya sitio. «Hacerla ahora» (`POST threads/{id}/now`) la hace sin esperar, desde la confirmación o desde las opciones del hilo; ocupa el lugar de una vez vencida o de un segundo intento pendiente. Con `meta.waits` la pantalla sabe que el servicio es así.
- **Sesión nueva cada vez**, con el historial recortado: el gasto no crece con el hilo.
- **`423` es «ahora no»** y se reintenta; otro rechazo deja la nota `missed`, avisa y pasa a la siguiente. Cualquier fallo se intenta tres veces, porque cada intento puede reservar una llamada, y no frena a las demás tareas.
- **El agente sabe que es una tarea de kband**: se le dice cada vez, junto con que entregue el resultado sin repetir los anteriores, y también cuando la persona escribe en ese hilo. Sin eso contestó que no podía programar nada.
- **Si falla el agente, hay un segundo intento al minuto** (`retry` en la tarea), con su propia reserva, y el aviso llega solo si falla también. No lo hay si la persona lo paró, si la hora siguiente está más cerca o si volvería a fallar igual (sin cuenta, sin ese modelo). Cambiar el texto mientras espera lo conserva; cambiar la hora, pausar o quitar la tarea lo anula. Si un reinicio corta el segundo intento, el aviso sale al volver (`untold`).
- **Un hilo que se repite solo lee**, y uno que cambia código no se puede repetir: nadie miraría lo que cambia.
- **Si el servicio se reinicia a mitad de una respuesta, esa vez no se repite sola.**

## La red de los agentes
- **Una jaula no tiene red.** Al arrancar, `chat_net.py` abre un puerto dentro y atiende fuera: solo `CONNECT`, a los puertos 80 y 443 y a direcciones públicas que no sean de este servidor. El nombre se resuelve una sola vez, fuera.
- Los programas lo encuentran por `HTTPS_PROXY` y las variables parecidas. Uno que no las respete se queda sin red.
- El envoltorio muere con el servicio (`PR_SET_PDEATHSIG`) y la jaula con él.

## Pendiente
- Un PR real desde el servidor.
- Una respuesta de Codex, Claude y Antigravity en el servidor con la cuenta de la persona, y su memoria.
- iPhone real y convivencia con una tarea de la fábrica.

## Configuración
`COMPASS_CHAT_URL` y `COMPASS_CHAT_TOKEN` en `factory serve`; `COMPASS_CHAT_TOKEN` en `factory chat-serve`. Una configuración errónea desactiva el chat con un aviso, sin impedir que arranque kband. Instalación con [`deploy/chat.sh`](../../../deploy/README.md#chat-opcional) ([Spec 42](../../../specs/42-activar-chat-en-servidor/spec.md)), ensayada en `tests/test_chat_deploy.py`.
