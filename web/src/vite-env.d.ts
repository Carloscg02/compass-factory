/// <reference types="vite/client" />
/// <reference types="vite-plugin-pwa/react" />

interface ImportMetaEnv {
  /** "1" exposes the internal /_kitchen primitives route in builds (E2E only). */
  readonly VITE_ENABLE_KITCHEN?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
