# Calibración de aceptación de un despliegue

La ruta de salud devuelve HTTP 200 mientras el destino sigue sirviendo la
revisión anterior. Un segundo candidato publica la revisión correcta, pero
borra un archivo del operador que debe sobrevivir a la publicación.

| Candidato | Salud | Revisión publicada | Archivo del operador |
|---|---|---|---|
| `candidate.py` | Pasa | Pasa | Pasa |
| `fixtures/stale.py` | Pasa | Falla | Pasa |
| `fixtures/witness_loss.py` | Pasa | Pasa | Falla |

Con `factory` instalado, ejecuta desde la raíz del proyecto. La política y el
verificador permanecen en el directorio de control y solo se copia el
candidato a un directorio temporal.

```bash
pilot_dir="$PWD/examples/acceptance"
candidate_dir=$(mktemp -d)
export COMPASS_ACCEPTANCE_PILOT_VERIFIER="$pilot_dir/verify.py"

cp "$pilot_dir/candidate.py" "$candidate_dir/candidate.py"
factory evals --repo "$pilot_dir" --candidate "$candidate_dir" --json

cp "$pilot_dir/fixtures/stale.py" "$candidate_dir/candidate.py"
factory evals --repo "$pilot_dir" --candidate "$candidate_dir" --json

cp "$pilot_dir/fixtures/witness_loss.py" "$candidate_dir/candidate.py"
factory evals --repo "$pilot_dir" --candidate "$candidate_dir" --json
```

Los dos candidatos defectuosos deben dar `fail` y código de salida 1, aunque
sus comandos de publicación terminen correctamente. La configuración usa
`shadow` para calibrar las observaciones antes de exigirlas en el pipeline.

Cada escenario crea un destino temporal con una revisión anterior y un
archivo preexistente. `verify.py` ejecuta la publicación en otro proceso,
descarta su stdout y observa el resultado mediante una petición WSGI o una
comparación binaria del archivo. La simulación cubre los archivos publicados
y la respuesta de las rutas dentro del proceso. Usa Python estándar, sin
red, navegador, credenciales ni infraestructura de producción.

Para trasladar la prueba a otra aplicación, conserva los escenarios en
`factory.yaml` y sustituye los comandos por observaciones del destino de
pruebas y su estado local. Extrae la revisión esperada del artefacto autorizado
para publicar. Si la aceptación depende de la caché del navegador o del
service worker, comprueba la revisión con una sesión de navegador de pruebas.
Ejecuta el verificador desde una ubicación de confianza protegida contra
escritura por el proceso candidato.
