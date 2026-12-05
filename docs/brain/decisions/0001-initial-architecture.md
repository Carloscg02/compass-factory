# ADR 0001: Eleccion de arquitectura inicial

- **Estado**: Aceptado
- **Fecha**: Inicial
- **Estilo Acordado**: `hexagonal`

## 1. Contexto
Al inicializar `compass-factory` con el objetivo de `Software Factory remota autonoma, auditable y de bajo presupuesto alineada con compass-harness y centro de control personal`, se requiere establecer las fronteras arquitectonicas base.

## 2. Decision
Se adopta el estilo `hexagonal` para estructurar el codigo y los seams de prueba.

## 3. Consecuencias
Todo nuevo componente o feature desarrollada en el proyecto debe respetar las directrices registradas en `docs/brain/architecture.md`.
