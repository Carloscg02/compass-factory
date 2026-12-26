# ADR 0004: Chat con agentes dentro de kband, aislamiento propio y puerta única de modelos

- **Estado**: Aceptado. La puerta de modelos (2.5) y Colab (2.6) están sin implementar
- **Fecha**: 2026-12-24
- **Contexto**: Resultado del spike ACP y de un prototipo probado en el VPS. Implementado en las [Specs 40](../../../specs/40-chat-en-kband/spec.md) y [41](../../../specs/41-fichas-desde-el-chat/spec.md). Ampliado el 2026-12-26 con 2.8 ([Spec 57](../../../specs/57-editar-codigo/spec.md))

## 1. Contexto

El operador quiere hablar con cualquier agente desde el móvil, sin su ordenador encendido y sin depender
de un proveedor. kband ya vive en el VPS y ya tiene conversaciones, pero en tres sitios y con
respuestas que llegan enteras al final: Discovery, discutir una ficha y preguntar en una tarea.

Restricciones: presupuesto bajo, código abierto y un VPS de un núcleo ARM con 5,8 GB que comparte
sitio con la fábrica y con otra aplicación.

## 2. Decisiones

### 2.1 Un solo chat, dentro de kband

Charla y Discovery se unen. Desde un hilo se discute una ficha antes de lanzarla, se crean fichas y
se lanza trabajo. El agente propone; solo el usuario crea, cambia o lanza. A la fábrica va un encargo
revisado, nunca la conversación.

### 2.2 ACP para hablar con los agentes

kband usa ACP por entrada y salida estándar. agy, opencode, Codex y Claude superaron el spike. Las
extensiones propias de cada uno se ignoran: las de Codex y Claude incluyen el correo de la cuenta y no
deben guardarse.

Esto cambia un punto del ADR 0003, que descartó el texto en vivo por depender de una terminal
simulada. ACP lo da con mensajes estructurados. REST y SSE se mantienen.

### 2.3 El aislamiento lo pone kband

Los permisos de los agentes no bastan: en el spike, varios escribieron donde no debían. Cada agente
corre en `bwrap`, con una copia del repo en solo lectura y una carpeta personal propia. Editar es un
permiso del hilo: ver 2.8.

### 2.4 El chat es un servicio aparte

| Pieza | Se encarga de |
|---|---|
| kband (`factory serve`) | Entrada, sesión, pantalla, fichas y encargos |
| Servicio de chat, con usuario propio | Hilos, agentes y jaula |
| Puerta de modelos (2.5) | Direcciones, claves y consumo de los modelos por API |

kband llama al chat, y el chat no puede llamar a kband. El móvil solo ve kband, con el acceso que ya
tiene: no se abre otro puerto ni otro dominio.

Se separa por dos motivos. Cada despliegue reinicia kband y cortaría las respuestas en marcha. Y un
agente que se dispare solo puede agotar los recursos del chat: en la prueba superó 1,5 GB y kband no
lo notó. Los límites de `systemd` están en [kband-chat.service](../../../deploy/kband-chat.service).

### 2.5 Dos caminos de red, y uno para los modelos propios

| Agente | Sale a | Credencial |
|---|---|---|
| Con suscripción: Codex, Claude, agy | Internet, a su proveedor | Inicio de sesión propio del chat, dentro de su jaula. El agente puede leerlo |
| opencode con un modelo por API o propio | Solo la puerta de modelos | En la puerta. El agente no la ve |

**Puerta de modelos.** Un proceso local compatible con la API de OpenAI. opencode recibe una dirección
local fija y un nombre de modelo, y la puerta sabe a dónde va de verdad.

- La dirección real solo la cambia el operador. Debe ser HTTPS y llevar clave.
- Cada hilo usa un código temporal, que limita y cuenta su consumo.
- Si el modelo no responde, el turno falla con un mensaje claro. **Nunca pasa solo a un modelo de pago.** A opencode hay que decírselo con un error 400: con un 503 reintenta en silencio (8 peticiones y ningún aviso en 45 s; con 400, aviso en 0,5 s).
- El chat consulta qué modelos están disponibles y lo muestra antes de escribir.
- La fábrica puede usar la misma puerta con su propio código.

Siempre se bloquean la API interna de kband, las redes privadas y los metadatos de Oracle. En el VPS
se comprobó desde dentro de la jaula. Desde la Spec 57 la jaula no comparte red con el servidor: sale
por un proxy que solo llega a la web pública. Queda pendiente cerrar esa salida a los agentes que solo
usen la puerta.

La puerta tendrá su propia ficha y spec. Un prototipo aparte pasa sus 8 pruebas con opencode 1.19.6 y
modelos simulados. El chat puede empezar sin ella.

### 2.6 Colab es un origen opcional, no una base

La otra sesión propone una API de pago fijo (Vercel, 5 $) como base y Muse Glimmer en Colab bajo
demanda. Falta probar ambos en vivo. kband no puede depender de Colab:

