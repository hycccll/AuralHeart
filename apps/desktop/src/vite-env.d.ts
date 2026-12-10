/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** core 服务地址，默认 http://127.0.0.1:8787 */
  readonly VITE_CORE_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
