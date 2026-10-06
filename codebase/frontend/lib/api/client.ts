import createClient from "openapi-fetch";
import type { paths } from "./schema";

// The browser and the Next.js server both call the backend over HTTP; the frontend never touches the
// database. Use 127.0.0.1 or localhost: the backend refuses other Host names and foreign origins.
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

export const api = createClient<paths>({ baseUrl: API_URL });
