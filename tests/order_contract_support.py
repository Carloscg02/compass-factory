"""Contracts for tests that need an order confirmed by a person."""

from compass_factory.core.contract import Agreement, draft_contract, dump_terms, source_revision

TERMS = """```contrato
version: 2
resultado: la aplicación guarda el valor nuevo
criterios:
  - id: CA-1
    texto: el valor guardado cambia
    prueba: new-seam-test
    objetivo: tests/test_app.py
    esencial: sí
decisiones:
  - pregunta: ¿Qué se guarda?
    respuesta: un entero
alcance:
  permitir: [app.py, src/, tests/, feature.py, feature.txt, test_feature.py]
  prohibir: []
dependencias: []
```"""


def agree(title, config, *, brief=None, item=None, session=None, confirm=True, by="web:operator"):
    """What kband sends after a person reads the current draft."""
    draft = draft_contract(title, brief, config, item=item, session=session)
    return Agreement(
        dump_terms(draft.terms), draft.digest, source_revision(brief, item, session), confirm, by
    )


def confirmed(title, config, brief=TERMS):
    """Arguments of `enqueue_task` for an order that a person confirmed."""
    return {"context_brief": brief, "agreement": agree(title, config, brief=brief)}
