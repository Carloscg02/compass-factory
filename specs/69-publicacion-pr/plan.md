# Plan

ADR 0001 y 0002. Conservar PrDeliveryPort. Extraer un método privado y tipado del orquestador, sin estado ni configuración nuevos. Los tres llamantes proporcionan datos ya decididos y tratan errores. Evitar duplicar la firma del puerto si basta agrupar valores existentes. No atrapar errores del almacén como si fueran un fallo del proveedor.

Caracterizar por las entradas públicas run_task y approve_task, puerto simulado y trazas observables. Verificar en rojo con una mutación temporal local que omita el contraste de la URL, restaurarla antes de extraer. Contrastar las mismas pruebas con la base y el candidato, ejecutar Ruff, Python, Compass y auditoría independiente. Sin GitHub real en pruebas.
