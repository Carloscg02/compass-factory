# Tareas y pruebas de la recuperación local

- [x] CA-4 · Aislar las dos pruebas de argumentos en un commit independiente.
  - **Prueba Observada**: con PATH limitado a .venv/bin ambas fallaban por falta de bwrap en 51deb6c. Tras la corrección pasaron las dos y el control que exige rechazar la ejecución sin bwrap. Las 16 pruebas del módulo pasaron con bwrap real fuera del sandbox del editor.
- [x] CA-1 y CA-2 · Recuperar la funcionalidad y corregir el filtro obsoleto.
  - **Prueba Observada**: sobre el parche recuperado desaparecía la opción y el selector parecía vacío, pero seguía oculto el resultado Uno. En la corrección se recuperó Uno, se conservó el texto buscado y al volver el proyecto se mantuvo la vista completa. Pasaron 15 pruebas de chatManage y 321 de Vitest en total.
- [x] CA-3 · Comprobar la interacción con navegador.
  - **Prueba Observada**: 10 casos en chat-manage.spec.ts con Playwright a 375 y 1280 px. La prueba del filtro usa API simulada. Incluye nombres accesibles, recarga, consola, desbordamiento y navegación, con vuelta a la lista en móvil y conservación del hilo abierto en escritorio.
- [x] Auditoría independiente y documentación del incidente.
  - **Prueba Observada**: revisión estática independiente APPROVED sobre los cuatro archivos frente a 63d7b73. Verificado el reinicio solo con datos válidos y la conservación de las pruebas de aislamiento. La ejecución ODD original permanece fallida en review. La recuperación no autoriza entrega.

## Repetición

Desde la raíz ejecutar `.venv/bin/pytest -q tests/test_chat_agents.py`, `npm --prefix web run test -- tests/unit/chatManage.test.tsx` y `npm --prefix web run test:e2e -- chat-manage.spec.ts --workers=2`. Para reproducir la ausencia de bwrap limitar PATH solo en las pruebas de argumentos según el relevo. No ejecutar agentes ni consultar credenciales.
