# 82 · B1. Devolver errores al constructor mientras edita

Harness debería conseguir que cualquier repositorio sea progresivamente más fácil de desarrollar correctamente por una IA. Factory debería ser capaz de aprovechar ese entorno para producir software autónomamente.

En un proyecto Python elegido por el operador, el constructor Claude recibe los avisos de Ruff después de Write o Edit dentro del mismo turno. Usar las reglas de ese proyecto. Un aviso nunca sustituye a Verify, decide permisos ni lanza agentes.

- CA-1 · new-seam-test · Sin activación los runners conservan sus argumentos. Otros proveedores siguen funcionando sin hook.
- CA-2 · new-seam-test · Solo la configuración global activa Ruff por ruta exacta. Rechazar alias o rutas duplicadas ambiguas, claves y controles desconocidos, rutas relativas y binarios dentro del proyecto. Ninguna declaración local se admite.
- CA-3 · new-seam-test · Solo la llamada principal del constructor de escritura (SDD y ODD) recibe el control. Sin cambios en lectura, revisión, consolidación, conflictos ni chat.
- CA-4 · new-seam-test · En archivo Python un F821 sembrado produce código 0 y diagnóstico JSON breve en additionalContext sin código del hook. Corregido o con solo un import transitorio sin usar, silencio y 0. No modificar código ni caché.
- CA-5 · new-seam-test · Fuera del workspace, enlaces externos o extensión no admitida no invocan Ruff. Ausente, timeout o error de configuración da 1 sin volcar datos privados.
- CA-6 · new-seam-test · El comando de Docker usa la raíz del contenedor sin añadir montajes ni variables.
- CA-7 · manual-only · Claude Code real, servidor local simulado, sin credenciales. Contrastar las peticiones antes y después de corregir. Separar local de ejecución real en imagen.

## Registro de Cobertura Pendiente
CA-7 exige el CLI del proveedor, ausente de la CI. Antes de activar en un contenedor probar también allí. La utilidad en tareas reales queda por medir.
