# Diseño de Claude · B1

Decisión sobre ADR 0001 y 0002. Conservar AgentRunnerPort. Un valor opcional y neutral en FactoryConfig y RunRequest basta para un primer adaptador. Extraer una interfaz compartida cuando un segundo proveedor aporte evidencia. Sin registro de hooks, cambios en Harness, reglas universales ni ejecución de lint_cmd del proyecto.

1. El operador selecciona un repositorio por ruta resuelta en configuración global. El binario absoluto es el del entorno de ejecución. La capa local no puede elegirlo.
2. El constructor recibe el valor solo en su invocación principal. Claude traduce a --settings JSON en memoria y PostToolUse. Docker ya sustituye la raíz al delegar. Los demás runners ignoran el valor.
3. El hook usa la biblioteca estándar aislada y Ruff sobre un archivo existente del proyecto, con límites. Evitar ruido de F401 durante una edición parcial. La verificación final conserva todas las reglas. Un error anterior del archivo puede aparecer. El aviso debe pedir corregir solo lo introducido.
4. Sin nuevos permisos. El control es informativo y se omiten escrituras por otras herramientas. Medir correcciones útiles y ruido antes de abordar OpenCode. Protección frente a debilitamiento y propuestas autónomas son C y D.

Verificar por configuración pública, runner, comando generado y etapas reales con proveedor de prueba. Codex repite el flujo local con servidor simulado y compara la misma secuencia sin hook.

## Revisión del transporte tras el experimento de Codex

Con Claude Code 2.1.358 y servidor local simulado, terminar con código 2 y stderr devolvió al modelo dos copias del comando incrustado. Para el mismo diagnóstico breve el último mensaje serializado durante la prueba ocupó 2.988 caracteres frente a 159 con contexto estructurado. Son tamaños de mensajes de prueba, no tokens ni ahorro por entrega. Claude cambió la decisión. Si Ruff detecta defectos, devolver 0 y JSON con hookSpecificOutput.hookEventName PostToolUse y additionalContext acotado. Si todo va bien, devolver 0 en silencio. Fallo de herramienta, 1 y diagnóstico genérico. El constructor puede ignorar la sugerencia y Verify se mantiene independiente.
