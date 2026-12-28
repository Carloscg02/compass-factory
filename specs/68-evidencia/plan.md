# Plan

Respetar ADR 0001 y 0002. En core/verification.py presentar por separado los comandos y el contrato recogido. Reusar CriteriaContract y la serialización actual. Distinguir contrato procesado vacío de ausencia histórica sin migraciones. En core/orchestrator.py intervenir solo donde se crea el recibo nuevo si hace falta preservar esa distinción. No añadir pasos ni alimentar al motor con criterios inventados.

Probar primero los formateadores públicos (significado del recibo) y el recorrido del orquestador con dobles locales (transferencia de planificación a verify). No prueban la pertinencia de una aserción ni el navegador. Comprobar compatibilidad, suite de Python y compass check. Auditoría independiente sobre el diff completo.
