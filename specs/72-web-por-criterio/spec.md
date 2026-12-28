# 72 · Qué prueba de la web demuestra cada criterio

Continúa la 71 con Vitest y Playwright. Ejemplo observable: CA-1 cita `web/tests/e2e/chat.spec.ts::Filtro > oculta un proyecto`. La PR dice que esa prueba pasó en `mobile` y falló en `desktop`. Solo informa: no cambia riesgo, permisos ni fusiones.

- CA-1 · new-seam-test · `tests/test_criterion_tests.py` · Un criterio puede citar `ruta.test.ts::título`, con la ruta desde la raíz del repositorio. El título es el completo (`grupo > prueba`) o solo el de la prueba si en ese archivo es único. Su resultado sigue los estados y la vigencia de la 71.
- CA-2 · new-seam-test · `tests/test_criterion_tests.py` · Con Playwright se ve el resultado de cada proyecto (`mobile`, `desktop`) y cuenta el peor. `[mobile]` al final limita la cita a ese proyecto. Una prueba que solo se ejecutó en uno muestra solo ese.
- CA-3 · new-seam-test · `tests/test_criterion_tests.py` · Nunca se atribuye éxito por un título parecido o repetido, otro archivo, una prueba omitida o de fallo previsto, ni un informe ausente o ilegible. Si ningún informe incluye el archivo citado queda PENDIENTE, aunque exista el de otra herramienta. Si lo incluye sin la prueba, AUSENTE.
- CA-4 · new-seam-test · `tests/test_criterion_tests.py` · La fábrica no cambia ninguna orden de la web. El proyecto deja su informe JSON en `COMPASS_ARTIFACTS_DIR`, como ya hace con las capturas. Los proyectos que no lo dejan se comportan igual que antes. El recorrido real del orquestador lee los informes antes de limpiar la carpeta.
- CA-5 · existing-test · La web de kband deja los dos informes cuando existe esa variable, y sin ella funciona como siempre.

Por qué así: `npm run test` no dice qué herramienta hay detrás, y añadir opciones a una orden desconocida puede romper una entrega normal.

Fuera: pantallas, comparar con la base, vetos y otros formatos. Una prueba de Playwright que pasa al reintentar cuenta como pasada.

Vitest da por pasada una prueba `it.fails` y su informe no permite distinguirla.

Límite conocido: el informe lo escribe el proceso del candidato. Sirve para informar, no para autorizar.
