# Tareas · Spec 40

- [x] T1 · CA-1 a CA-6. Almacén, cliente ACP, jaula y motor, con las pruebas primero.
  - **Prueba Observada**: `test_chat_engine.py` y `test_chat_agents.py` en verde. Un plugin malicioso del repositorio no se ejecutó con opencode real. La primera auditoría encontró una fuga por `npm` y un bloqueo al fallar el guardado; ambos se reprodujeron en rojo y se corrigieron.
- [x] T2 · CA-1, CA-3, CA-7. Servicio HTTP/SSE y orden `factory chat-serve`.
  - **Prueba Observada**: `test_chat_service.py` en verde, con cortes aleatorios y 0 huecos en el texto recibido.
- [x] T3 · CA-8, CA-9. Reenvío autenticado en `factory serve`.
  - **Prueba Observada**: `test_chat_proxy.py` en verde con los dos servidores reales, el servicio caído y un token interno erróneo.
- [x] T4 · CA-9, CA-10. Espacio Chat en la PWA.
  - **Prueba Observada**: `chat.test.tsx` y `chatModel.test.ts` en verde. Tokens sin infracciones.
- [x] T5 · CA-10, CA-11. Navegador contra el servicio real y prueba con opencode.
  - **Prueba Observada**: `chat.spec.ts` en 375 y 1280 px, claro y oscuro, con `ariaSnapshot`, sin desborde ni errores de consola. Reiniciar kband no cortó la respuesta. opencode real respondió desde la pantalla en 30 s y el repositorio quedó intacto.
- [x] T6 · Verificación global, auditoría independiente y consolidación.
  - **Prueba Observada**: primera auditoría REQUEST_CHANGES (3 MAJOR); segunda, APPROVED con 4 MINOR y 3 NIT, corregidos con prueba. 880 pruebas Python al cerrar la fase.
