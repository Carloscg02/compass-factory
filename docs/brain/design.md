# Design Contract: `kband` Control Center (PWA)

> Contrato visual vinculante (skill `ui-design`). Toda UI en `web/` consume estos tokens. Sin valores magicos.

## 1. Aesthetic Direction
- **Arquetipo**: `precision-light` — lienzo blanco puro continuo (feed de X) + sobriedad tecnica e instrumentacion hardware dot-matrix (Vercel / Nothing / Teenage Engineering sobrio). Modo oscuro nativo (`system` | `light` | `dark`), negro puro OLED.
- **Identidad `kband`**: `K` LED dot-matrix monocroma (reticula `11×12`, `80` puntos circulares) + wordmark `kband` dot-matrix (`4×7` por glifo, `62` puntos). SVG propio en `web/src/brand/` (`KMark`, `Wordmark`), `favicon.svg` con `prefers-color-scheme`, `apple-touch-icon` 180px claro (K negra sobre blanco) y PNG `192`/`512` (`any` + `maskable`).
- **Atmosfera**: instrumento de precision, silencioso. El color es una senal geometrica, nunca decoracion SaaS.

## 2. Design Tokens
Declarados como CSS vars en `web/src/styles/tokens.css` y expuestos en Tailwind v4 via `@theme inline`. Tema por `data-theme` en `<html>`.

| Token | Light | Dark | Uso |
|---|---|---|---|
| `surface` | `#FFFFFF` | `#000000` | Lienzo unico de toda la app |
| `surface-elevated` | `#FFFFFF` | `#0A0A0A` | Sheets, modals, popovers (siempre con borde `1px`) |
| `surface-subtle` | `#FAFAFA` | `#0F0F0F` | Bloques de codigo/diff, inputs, hover de fila |
| `text-primary` | `#0A0A0A` | `#EDEDED` | Titulos, cuerpo |
| `text-secondary` | `#525252` | `#A1A1A1` | Metadatos |
| `text-muted` | `#8F8F8F` | `#6E6E6E` | Timestamps, placeholders, labels de estado |
| `border-subtle` | `#EBEBEB` | `#1F1F1F` | Divisores `1px` entre filas/secciones |
| `border-strong` | `#D4D4D4` | `#2E2E2E` | Inputs, bloques de diff, previews |
| `accent-primary` | `#0A0A0A` | `#EDEDED` | Boton primario (relleno), foco, tab activa |
| `accent-contrast` | `#FFFFFF` | `#000000` | Texto sobre `accent-primary` |
| `signal-running` | `#2F6FEB` | `#5B9BFF` | `RUNNING`, tira LED de progreso, SSE vivo |
| `signal-attention` | `#B7791F` | `#F0B232` | `AWAITING_APPROVAL`, ADR pendiente, contador |
| `signal-pass` | `#1A7F37` | `#3FB950` | `PASS`, `COMPLETED`, lineas `+` |
| `signal-fail` | `#CF222E` | `#F85149` | `FAIL`, `FAILED`, lineas `-`, errores |
| `signal-idle` | `#A3A3A3` | `#525252` | `QUEUED`, `CANCELLED`, `PAUSED_COOLDOWN` |
| `diff-add-bg` / `diff-del-bg` | `signal-pass` / `signal-fail` al 8 % | idem al 12 % | Fondo de linea de diff |
| `overlay` | `rgb(0 0 0 / .32)` | `rgb(0 0 0 / .64)` | Backdrop de sheet/modal |

- **Dimensiones de senal y tipografia display**: `--spacing-glyph: 13px` (glifo LED `5×5`), `--spacing-progress: 5px` (tira LED de progreso), `--font-display` (`Doto Variable` self-hosted).
- **Radios**: `0` filas y secciones · `6px` botones, inputs, bloques de codigo/diff, previews · `12px` solo esquinas superiores de bottom-sheet · `9999px` toggles/radios.
- **Sombras**: ninguna en lienzo. Solo sheets/modals: `0 8px 24px rgb(0 0 0 / .08)` (light) / ninguna (dark, basta el borde).

