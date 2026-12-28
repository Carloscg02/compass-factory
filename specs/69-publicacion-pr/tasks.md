# Constructor · 69

Lee specs/69-publicacion-pr/spec.md y plan.md. Solo modificar src/compass_factory/core/orchestrator.py y añadir pruebas Python en tests/test_candidate_pr.py. Nada de commits ni docs, Codex completa las pruebas observadas. No modificar pruebas existentes. Limita la lectura a las zonas relevantes, usa grep y read acotado. Reutiliza fixtures de tests/test_human_approval_merge.py o tests/test_order_contract.py, test_incremental_review.py y helpers. Sin red externa. No tocar la comprobación de identidad anterior a la entrega ni otras llamadas a extract_pr_repo_slug.

- [ ] CA-1 · Primero caracterización de las 3 rutas de éxito a través de sus entradas públicas. Observa llamadas, permisos y trazas, evita duplicar la infraestructura de pruebas.
- [ ] CA-2 · Comprueba respuesta de otro repositorio en las tres rutas y URL ilegible en al menos una. Haz una mutación temporal mínima del código local de producción que omita una comparación de slug, ejecuta la prueba, observa el fallo esperado y deshaz exactamente esa mutación. Verifica verde en base antes de extraer. No uses comandos git de escritura ni debilites pruebas.
- [ ] CA-3 · Verifica trazas y efecto de los fallos en cada ruta, apóyate en pruebas existentes para errores genéricos. Mantén en los llamantes las políticas de error.
- [ ] CA-4 · Extrae el método común con mínimo diff. No cambies ninguna decisión de fusión. Ejecuta las pruebas nuevas y relevantes, y ruff check src tests. Informa del rojo, verde, archivos y límites. No edites nada más.
