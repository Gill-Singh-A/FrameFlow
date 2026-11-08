import { useMutation, useQuery } from "@tanstack/react-query";
import { Download } from "lucide-react";
import type { ReactNode } from "react";
import { api } from "../../api/client";
import { useReadiness } from "../../api/hooks";
import type { Diagnostics, NetworkResult, Ready } from "../../api/types";
import { Button } from "../../components/Button";
import { ErrorState } from "../../components/States";
import { bytes } from "../sources/SourceCard";

const statusColor: Record<Ready["status"], string> = {
  ok: "bg-ok",
  degraded: "bg-glow",
  failed: "bg-danger",
};

const checkNames: Record<string, string> = {
  database: "Database",
  data_directory: "Data directory",
  ffmpeg: "FFmpeg",
  ffprobe: "FFprobe",
  torrent_engine: "Torrent engine",
};

export function verdictText(result: NetworkResult, dns: Diagnostics["metadata_network"]["dns"]) {
  switch (result.verdict) {
    case "reachable":
      return `Reachable (${result.milliseconds} ms)`;
    case "dns_blocked_bypassed":
      return `Your network's DNS blocks it; FrameFlow gets through with DNS over HTTPS (${result.milliseconds} ms).`;
    case "dns_blocked":
      return "Your network's DNS blocks it, and FrameFlow couldn't get through. Try METADATA_PROXY_URL.";
    default:
      return dns === "system" && result.system_dns_works === false
        ? "Unreachable. Your network's DNS may block it: set METADATA_DNS=auto."
        : `Unreachable (${result.detail}).`;
  }
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  );
}

function duration(seconds: number): string {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return hours ? `${hours} h ${minutes} min` : `${minutes} min`;
}

export function DiagnosticsSection() {
  const ready = useReadiness();
  const report = useQuery({
    queryKey: ["diagnostics"],
    queryFn: ({ signal }) => api<Diagnostics>("/diagnostics", { signal }),
  });
  const network = useMutation({
    mutationFn: () => api<NetworkResult[]>("/diagnostics/network", { method: "POST" }),
  });
  const data = report.data;

  return (
    <section
      className="rounded-xl bg-surface p-5 ring-1 ring-line"
      aria-labelledby="diagnostics-title"
    >
      <h2 id="diagnostics-title" className="mb-3 text-lg font-semibold">
        Diagnostics
      </h2>
      {ready.isPending && <div className="skeleton h-32 rounded-lg" aria-label="Loading" />}
      {ready.isError && <ErrorState error={ready.error} onRetry={() => void ready.refetch()} />}
      {ready.data && (
        <ul className="divide-y divide-line text-sm">
          {ready.data.checks.map((check) => (
            <li key={check.name} className="flex items-center gap-3 py-2">
              <span aria-hidden className={`size-2 rounded-full ${statusColor[check.status]}`} />
              <span>{checkNames[check.name] ?? check.name}</span>
              <span className="ml-auto text-right text-faint">{check.detail ?? check.status}</span>
            </li>
          ))}
        </ul>
      )}

      {data && (
        <dl className="mt-4 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
          <Row label="Version">
            FrameFlow {data.app.version} ({data.app.commit})
          </Row>
          <Row label="Schema">
            {data.database.schema ?? "?"}
            {data.database.ok ? "" : ` (expected ${data.database.latest ?? "?"})`}
          </Row>
          <Row label="Peer port">
            {data.torrent_engine.running
              ? data.torrent_engine.listening
                ? `Listening on ${data.torrent_engine.listen_port}`
                : "Not listening"
              : "Closed until something plays"}
          </Row>
          <Row label="Metadata lookups">
            {data.metadata_network.proxy
              ? "Through the configured proxy"
              : data.metadata_network.dns === "system"
                ? "System DNS"
                : `DNS over HTTPS${data.metadata_network.dns === "auto" ? ", system DNS as fallback" : ""}`}
            {data.metadata_network.doh_error && (
              <span className="block text-xs text-danger">{data.metadata_network.doh_error}</span>
            )}
          </Row>
          <Row label="Providers">
            {data.providers
              .map(
                (p) =>
                  `${p.name}: ${p.configured ? (p.paused_after_failures ? "paused after failures" : "ready") : "not set up"}${p.api_host ? ` via ${p.api_host}` : ""}`,
              )
              .join(" · ")}
          </Row>
          <Row label="Cache">
            {bytes(data.cache.media_bytes)} of {bytes(data.cache.limit_bytes)} in{" "}
            {data.cache.cached_sources} source{data.cache.cached_sources === 1 ? "" : "s"}
          </Row>
          <Row label="Playing">
            {data.sessions.length === 0
              ? "Nothing"
              : data.sessions
                  .map(
                    (s) =>
                      `${s.status}, ${s.delivery === "hls" ? `converting ${s.profile ?? ""} (${s.converting ?? "idle"})` : "direct"}, ${s.peers} peers`,
                  )
                  .join("; ")}
          </Row>
          <Row label="Server">
            Up {duration(data.process.uptime_seconds)}, {bytes(data.process.memory_bytes)} memory,{" "}
            {data.process.cpu_seconds} s CPU (+{data.process.child_cpu_seconds} s FFmpeg)
            {data.process.open_files !== null ? `, ${data.process.open_files} open files` : ""}
          </Row>
        </dl>
      )}

      {data && data.recent_problems.length > 0 && (
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer text-muted">
            Recent problems ({data.recent_problems.length})
          </summary>
          <ul className="mt-2 space-y-1 font-mono text-xs">
            {data.recent_problems.map((problem, index) => (
              <li key={index} className="break-words">
                <span className={problem.level === "warning" ? "text-glow" : "text-danger"}>
                  {problem.level}
                </span>{" "}
                {problem.event}
                {typeof problem.kind === "string" ? ` (${problem.kind})` : ""}
                {typeof problem.error === "string" ? `: ${problem.error}` : ""}
                <span className="text-faint">
                  {" "}
                  {problem.time ? new Date(problem.time).toLocaleString() : ""}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}

      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button onClick={() => network.mutate()} disabled={network.isPending}>
          {network.isPending ? "Checking…" : "Check connections"}
        </Button>
        <a
          href="/api/v1/diagnostics/export"
          download
          className="inline-flex items-center gap-2 text-sm text-muted underline-offset-4 hover:underline"
        >
          <Download aria-hidden className="size-4" /> Download diagnostics
        </a>
      </div>
      {network.data && data && (
        <ul aria-label="Connection check" className="mt-3 space-y-2 text-sm">
          {network.data.map((result) => (
            <li key={result.name} className="flex gap-3">
              <span
                aria-hidden
                className={`mt-1.5 size-2 shrink-0 rounded-full ${result.reached ? "bg-ok" : "bg-danger"}`}
              />
              <span>
                <span className="font-medium">{result.name}</span>{" "}
                <span className="text-faint">{result.host}</span>
                <span className="block text-muted">
                  {verdictText(result, data.metadata_network.dns)}
                </span>
              </span>
            </li>
          ))}
        </ul>
      )}
      {data && (
        <p className="mt-3 text-xs text-faint">The export holds no keys, file paths, or titles.</p>
      )}
    </section>
  );
}
