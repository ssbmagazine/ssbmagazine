// Vite "?raw" imports (schema SQL templates in tests).
declare module "*.sql?raw" {
  const sql: string;
  export default sql;
}
