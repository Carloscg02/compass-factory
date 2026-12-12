# Plan
Mantener arquitectura hexagonal, ADR 0002/0003 y catálogo explícito por instalación. Ampliar DockerMountSpec con runner opcional, filtrar antes del montaje y excluir montajes específicos de verify. Usar contrato kband y Playwright existentes.
Interfaces aprobadas por Carlos. El navegador verifica selección y envío, la API verifica catálogo y persistencia, el runner comprueba argumentos y resultados. Solo la prueba VPS valida el entorno y la cuenta.
