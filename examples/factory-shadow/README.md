# Aceptación de la cola de compass-factory

El escenario `queue-dependencies` observa el orden en que SQLite entrega tareas
al reabrir la cola. Encola una tarea principal, una dependiente y otra independiente.
Mientras la primera sigue en curso, la independiente puede avanzar. La siguiente
petición debe indicar que no hay trabajo disponible. Al completar la primera
tarea se libera la dependiente. La salida esperada es `parent independent idle child`.

## Probar desde la raíz del proyecto

```bash
/usr/bin/python3 -I -S -B examples/factory-shadow/verify.py
pytest -q tests/test_factory_shadow.py
```

El script importa el candidato desde `./src` con Python 3.12 o posterior y su
biblioteca estándar. Usa una base SQLite temporal en `/tmp` y desactiva la
escritura de bytecode. Cada ejecución necesita un proceso Python, sin red,
credenciales, Git, Node ni llamadas a modelos. El coste en Docker incluye
también el arranque de un contenedor de verificación.

La prueba con pytest usa las dependencias de desarrollo del proyecto. El control
negativo desactiva el filtro de dependencias en una copia temporal del candidato.
El proceso sale con código 0 y muestra `parent child independent idle`. La
comparación con la política debe producir `fail`.

## Activar solo para compass-factory

1. Instala una copia de [verify.py](verify.py) fuera de los worktrees, en una
   ruta legible por el contenedor. Ajusta `source` en el ejemplo siguiente.
2. En el `factory.yaml` de control de este proyecto, integra el montaje en
   `verify_docker` conservando la imagen, las opciones y los montajes existentes.
   La lista `extra_mounts` reemplaza la heredada.

   ```yaml
   verify_docker:
     enabled: true
     image: compass-factory-verify:latest
     network: none
     extra_mounts:
       - source: /opt/evals/v1/factory-shadow.py
         target: /opt/factory-shadow.py
         read_only: true
   ```

3. Incorpora el fragmento [acceptance.yaml](acceptance.yaml) al mismo archivo de
   proyecto. La configuración global afectaría a otros repositorios.
4. Calibra con una copia desechable del candidato.

   ```bash
   factory evals --repo "$CONTROL" --candidate "$CANDIDATE" --repeat 3 --json
   ```

En `shadow` el escenario se ejecuta tras superar los checks y registra evidencia
sin vetar la entrega. Solo cubre el orden de asignación de la cola. El script
ejecuta código del candidato en el mismo proceso. Usa el contenedor aislado y
evita montar datos de producción.
