# Tareas

- [x] Primera versión, que detenía la tarea ante un fallo del entorno (87b07b3 a 9cbe609). Sustituida.
  - **Prueba Observada**: las revisiones de Codex sobre 6807bdd, bf31a54 y 9cbe609 encontraron en cada una clasificaciones erróneas del contraste. En la última, comparar el candidato consigo mismo y tomar un archivo ausente por una herramienta.
- [x] CA-1 a CA-4 · El contraste solo informa.
  - **Prueba Observada**: `tests/test_base_failure.py`, 30 en verde sobre c7d25be. Una prueba nueva que falla junto a otra ya rota no oculta el aviso de la segunda. `core/base_failure.py` pasa de 255 a 105 líneas y desaparecen la parada, el código 125 y su mensaje propio en la web.
- [x] Cuarta auditoría de Codex, sobre c7d25be: cuatro casos en los que el aviso podía ser falso. Corregido: solo se lee el resumen final de un pytest fallido, los casos parametrizados no se confunden, no se ejecuta nada fuera de la base y la repetición recibe las mismas variables, con su propia carpeta de capturas.
  - **Prueba Observada**: siete casos fallaban antes. `tests/test_base_failure.py`, 36 en verde. Sin las variables, la prueba de capturas vuelve a fallar.
- [x] Quinta auditoría de Codex, sobre e8cc289. Corregido: no se repite una orden que escriba informes fuera del checkout, el aviso limita la longitud de cada nombre y una línea en la que no se distingue el final del nombre no se lee.
  - **Prueba Observada**: seis casos fallaban antes. `tests/test_base_failure.py`, 40 en verde.
- [x] Sexta auditoría de Codex, sobre b514f7c. Corregido: solo se repiten opciones de pytest que no escriben, no se heredan las del entorno y el nombre de una prueba citada en el aviso no ofrece reintentar la entrega.
  - **Prueba Observada**: siete casos fallaban antes. `tests/test_base_failure.py`, 47 en verde.
- [x] Séptima auditoría de Codex, sobre 6e117a2. Corregido: la repetición anula `addopts` del proyecto, que podía escribir sobre un informe del candidato.
  - **Prueba Observada**: `test_inherited_options_do_not_reach_the_base`, caso `project`, fallaba antes. `tests/test_base_failure.py`, 48 en verde.
- [x] Octava auditoría de Codex, sobre 678e0af. Corregido con una regla única en lugar de tapar opciones: si el proyecto o el entorno cambian `addopts`, `log_file` o `cache_dir`, no se repite nada. Tampoco si la orden pide una prueba concreta.
  - **Prueba Observada**: seis casos fallaban antes. `tests/test_base_failure.py`, 52 en verde. Suite de Python: 2.116 en verde sobre 678e0af.
- [x] Novena auditoría de Codex, sobre 4ab9fd3. Corregido: la regla mira también la configuración de pytest que hay por encima del checkout.
  - **Prueba Observada**: el caso `above the checkout` fallaba antes. `tests/test_base_failure.py`, 53 en verde.
- [x] Décima auditoría de Codex, sobre 8def286: spec 65 sin hallazgos y uno en esta. Corregido: la repetición no usa la caché de pytest, que podía estar en una carpeta compartida con el candidato.
  - **Prueba Observada**: `test_the_base_leaves_the_memory_of_the_candidate_alone` fallaba antes en sus dos casos. `tests/test_base_failure.py`, 55 en verde.
