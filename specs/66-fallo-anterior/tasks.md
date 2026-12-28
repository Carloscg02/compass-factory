# Tareas

- [x] Primera versión, que detenía la tarea ante un fallo del entorno (87b07b3 a 9cbe609). Sustituida.
  - **Prueba Observada**: las revisiones de Codex sobre 6807bdd, bf31a54 y 9cbe609 encontraron en cada una clasificaciones erróneas del contraste. En la última, comparar el candidato consigo mismo y tomar un archivo ausente por una herramienta.
- [x] CA-1 a CA-4 · El contraste solo informa.
  - **Prueba Observada**: `tests/test_base_failure.py`, 30 en verde. Una prueba nueva que falla junto a otra ya rota no oculta el aviso de la segunda. `core/base_failure.py` pasa de 255 a 105 líneas y desaparecen la parada, el código 125 y su mensaje propio en la web.
