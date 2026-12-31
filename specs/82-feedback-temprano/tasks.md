# Comprobación local de B1

Claude diseñó el piloto, DeepSeek implementó y corrigió una ronda. Codex verificó la implementación y la entrega del aviso por separado.

- [x] CA-1 · Optativo y compatible.
  - **Prueba Observada**: argumentos de Claude intactos sin activación y en lectura. Al pasar la opción a los otros tres runners sus comandos no cambiaron.
- [x] CA-2 · Selección por proyecto.
  - **Prueba Observada**: la carga pública aplica la ruta resuelta y rechaza declaraciones locales. En la primera revisión un ciclo YAML y una clave numérica generaban excepciones imprevistas. Ahora se rechazan con ConfigLoadError, al igual que dos alias equivalentes tras recortar espacios.
- [x] CA-3 · Alcance del constructor.
  - **Prueba Observada**: el orquestador con agente de prueba envió la opción a build e implement. No llegó a la especificación, auditoría ni consolidación aun con roles compartidos.
- [x] CA-4 · Aviso y corrección.
  - **Prueba Observada**: Ruff real devolvió F821 para un nombre sin definir. Tras corregirlo o con solo F401 el hook quedó en silencio. Sin modificaciones ni caché. Se acotó un informe largo a 4000 caracteres de contexto.
- [x] CA-5 · Límites y fallos.
  - **Prueba Observada**: se omitieron escapes por enlace y archivos ajenos. El hook rechazó el ejecutable interno, incluso por enlace. El binario ausente, el fallo y el timeout produjeron un error genérico.
- [x] CA-6 · Comando de contenedor.
  - **Prueba Observada**: el comando de Docker conservó los montajes y el entorno. En bwrap, con /workspace y Ruff en la ruta de la imagen, apareció F821 y se silenció tras corregirlo. Falta ensayar la imagen Docker real antes de activarlo allí.
- [x] CA-7 · Recepción en Claude Code local.
  - **Prueba Observada**: Claude Code 2.1.358 con servidor local simulado, sin credenciales. Tres secuencias con el piloto apagado y encendido. Write con F821 en proyecto mínimo y con copia de la configuración de RAN-city. Write y Edit con TID251 en una tienda ficticia que restringe una dependencia. Solo con el piloto encendido apareció el aviso en la siguiente petición y desapareció al corregir. No se reenvió el código del hook. El original de RAN-city quedó idéntico. El servidor programó las ediciones, por lo que queda por medir la decisión de un modelo real.

Veredicto local de Codex **APPROVED** para el piloto desactivado. Pasaron 2374 pruebas Python en 55 lotes, incluidas 18 de B1, Ruff y compass check. Las 39 entradas del backlog mantienen claves, jerarquía, orden y estado. Sin prueba de producción.
