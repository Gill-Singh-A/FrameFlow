import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Smartphone } from "lucide-react";
import { useState } from "react";
import { ApiError, api } from "../../api/client";
import type { Device } from "../../api/types";
import { Button } from "../../components/Button";
import { Modal } from "../../components/Modal";
import { useAuthStatus } from "../auth/AuthGate";

function when(value: string | null): string {
  return value ? new Date(value).toLocaleString() : "never";
}

/** Shown only when LAN access is on. */
export function DevicesSection() {
  const status = useAuthStatus().data;
  const client = useQueryClient();
  const devices = useQuery({
    queryKey: ["devices"],
    enabled: Boolean(status?.lan_enabled),
    queryFn: ({ signal }) => api<Device[]>("/auth/devices", { signal }),
  });
  const pairing = useMutation({
    mutationFn: () =>
      api<{ code: string; expires_at: string }>("/auth/pairing-codes", { method: "POST" }),
  });
  const [removing, setRemoving] = useState<Device | null>(null);
  const revoke = useMutation({
    mutationFn: (id: string) => api<undefined>(`/auth/devices/${id}`, { method: "DELETE" }),
    onSuccess: async () => {
      setRemoving(null);
      await client.invalidateQueries({ queryKey: ["devices"] });
      await client.invalidateQueries({ queryKey: ["auth"] });
    },
  });

  if (!status?.lan_enabled) return null;
  return (
    <section className="rounded-xl bg-surface p-5 ring-1 ring-line" aria-labelledby="devices-title">
      <h2 id="devices-title" className="mb-1 text-lg font-semibold">
        Devices
      </h2>
      <p className="mb-4 text-sm text-muted">
        LAN access is on. Other devices on your network need to be paired before they can browse or
        play. {status.local ? "This is the server itself, which is always trusted." : ""}
      </p>
      <Button onClick={() => pairing.mutate()} disabled={pairing.isPending}>
        Pair a device
      </Button>
      {pairing.data && (
        <div role="status" className="mt-3 rounded-lg bg-raised p-4">
          <p className="text-sm text-muted">Enter this code on the other device:</p>
          <p className="my-1 font-mono text-3xl tracking-widest">{pairing.data.code}</p>
          <p className="text-xs text-faint">
            Works once, until {new Date(pairing.data.expires_at).toLocaleTimeString()}.
          </p>
        </div>
      )}
      {pairing.isError && (
        <p role="alert" className="mt-2 text-sm text-danger">
          {pairing.error instanceof ApiError ? pairing.error.message : "No code was created."}
        </p>
      )}
      <ul className="mt-4 divide-y divide-line text-sm">
        {devices.data?.length === 0 && <li className="py-2 text-muted">No paired devices yet.</li>}
        {devices.data?.map((device) => (
          <li key={device.id} className="flex items-center gap-3 py-2">
            <Smartphone aria-hidden className="size-4 text-faint" />
            <span className="min-w-0 flex-1">
              <span className="block truncate">
                {device.name}
                {device.current && <span className="text-glow"> · this device</span>}
              </span>
              <span className="block text-xs text-faint">
                Last seen {when(device.last_seen_at)}
                {device.last_address ? ` from ${device.last_address}` : ""}
              </span>
            </span>
            <Button variant="ghost" onClick={() => setRemoving(device)}>
              Unpair
            </Button>
          </li>
        ))}
      </ul>
      <Modal
        open={removing !== null}
        onOpenChange={(open) => !open && setRemoving(null)}
        title={`Unpair ${removing?.name ?? "device"}?`}
        description={
          removing?.current
            ? "This device will need a new pairing code to use FrameFlow again."
            : "That device will need a new pairing code to use FrameFlow again."
        }
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setRemoving(null)}>
            Keep
          </Button>
          <Button variant="danger" onClick={() => removing && revoke.mutate(removing.id)}>
            Unpair
          </Button>
        </div>
      </Modal>
    </section>
  );
}
