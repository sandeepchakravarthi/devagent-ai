// Runtime settings come from Vite env variables (frontend/.env), never literals in code.
export const API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? "";
export const API_PREFIX: string = import.meta.env.VITE_API_PREFIX || "/api/v1";
export const TOKEN_STORAGE_KEY = "devagent.session";
