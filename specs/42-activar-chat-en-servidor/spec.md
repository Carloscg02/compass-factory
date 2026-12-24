# Spec 42 · Activar y retirar el chat en el servidor

Base: `master` `d972ec7` (specs 40 y 41 integradas, chat sin activar).

## Problema
Activar el chat exige crear una cuenta, instalar un servicio, compartir un secreto y reiniciar kband. A mano es fácil dejarlo a medias en una máquina que comparte sitio con la fábrica.

## Solución
Un guion, [`deploy/chat.sh`](../../deploy/chat.sh), con órdenes para mirar, instalar, encender, apagar y retirar. Instalar no cambia kband; encender es un paso aparte y se deshace solo si kband no arranca.

## Criterios (binarios, observables)
- **CA-1** · Mirar no cambia nada e informa de lo que falta. Vehículo: `new-seam-test`.
- **CA-2** · Instalar deja el chat respondiendo dentro del servidor y kband igual que antes. Repetirlo con otra versión o repositorio conserva el secreto y los hilos; si la versión nueva no arranca, sigue la anterior. Vehículo: `new-seam-test`.
- **CA-3** · Encender muestra el chat en kband. Si kband no responde con él, o el guion se corta, vuelve a la configuración anterior y lo dice. Nunca coincide con una entrega automática. Vehículo: `new-seam-test`.
- **CA-4** · Apagar y retirar dejan kband como estaba, también si un intento anterior se cortó. Los hilos solo se borran si se pide. Vehículo: `new-seam-test`.
- **CA-5** · Lo descargado se instala con la cuenta del chat, nunca como root. Root no escribe dentro de las carpetas de esa cuenta ni instala unidades que ella pudo cambiar, y el servicio no puede cambiar su propio código. El secreto solo lo lee root. Vehículo: `new-seam-test`.
- **CA-6** · Chat usado desde un iPhone en el servidor real, también a la vez que una tarea de la fábrica. Vehículo: `manual-only`.

## Fuera de alcance
Worker, Telegram, `factory.db`, `factory.yaml`, proxy, DNS y firewall: no se tocan. Actualizar el chat con cada entrega de kband.

## Registro de Cobertura Pendiente
- Las pruebas simulan `systemctl`, las cuentas y `uv`. La descarga de `bwrap` y las restricciones de systemd en ARM se comprueban en el servidor.