| Hecho | Consecuencia |
|---|---|
| Las sesiones duran como mucho 12 horas (24 en Pro+) y se cierran por inactividad. La GPU no está garantizada | El modelo aparece como disponible o no disponible |
| La máquina es nueva cada vez y el túnel suele cambiar de dirección | Solo se actualiza la puerta, no los agentes |
| Colab prohíbe en todos sus entornos gestionados, también de pago, los servicios web «no relacionados con el cómputo interactivo con Colab». En el gratuito también restringe usarlo sobre todo desde otra interfaz | Servir un modelo a kband puede incumplirlo. **Aclararlo antes de darlo por bueno** |
| Muse Glimmer 1.5 ocupa 16,0–17,4 GB comprimido y 59,6 GB completo, sin contar el contexto | No cabe entero en una GPU de 16 GB. Hace falta una de 24 GB o más. La elegida, G4, tiene 96 GB |

El mismo contrato sirve para otra máquina: una GPU alquilada por horas, un ordenador propio o una API
que ofrezca el modelo. Cambiar de una a otra es cambiar una dirección.

### 2.7 Qué datos salen

Lo que el agente lee del repo llega a quien sirve el modelo. Cada repo tendrá su lista de proveedores
permitidos. Con Colab, el contenido pasa por Google y por quien ofrezca el túnel.

### 2.8 Cambiar código, en una copia y hacia un PR

El operador quiere que el chat sustituya con el tiempo a las apps de Claude y Codex, y eso exige editar
y ejecutar órdenes.

- El permiso se da en cada hilo. Sin él, todo sigue en solo lectura.
- El agente trabaja en una copia del repositorio que es solo de ese hilo. El repositorio de la fábrica no se toca.
- Cada copia tiene también su carpeta personal, para que nada de lo que deje allí se ejecute en otro hilo. Solo comparten la cuenta, y de la copia solo vuelven sus códigos renovados.
- La persona ve los cambios y decide. Aceptar abre un PR con lo visto; kband no lo fusiona.
- Quien publica es kband. El servicio de chat sigue sin acceso a GitHub.

Se descartó escribir en el repositorio de la fábrica, porque chocaría con sus tareas, y guardar en la
rama principal al aceptar, porque se saltaría la CI. **Riesgo aceptado**: un agente con permiso puede leer su
propia cuenta, dejar otra en su lugar y salir a la web. Solo con repositorios de confianza.

## 3. Descartado

| Opción | Motivo |
|---|---|
| Partir de T3 Code | Habría que mantener una copia ajena y unirla a la fábrica |
| App nativa de iOS | Más coste. La PWA basta si pasa la prueba en el iPhone |
| Ampliar el VPS ahora | El chat usó 475 MB como máximo |
| Tailscale | El acceso actual de kband sirve |
| Poner la dirección y la clave del modelo en cada agente | La clave queda a su alcance y hay que reiniciarlo cada vez que cambie el túnel |

## 4. Comprobado y pendiente

| Comprobado | Dónde |
|---|---|
| Hablar, cancelar y reanudar con los cuatro agentes | Local |
| Jaula, red bloqueada, límites y recuperación con opencode | VPS |
| kband responde en 4 ms de mediana con el agente al 91 % de CPU | VPS |
| opencode encerrado habla con un modelo **simulado** a través de una puerta: no ve la clave, avisa en 0,1 s si cae y sigue sin reiniciarse al cambiar la dirección | Local |

**Antes de dar el chat por estable falta:**
1. Usarlo en un iPhone real. Cada trozo debe verse en menos de 500 ms (p95), con wifi y con datos, y tras 5 minutos con el móvil bloqueado el hilo debe volver sin huecos ni duplicados.
2. Probarlo a la vez que una tarea de la fábrica, y que esta termine sin reinicios ni falta de memoria.

**Para añadir Muse Glimmer falta, además:**
1. Aclarar las condiciones de Colab o elegir otro sitio.
2. Comprobar que opencode lee archivos con el modelo real. Necesita los traductores `muse_glimmer` de vLLM o su equivalente en otro servidor.
3. Medir velocidad y contexto útil con la GPU elegida.

## 5. Consecuencias

- Hay dos servicios pequeños más que mantener, y con el tiempo desaparece Discovery como sitio aparte.
- Con un núcleo, solo responde un agente a la vez. Más chats a la vez exigirán otra máquina.
- Los agentes con suscripción quedan menos protegidos que los que pasan por la puerta.
- El presupuesto de llamadas (3.5b) no cubre todavía el chat. Resolverlo antes de conectar un agente de pago.
- Cada parte entra con su ficha, spec, pruebas y auditoría.
- El orden de los bloques 3 y 4 no cambia. Lanzar desde un hilo espera a la 3.3.

## 6. Recomendaciones para las siguientes fases

| Pregunta | Recomendación |
|---|---|
| ¿Qué agentes entran primero? | opencode, que cubre modelos gratuitos y propios. Después Codex |
| ¿Discovery sigue en Telegram? | Sí hasta que se pueda lanzar desde el chat. Después, solo avisos |
| ¿Qué modelos por API se usan a diario? | Los de la API de pago fijo, si supera su prueba. Colab, solo bajo demanda y si sus condiciones lo permiten |

## Fuentes

- [Preguntas frecuentes de Colab](https://research.google.com/colaboratory/faq.html): duración, garantías y usos restringidos.
- [Muse Glimmer 1.5 en vLLM](https://recipes.vllm.ai/meta-models/Muse-Glimmer-1.5-30B): tamaños y traductores.
- [Proveedores de opencode](https://opencode.ai/docs/providers): modelos compatibles con OpenAI. El formato probado es el de la 1.19.6.
