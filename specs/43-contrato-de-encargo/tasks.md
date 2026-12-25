# Tareas · 43

- [x] T1 · CA-1 a CA-3. Contrato congelado, equivalencia entre vías y trabajo asistido.
  - **Prueba Observada**: `tests/test_order_contract.py` encola el mismo encargo por Discovery, ficha, sesión abierta y archivo local. Las cuatro huellas coinciden. Sin contrato completo la fusión automática no se activa, tampoco al reintentar solo la entrega.
- [x] T2 · CA-4. Criterios acordados frente al plan.
  - **Prueba Observada**: en SDD y ODD, cuatro planes que reformulan, rebajan, pasan a manual u omiten el criterio dejan intacto lo acordado.
- [x] T3 · CA-5. Superficies permitidas.
  - **Prueba Observada**: un archivo extra detiene la tarea a la espera de aprobación aunque el plan lo declare permitido. `architecture.md` no cuenta como archivo del proceso.
- [x] T4 · CA-6. Decisiones abiertas.
  - **Prueba Observada**: la tarea se para tras la especificación, sobrevive a un reinicio, entrega la respuesta al Builder y no vuelve a preguntar. Reintentar desde la construcción no salta la pregunta. La primera versión perdía la respuesta y la prueba lo descubrió.
- [x] T5 · CA-7. Ficha cambiada tras encolar.
  - **Prueba Observada**: `tests/test_order_contract_channels.py` muestra la diferencia por API, CLI y Telegram. El reintento conserva el texto congelado.
- [x] T6 · CA-8 y CA-9. División y suma por encargo.
  - **Prueba Observada**: una división que pierde un criterio esencial no crea nada. El informe suma dos partes y conserva el riesgo más alto.
- [x] T7 · CA-10. kband.
  - **Prueba Observada**: `web/tests/e2e/order-contract.spec.ts` pasa a 375 y 1280 px. Se revisó la captura móvil.
- [ ] T8 · Auditoría independiente y consolidación. Tres auditorías con `REQUEST_CHANGES`. La última, sobre `0f9687e`.

## Lo que falta para cerrar

1. **Bloquea (CA-6).** Si la ficha dice «Por decidir: ninguna» y después añade otro apartado «Por decidir» con una línea en blanco o una etiqueta en negrita antes de la pregunta, la pregunta se pierde y la tarea puede fusionarse sola. En `_sections` de `core/contract.py`, `nothing` mira lo acumulado en toda la ficha. Debe mirar solo el apartado que se está leyendo. Falta su prueba.
2. `**Por decidir: ¿CSV o JSON?**` se trata como apartado vacío. No se fusiona, pero tampoco pregunta.
3. «No», «Nada» o «Ninguna» como línea suelta no detienen la lectura de superficies.
4. Un separador `---` tras las superficies impide confirmar el contrato. Falla hacia el lado seguro.
5. `## Por decidir: ninguna` se convierte en una pregunta.
6. Faltan pruebas de que las pausas normales conservan «Aprobar» en Telegram y de que el origen se lee de forma estricta.
