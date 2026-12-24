# Contrato del encargo

`core/contract.py` congela lo acordado cuando se encola una tarea. Se guarda en `tasks.contract_json` y ninguna etapa lo modifica. [Spec 43](../../../specs/43-contrato-de-encargo/spec.md) y [cómo escribir una ficha completa](../../../specs/43-contrato-de-encargo/guia.md).

- **Origen.** `enqueue_task` lo construye para todas las vías. El texto es el de la ficha, completado por el resumen confirmado en Discovery. La huella no incluye el canal ni el texto original.
- **Confirmado.** Tiene resultado, un criterio esencial con su comprobación, superficies y ninguna decisión abierta. Una incidencia de GitHub nunca confirma, porque su texto puede venir de otra persona.
- **Asistido.** Sin contrato confirmado la tarea trabaja igual, con la regla `contract:assisted`, que impide la fusión automática. Las tareas anteriores a esta versión entran aquí.
- **Criterios.** `protect_criteria` devuelve a su texto los esenciales que un plan cambie. El plan puede elegir otra prueba, no pasarla a manual ni cambiar un invariante. Queda un paso `order_contract` con estado `restored`.
- **Superficies.** Un archivo fuera de lo acordado añade `contract:outside-scope:<ruta>` y espera aprobación. `specs/`, `odd/` y `docs/brain/` se permiten siempre, menos `architecture.md` y `decisions/`.
- **Decisiones abiertas.** Se preguntan una vez antes del Builder. La respuesta viaja en el prompt de las etapas siguientes.
- **Cambios posteriores.** `order_change` compara la ficha actual con la congelada. Solo informa.
- **División.** Discovery puede dividir una fase o una ficha suelta. En una suelta, las partes pasan a ser hermanas, la original se archiva y no se admite perder un criterio esencial. `factory evals-report` suma las partes por `Encargo de origen`.

Si el proceso cae mientras divide, las partes creadas quedan junto a la original sin archivar. No se pierde nada, pero hay que borrar las repetidas.
