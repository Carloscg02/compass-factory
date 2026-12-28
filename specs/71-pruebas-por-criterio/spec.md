# 71 · Qué prueba de Python demuestra cada criterio

Incremento de 3.4 sobre 6bdf256. Al revisar una entrega, Carlos quiere ver, para cada criterio que cita una prueba de pytest, si esa prueba se ejecutó en la revisión comprobada y qué pasó. Solo informa: no cambia riesgo, permisos ni fusiones.

Ejemplo observable: el criterio CA-1 cita `tests/test_app.py::test_ok`. La suite pasa. La PR dice que CA-1 está demostrado por esa prueba. Si la prueba se omite, falla o no existe, lo dice, aunque el resto de la suite esté en verde.

- CA-1 · new-seam-test · La PR y el resumen compacto dan por criterio el resultado de la prueba citada: PASS, FAIL, ERROR, OMITIDO o AUSENTE. Un criterio parametrizado exige que pasen todos sus casos. Con varias pruebas citadas cuenta la peor.
- CA-2 · new-seam-test · Nunca se atribuye éxito por citar solo un archivo, por una prueba con nombre parecido, por skip o xfail, por un informe ausente o ilegible, ni por un recibo obsoleto. Citar solo un archivo queda pendiente con el motivo.
- CA-3 · new-seam-test · El informe sale de la única ejecución normal de la suite. Solo se pide si algún criterio cita `archivo.py::prueba` y `test_cmd` es un pytest claro sin `--junitxml`. En otro caso la orden no cambia. El recibo guarda la orden original. No se usa PYTEST_ADDOPTS: lo heredarían los pytest que lancen las propias pruebas.
- CA-4 · new-seam-test · Recorrido real del orquestador con SubprocessChecker y pytest de verdad, en éxito y con la prueba citada omitida. Los recibos antiguos se leen igual. La lectura de las specs 68 y 70 no cambia si no hay pruebas citadas con informe.

Discovery y la plantilla del contrato piden `archivo.py::prueba`, también para pruebas por escribir. Pedían solo el archivo y casi todas las entregas habrían quedado pendientes.

El recibo guarda por prueba citada solo su identificador y su resultado, sin mensajes ni salida.

Fuera: Vitest y Playwright (72), juzgar si la prueba es pertinente (lo contrasta el Auditor), que el constructor cambie la prueba citada, compararla con la base, vetos de fusión y pantallas.

Límites conocidos: una orden que encadena varias con `&&` u otra sintaxis de shell no deja informe. El informe lo escribe el proceso que ejecuta el código del candidato: sirve para informar, no para autorizar.