## 3. Typography & Spacing
- **Familias** (self-hosted, subset latin, sin CDN): `Inter Variable` (UI), `JetBrains Mono Variable` (codigo, IDs, consola) y `Doto Variable` (peso `700`, `ROND 100` en `.font-display`, reservada exclusivamente para titulos cortos de espacio en `ViewHeader` y H1 de login; nunca en titulos de tarea, diffs, codigo, logs, cuerpo ni tablas). Fallback `system-ui` / `ui-monospace`.
- **`tabular-nums` obligatorio** (clase utilitaria `.num`) en metricas, tiempos, tokens, costes, contadores y `+N -M`.
- **Escala**: `12` meta/labels · `13` mono/diff · `14` cuerpo denso desktop · `15` cuerpo movil · `17` titulo de fila/vista movil · `20` titulo de vista desktop · `24` solo login. Pesos `400/500/600` (display `700`); titulos `-0.01em`.
- **Lenguaje de senales dot-matrix** (prohibido el punto generico `6px` SaaS):
  - **Encabezados de seccion (`Section`)**: sin puntos de color; tipografia mono `12px uppercase` `text-muted` con prefijo `//` opcional y contador `.num` en color `signal-*` cuando `tone` esta activo (`count > 0` o estado explicito).
  - **Filas y labels de estado (`SignalGlyph` + `StatusLabel` / `SignalLabel`)**: matriz SVG `5×5` de `13px` (`size-glyph`) donde cada tono aporta forma geometrica propia ademas de color (`pass` = `✓`, `fail` = `×`, `attention` = `!`, `running` = rombo cardinal de 4 LEDs en persecucion horaria, `idle` = `···` en espera).
  - **Telemetria SSE (`TelemetryGlyph`)**: tira de 3 LEDs horizontales (`signal-running` fija en vivo; secuencia escalonada `signal-idle` al conectar/reconectar).
  - **Estados vacios (`EmptyState`)**: motivo discreto de matriz de puntos en espera (`aria-hidden`) sobre el titulo cuando no es compacto.
- **Ritmo**: multiplos de `4px`. Gutter `16px` movil / `24px` desktop. Fila: `min-h 56px` movil / `48px` desktop, padding vertical `12px`.
- **Layout**: `< 1024px` barra inferior `49px + env(safe-area-inset-bottom)`; `>= 1024px` rail `220px` + columna de lectura `max-w 720px` (diff/evidencias hasta `1100px`). Targets tactiles `>= 44px`.
- **Movimiento**: `150ms ease-out` (hover/press), `200ms` (sheet/disclosure). Secuencia LED escalonada (`steps(1, end)`) en `running`, pulso del mark en carga y barrido de progreso desactivados con `prefers-reduced-motion`.

## 4. Component & Anti-Slop Rules
1. **Ley 1 Anti-Slop**: cero gradientes, glows, glassmorphism, ilustraciones IA, emojis decorativos, puntos SaaS genericos o hero+3 tarjetas. Iconos `lucide-react` `1.5` stroke, `16/20px`, monocromos.
2. **Ley 2 Tokens**: prohibido hex/px sueltos en componentes; solo clases mapeadas a tokens (`bg-surface`, `text-muted`, `border-subtle`...). Verificable por grep en CI.
3. **Ley 3 Cuatro estados**: toda vista async implementa `Loading` (skeleton con geometria final de filas), `Empty` (frase util + accion), `Error` (mensaje + `Reintentar`) y `Populated`.
4. **Ley 4 Interaccion**: `:hover` = `surface-subtle`; `:active` = opacidad `.72`; `:focus-visible` = anillo `2px accent-primary` offset `2px`.
5. **Botones**: primario relleno `accent-primary`; secundario borde `border-strong`; destructivo = texto `signal-fail` sin relleno. Uno primario por vista.

### Anti-Carditis (regla dura)
- **PROHIBIDO**: tarjetas redondeadas flotantes sobre fondo gris, franjas laterales de color, badges/pills pastel, sombras en filas, tarjetas dentro de tarjetas.
- **Lienzo continuo**: todo vive sobre `surface` separado por divisores `1px border-subtle` a sangre (como X / Vercel). Secciones = encabezado `12px` uppercase `text-muted` + divisor.
- **Bordes solo en fronteras reales**: bloques de diff/codigo/consola, previews multimedia, inputs/compositor, sheets/modals.
- **ADR / Aprobacion**: filas seleccionables `1..3` (radio nativo accesible, numero mono, titulo + tradeoff en `text-secondary`) bajo un encabezado de seccion `tone="attention"` y glifo `!` en la cabecera de bloque; confirmacion con boton primario. Nunca tarjetas de opcion.
- **Progreso en vivo**: fila limpia `SignalGlyph(running) · titulo · etapa actual (n/N) · tiempo .num` + tira LED dot-matrix `5px` (`h-progress`, `.kb-led-strip`) `signal-running` a sangre bajo la fila + disclosure discreto `Consola` (bloque mono `surface-subtle`, max `12` lineas, autoscroll).
- **Estados en listas**: `SignalGlyph` + label mono; jamas fondo de color de fila completa.
