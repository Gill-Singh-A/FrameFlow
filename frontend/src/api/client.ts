const BASE = "/api/v1";
export const PAIRING_REQUIRED = "frameflow:pairing-required";

export class ApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

const OFFLINE_MESSAGE = "FrameFlow's server cannot be reached. Check that it is running.";

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  const headers = new Headers(init?.headers);
  if (typeof init?.body === "string") headers.set("Content-Type", "application/json");
  try {
    response = await fetch(`${BASE}${path}`, { ...init, headers });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("network_error", OFFLINE_MESSAGE, 0);
  }

  if (response.status === 204) return undefined as T;

  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const failure = (body as { error?: { code?: string; message?: string } } | null)?.error;
    if (response.status === 401 && failure?.code === "pairing_required") {
      // This device was never paired, or was unpaired: the app shows the pairing screen.
      window.dispatchEvent(new Event(PAIRING_REQUIRED));
    }
    throw new ApiError(
      failure?.code ?? "unknown_error",
      failure?.message ?? (response.status >= 500 ? OFFLINE_MESSAGE : "The request failed."),
      response.status,
    );
  }
  return body as T;
}

export function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}
