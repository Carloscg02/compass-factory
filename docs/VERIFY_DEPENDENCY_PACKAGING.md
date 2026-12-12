# Empaquetado Universal de Dependencias para Verificación Aislada (`verify_docker`)

> **Estado**: Nota de diseño diferido (ver [`docs/brain/deferred.md`](brain/deferred.md)). Documenta las limitaciones del setup actual de Spec 16 y las opciones limpias para convertirlo en un producto "instalar y usar" para cualquier repositorio y usuario.

---

## 1. El Problema Real: Dos Capas de Dependencias Distintas

Cuando `compass-factory` ejecuta la etapa `verify` (`test_cmd`, `lint_cmd`, `e2e_cmd`, `compass check`) dentro de un contenedor aislado con `network: none` (`DockerChecker`), intervienen **dos capas de dependencias independientes**:

| Capa | Qué contiene | Quién la define |
| :--- | :--- | :--- |
| **Capa 1 — Runtime de la Fábrica** | `compass-factory`, `compass-harness` (`compass check`), Python/Node base, binarios de navegador Playwright (`ms-playwright`) | La propia fábrica (común a todos los proyectos que ejecuten esos runners/checkers) |
| **Capa 2 — Dependencias del Repo Objetivo** | `pyproject.toml` / `requirements.txt` (ej. `fastapi`, `httpx`, `numpy`), `package.json` / `package-lock.json` (`node_modules` con React, Vite, `@playwright/test`, etc.) | **Cada repositorio concreto** sobre el que trabaja la fábrica (un backend Python, una app Node, o el propio `compass-factory` en *dogfooding*) |

### Por qué el setup actual funciona en la VPS pero sigue siendo un *workaround*

En Spec 16 se dejó operativo el flujo completo en contenedor aislado, pero con dos pasos manuales en la imagen final de la VPS (`compass-factory-verify:latest`):

1. **`compass-harness` instalado desde copia local**: como todavía no está publicado como paquete instalable estándar (`PyPI` o Git URL pública en `Dockerfile.verify`), hubo que copiarlo manualmente durante el build de la imagen.
2. **`web/node_modules` pre-horneado en `/opt/web-node-modules` + symlink `/node_modules`**: como `DockerChecker` corre con `network: none` (para aislar el código bajo prueba), dentro de un `git worktree` limpio no existe `web/node_modules`. Pre-hornear el `package-lock.json` de `compass-factory` en la imagen resuelve el *dogfooding* actual, pero tiene dos límites claros:
   - Si se añade una dependencia nueva a `web/package.json` (o a `pyproject.toml`), la imagen queda desactualizada hasta reconstruirla manualmente.
   - Si otro usuario clona `compass-factory` para usarlo contra **su propio proyecto** (por ejemplo un repo Python con otras librerías o un frontend distinto), la imagen genérica no tendrá las dependencias de Capa 2 de ese proyecto listas con `network: none`.

---

## 2. Objetivo Producto ("Instalar y Listo")

Que cualquier persona pueda:
1. Instalar la fábrica con un comando sencillo (`pip` / `uv tool install` / imagen oficial).
2. Apuntar a **cualquier repositorio** (Python, JS/TS, multi-stack) sin construir imágenes Docker a mano por cada librería nueva ni ensuciar el host.

---

## 3. Opciones Limpias a Evaluar en el Futuro

### Capa 1 (Fábrica)
- Publicar `compass-harness` como paquete instalable (`PyPI` o repositorio Git público) para que `docker/Dockerfile.verify` lo instale de forma declarativa y reproducible sin archivos locales.
- Publicar imágenes base oficiales multi-arch (`linux/amd64` + `linux/arm64` en `ghcr.io`) con versiones fijadas de Python, Node, `compass-harness` y navegadores Playwright (`ms-playwright`).

### Capa 2 (Dependencias por Repositorio Objetivo)

1. **Opción A — Imagen derivada declarativa por repositorio (Cacheada por hash de *lockfile*)**:
   - Permitir en `factory.yaml` del repo declarar un `verify_docker.dockerfile` o lista de manifiestos (`pyproject.toml`, `package-lock.json`).
   - Antes de ejecutar `verify`, la fábrica calcula el hash de esos manifiestos y construye/reutiliza automáticamente una imagen cacheada `compass-verify-<repo>-<hash>` en el daemon Docker local.
   - **Pros**: `verify` sigue ejecutando con `network: none` puro y máxima reproducibilidad; si `package-lock.json` cambia, se reconstruye solo una vez.
   - **Contras**: Requiere espacio en disco para capas por repo y primer build más lento al cambiar dependencias.

2. **Opción B — Fase `setup` con caché persistente + `verify` offline (`network: none`)**:
   - Separar la hidratación de dependencias (`worktree_setup_cmd` usando volúmenes de caché compartidos de `uv` / `pip` / `npm` en contenedor con red restringida solo a registro) de la ejecución de `verify` (`network: none`).
   - **Pros**: No requiere construir una imagen Docker distinta por cada cambio en `pyproject.toml` o `package.json`.
   - **Contras**: Hay que diseñar bien el aislamiento de red/permisos durante la fase `setup` (para no exponer secretos ni el host durante `npm install` / `pip install`).

---

## 4. Criterio para Retomarlo

Retomar este diseño al preparar el **empaquetado open-source** de `compass-factory` / `kband-factory` (Fase 4B / 5), una vez validado el uso diario en repositorios reales.
