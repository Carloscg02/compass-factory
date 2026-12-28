# 69 · Publicar la PR del candidato en un solo sitio

En SddPipelineOrchestrator tres rutas repiten una comprobación de identidad. Debe ser imposible olvidar una de ellas al cambiar cómo se valida la respuesta del puerto. Extracción local sin cambio observable sobre 1927d72, sin PR real.

- CA-1 · new-seam-test · Ante entrega correcta desde la puerta, la aprobación y la finalización, mantener argumentos de entrega, URL, acción y exactamente una traza pr_delivery de éxito por llamada con tarea, etapa y resumen originales. Preservar borrador, permiso, autorización, PR previa e identidad verificada.
- CA-2 · new-seam-test · Con identidad verificada, una URL de otro repositorio o ilegible que devuelva el puerto no se registra como éxito ni se adopta. Mantener el rechazo pr_url_remote_mismatch, HTTP 409 y mensaje. Sin remoto verificable conservar la semántica y las salvaguardas actuales.
- CA-3 · existing-test · Cada ruta conserva su política de error. La puerta registra y avisa, el final registra y falla, aprobar distingue 403/409 de error de publicación y mantiene el tratamiento de límites incumplidos. Sin reintentos ni trazas adicionales.
- CA-4 · existing-test · Un único lugar del orquestador llama al puerto, contrasta la URL devuelta y registra éxito. No alterar condiciones de entrada, preparación, sincronización, evidencia, permisos, decisiones, efectos externos ni API pública.

Fuera del alcance mover la preparación del candidato, cambiar el adaptador, ODD o RDD, ampliar autorizaciones o crear otra capa de orquestación.
