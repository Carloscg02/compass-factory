# 39 · Banco de pruebas de la fábrica con casos reales (4.1)

Las reglas de la fábrica se corrigen cuando algo ya ha fallado, y nada comprueba que la siguiente mejora no reabra un fallo anterior. Esta entrega congela seis incidentes propios y compara con ellos dos versiones de las reglas. No llama a ningún modelo.

## Criterios

- CA-1 · new-seam-test · `evals/factory-bench/` contiene cuota dura frente a transitoria, comprobaciones de frontend omitidas, aceptación de cola, PWA sin JavaScript y riesgo por tamaño, además de la traza saneada de la 3.2 con rechazo repetido, corrección válida y defecto cruzado.
- CA-2 · new-seam-test · Cada caso guarda origen, evidencia, versión base, entrada, resultado esperado y un fallo de control. Un caso incompleto se rechaza. La sonda que ejecuta las reglas nunca recibe el resultado esperado.
- CA-3 · new-seam-test · Cada caso se ejecuta con la versión base y la candidata en copias desechables. Una sonda que intente usar red, lanzar procesos, escribir fuera de su carpeta o abrir una base de datos ajena invalida la comprobación, aunque el código oculte el error. No recibe credenciales ni toca la cola real.
- CA-4 · new-seam-test · El informe da por caso detección, regresiones, bloqueos erróneos, resultados inconclusos y duración, en texto y en JSON. Repetirlo con la misma entrada da el mismo veredicto y la misma huella.
- CA-5 · new-seam-test · `factory bench` termina con 1 si la candidata pierde una detección, bloquea algo correcto o elimina una regla, y con 2 si algo no se puede ejecutar o queda inconcluso, en la base o en la candidata y aunque la política esté pendiente. Si el fallo de control de un caso no se detecta, ese caso no cuenta como superado.
- CA-6 · new-seam-test · Una política pendiente se muestra sin impedir la ejecución. Puede faltar su regla solo si tampoco existía en la base. Si la base ya acertaba y la candidata falla, cuenta como regresión aunque esté pendiente.
- CA-7 · new-seam-test · En un clon sin historial se usa el resultado congelado de la versión base y el informe lo declara. Con historial, lo congelado coincide con lo que hace esa versión.
- CA-8 · new-seam-test · El historial de cambios desde la Spec 25 se clasifica con las dos versiones y muestra qué decisiones cambian y por qué motivo. No se presenta como verdad y declara lo que falta.

## Decisiones

- **Banco de reglas, no de modelos.** Comparar agentes o modelos con gasto corresponde a la 4.4.
- **Versión base por caso.** Cada incidente se compara con la revisión anterior a su corrección. La cola no tuvo un fallo previo, así que su base ya acierta y el caso vigila que siga así. `--baseline` permite usar una revisión o carpeta común, por ejemplo `master`.
- **Observaciones grabadas en la PWA.** El caso reproduce las salidas obtenidas con Chromium y no abre un navegador. El control real sigue en `examples/acceptance-pwa/negative_control.py`.
- **Resultados de la 3.6 congelados antes de escribirla.** Tres comprobaciones de riesgo quedan pendientes con la clave de esa ficha.
- **Aislamiento.** Proceso aparte, entorno vacío, carpeta temporal y bloqueo de red, procesos y escrituras desde Python. Evita accidentes en código propio. No es una jaula para código hostil. Quedan fuera la lectura de archivos, las llamadas con `dir_fd` o sobre descriptores ya abiertos, `os.mkfifo`, `ctypes` y las extensiones en C.

## Registro de Cobertura Pendiente

- El orden real de los rechazos de la 3.2 no está en el repositorio. La traza usa uno compatible con los totales.
- El historial no guarda el contenido de los diffs, así que no mide si un cambio debilita tests.
- Los casos de cuota y del freno prueban las reglas, no que el orquestador las llame. Esa parte la cubren las pruebas de las Specs 31 y 38.
- La integración continua descarga el repositorio sin historial. Allí se omite comparar lo congelado con las versiones base, que se comprueba en local.
- El banco solo cubre los puntos de las reglas que ejercitan sus casos. Un resultado correcto no acredita el resto de la fábrica.
