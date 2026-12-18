/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_PDF_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
