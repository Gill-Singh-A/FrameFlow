import { useQuery, useQueryClient } from "@tanstack/react-query";
import { KeyRound, LoaderCircle } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { ApiError, PAIRING_REQUIRED, api } from "../../api/client";
import type { AuthStatus } from "../../api/types";
import { Button } from "../../components/Button";

export function useAuthStatus() {
  return useQuery({
    queryKey: ["auth"],
    queryFn: ({ signal }) => api<AuthStatus>("/auth/status", { signal }),
    staleTime: 60_000,
  });
}

function defaultName(): string {
  const agent = navigator.userAgent;
  const platform = /Android/.test(agent)
    ? "Android"
    : /iPhone|iPad/.test(agent)
      ? "iOS"
      : /Mac/.test(agent)
        ? "Mac"
        : /Windows/.test(agent)
          ? "Windows"
          : /Linux/.test(agent)
            ? "Linux"
            : "Device";
  const browser = /Firefox\//.test(agent)
    ? "Firefox"
    : /Edg\//.test(agent)
      ? "Edge"
      : /Chrome\//.test(agent)
        ? "Chrome"
        : /Safari\//.test(agent)
          ? "Safari"
          : "browser";
  return `${browser} on ${platform}`;
}

export function PairingPage({ onPaired }: { onPaired: () => void }) {
  const [code, setCode] = useState("");
  const [name, setName] = useState(defaultName);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setPending(true);
    setError(null);
    try {
      await api<AuthStatus>("/auth/pair", {
        method: "POST",
        body: JSON.stringify({ code, name }),
      });
      onPaired();
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : "Pairing failed.");
      setPending(false);
    }
  };

  return (
    <main className="grid min-h-dvh place-items-center bg-ink px-4 text-paper">
      <form
        onSubmit={(event) => void submit(event)}
        aria-labelledby="pair-title"
        className="w-full max-w-sm space-y-5 rounded-2xl bg-surface p-6 ring-1 ring-line"
      >
        <div className="space-y-2">
          <KeyRound aria-hidden className="size-8 text-glow" />
          <h1 id="pair-title" className="font-display text-2xl font-semibold">
            Pair this device
          </h1>
          <p className="text-sm text-muted">
            FrameFlow only plays for devices you have paired. On a device that already works, open
            Settings → Devices → Pair a device. On the server, run{" "}
            <code className="text-paper">frameflow pair</code>.
          </p>
        </div>
        <label className="block space-y-1 text-sm">
          <span>Pairing code</span>
          <input
            value={code}
            onChange={(event) => setCode(event.target.value.toUpperCase())}
            autoComplete="one-time-code"
            autoCapitalize="characters"
            spellCheck={false}
            placeholder="ABCD-EFGH"
            maxLength={16}
            required
            className="w-full rounded-lg bg-raised px-3 py-2 font-mono text-lg tracking-widest ring-1 ring-line"
          />
        </label>
        <label className="block space-y-1 text-sm">
          <span>Name for this device</span>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={80}
            required
            className="w-full rounded-lg bg-raised px-3 py-2 ring-1 ring-line"
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-danger">
            {error}
          </p>
        )}
        <Button variant="primary" type="submit" disabled={pending || code.length < 8}>
          {pending && <LoaderCircle aria-hidden className="size-4 animate-spin" />} Pair
        </Button>
      </form>
    </main>
  );
}

/** Shows the pairing screen on a LAN device that isn't paired, and the app otherwise. */
export function AuthGate({ children }: { children: ReactNode }) {
  const status = useAuthStatus();
  const client = useQueryClient();

  useEffect(() => {
    const onRequired = () => void client.invalidateQueries({ queryKey: ["auth"] });
    window.addEventListener(PAIRING_REQUIRED, onRequired);
    return () => window.removeEventListener(PAIRING_REQUIRED, onRequired);
  }, [client]);

  // If the status can't be read (server down), the app's own error states explain it.
  if (status.data && !status.data.trusted) {
    return (
      <PairingPage
        onPaired={() => {
          void client.invalidateQueries();
        }}
      />
    );
  }
  return children;
}
