# Tareas · Spec 41

- [x] T1 · CA-1, CA-2, CA-3. Asunto del hilo y propuestas en el motor y el servicio, con las pruebas primero.
  - **Prueba Observada**: `test_chat_drafts.py` en rojo por módulo inexistente y después en verde: formato, respuesta cortada, cancelación, sesión perdida y repetición.
- [x] T2 · CA-6, CA-7. Revisión de contenido y guardado condicional en el backlog.
  - **Prueba Observada**: `test_backlog_revision.py` en verde. De dos guardados a la vez gana uno; importar conserva lo revisado. La fusión simulada con la rama de la spec 36 no da conflictos.
- [x] T3 · CA-1, CA-4 a CA-9. Unión en kband.
  - **Prueba Observada**: `test_chat_cards.py` en verde con los dos servidores reales: seis guardados simultáneos, corte entre servicios, conflicto, ficha borrada y chat caído.
- [x] T4 · CA-3 a CA-6, CA-8 a CA-10. Pantallas.
  - **Prueba Observada**: `chatCards.test.tsx` en verde. Tipos, lint y tokens sin infracciones.
- [x] T5 · CA-10, CA-11. Navegador contra los servidores reales y prueba con opencode.
  - **Prueba Observada**: `chat-cards.spec.ts` en 375 y 1280 px, claro y oscuro, con `ariaSnapshot`. Con opencode gratuito sobre la ficha 4.1, repetido tras las correcciones: discutir 82 s, actualizar 34 s sin alterar el texto previo, crear otra 22 s. El repositorio quedó intacto.
- [x] T6 · Verificación global, auditoría independiente y consolidación.
  - **Prueba Observada**: primera auditoría REQUEST_CHANGES (3 MAJOR: propuesta sin detalles, marcas dentro del texto y corrección descartada al repetir). Reproducidos en rojo y corregidos; segunda auditoría APPROVED con 3 MINOR y 3 NIT, también corregidos con prueba. 969 pruebas Python, 167 de interfaz y 121 de navegador. Las 45 fichas del backlog superan el viaje de ida y vuelta. Fusión simulada con la rama de la spec 36 sin conflictos en los 3 archivos comunes.
