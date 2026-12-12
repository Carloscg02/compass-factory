# De los incidentes a la política de aceptación

## Referencias

- [Mohamed Hegazy, Claude Code](https://claude.dev/blog/our-prs-doubled-every-45-days/) separa la clasificación del cambio de la decisión de aprobación. Su equipo contrasta la política con incidentes y reversiones, y ajusta reglas por producto. El aumento de PR y la reducción observada de reversiones no demuestran causalidad ni predicen el resultado de esta fábrica.
- [Marina Wyss, curso de evals](https://www.marinawyss.com/blog/ai-evals-course) propone partir de trazas, agrupar fallos, definir qué cuenta como éxito y comprobar primero el estado final. Aplicamos comprobaciones programáticas donde hay un resultado inequívoco. Las decisiones cualitativas continúan en la auditoría.

## Qué medir

| Incidente | Observable independiente | Ejemplo de falso verde |
| --- | --- | --- |
| El agente dice que escribió un archivo | Comparar su contenido desde un proceso aparte | Texto OK sin archivo |
| CI/CD instala otra revisión | Consultar la marca del build servido y contrastarla con la candidata | HTTP 200 con una versión anterior |
| Despliegue que descarta estado local | Verificar un fichero testigo tras dos despliegues en staging | La UI se ve bien y han desaparecido datos |
| Auditorías sucesivas discrepan | Número de correcciones, resultado funcional y resolución humana | Considerar cada comentario un defecto probado |

## Calibración por proyecto

1. Reproducir incidentes en entornos aislados. Para cada escenario guardar al menos un candidato correcto y uno defectuoso que pase los checks ordinarios.
2. En observación registrar por intento el criterio, resultado, duración y huella de la suite. Comparar contra una inspección humana del producto. Separar errores del evaluador de fallos del candidato.
3. Contar falsos verdes sobre candidatos incorrectos y falsos bloqueos sobre candidatos correctos. Separar tareas de intentos para no contar una reparación tres veces. Revisar duración y rondas de revisión junto a PR revertidas y defectos posteriores.
4. Promover una suite a obligatoria solo con resultados reproducibles y cobertura conocida. Si cambia la huella, comparar las dos versiones sobre los mismos casos. No extrapolar un ejemplo sintético a producción.

El objetivo no es maximizar PR. Un caso que emite una constante o se limita a preguntar al propio candidato si funciona no demuestra el resultado. Una tarea que afecta a producción sigue necesitando políticas de despliegue específicas y una forma de restaurar el estado.
