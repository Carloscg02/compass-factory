---
name: mentor-guide
description: Generador bajo demanda de guias educativas tecnicas (guides/<slug>-GUIDE.md) con doble lente y entrevista previa.
---

# Mentor Guide Skill

Define el protocolo para redactar guias didacticas profundas en `guides/` para el proyecto `compass-factory`.

## 1. Disparador
Se activa cuando el usuario solicita una explicacion profunda, un tutorial o cuando se cierra un hito relevante y se requiere transferir conocimiento pedagogico.

## 2. Entrevista Previa Obligatoria (Discovery Gate)
**PROHIBIDO** generar una guia a ciegas con relleno sobre conceptos que el usuario ya domina. Antes de crear `guides/<slug>-GUIDE.md`:
1. Analiza el codigo y la spec cerrada para identificar los **3 a 5 conceptos tecnicos no triviales** (concurrencia, persistencia, algoritmos, protocolos, infraestructura o teoria de dominio).
2. Pregunta al usuario (preferiblemente con seleccion multiple) **que temas concretos quiere cubrir desde los fundamentos** y que nivel de profundidad necesita, incluyendo siempre la opcion de **no generar la guia** si ya domina todos los conceptos.
3. Omite por completo cualquier tema que el usuario no seleccione (ej. arquitectura base o TDD si ya los domina).

## 3. Enfoque de Doble Lente y Profundidad desde los Fundamentos
Cada tema seleccionado en `guides/<slug>-GUIDE.md` debe explicarse **desde los primeros principios** (el *por que* fisico/sistemico, modos de fallo reales y trade-offs, sin definiciones superficiales), combinando segun aplique:
1. **Lente de Ingenieria de Software**:
   - Mecanica interna (disco, memoria, red, concurrencia, atomicidad), modos de fallo y trade-offs reales.
2. **Lente de Dominio Tecnico**:
   - Dominio especifico del proyecto: `Autonomous AI Software Factories, Multi-Agent Orchestration & Distributed Systems`.
   - Conceptos teoricos y practicos propios de dicho dominio aplicados en el codigo del repositorio.

## 4. Estructura Didactica
- Introduccion breve al problema concreto que resuelve el modulo.
- Fundamentos teoricos y mecanica interna **unicamente de los temas elegidos** (diagramas Mermaid cuando aporten claridad).
- Diseccion del codigo implementado en el repositorio (referenciando archivos, lineas y funciones exactas).
- Trampas comunes, lecciones aprendidas y buenas practicas recomendadas.
