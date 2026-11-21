import type { ReactNode } from "react";
import { useSettings, useUpdateSettings } from "../../api/hooks";
import { LinkButton } from "../../components/Button";
import { ErrorState } from "../../components/States";
import { BackupsSection } from "./BackupsSection";
import { DevicesSection } from "./DevicesSection";
import { DiagnosticsSection } from "./DiagnosticsSection";
import { StorageSection } from "./StorageSection";

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-xl bg-surface p-5 ring-1 ring-line">
      <h2 className="mb-3 text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

export function SettingsPage() {
  const { data, error, isPending, refetch } = useSettings();
  const update = useUpdateSettings();

  return (
    <div className="mx-auto max-w-3xl space-y-4 px-4 pt-24 pb-12 md:px-10">
      <h1 className="mb-6 text-3xl font-bold tracking-tight">Settings</h1>
      {isPending && <div className="skeleton h-40 rounded-xl" aria-label="Loading" />}
      {error && <ErrorState error={error} onRetry={() => void refetch()} />}
      {data && (
        <>
          <Section title="Home">
            <label className="flex items-center justify-between gap-4 text-sm">
              <span>
                <span className="block font-medium">Featured title</span>
                <span className="text-muted">Show a banner chosen from your library.</span>
              </span>
              <input
                type="checkbox"
                className="size-5 accent-glow"
                checked={data.featured_enabled}
                disabled={update.isPending}
                onChange={(event) => update.mutate({ featured_enabled: event.target.checked })}
              />
            </label>
            {update.isError && (
              <p role="alert" className="mt-2 text-sm text-danger">
                {update.error.message}
              </p>
            )}
          </Section>

          <Section title="Playback">
            <label className="flex items-center justify-between gap-4 text-sm">
              <span>
                <span className="block font-medium">Next episode</span>
                <span className="text-muted">
                  How long to count down before the next episode starts. Off waits for you.
                </span>
              </span>
              <select
                aria-label="Next episode countdown"
                className="rounded bg-raised px-2 py-1"
                value={data.next_episode_countdown_seconds}
                disabled={update.isPending}
                onChange={(event) =>
                  update.mutate({ next_episode_countdown_seconds: Number(event.target.value) })
                }
              >
                {[0, 5, 10, 15, 30].map((seconds) => (
                  <option key={seconds} value={seconds}>
                    {seconds === 0 ? "Off" : `${seconds} seconds`}
                  </option>
                ))}
              </select>
            </label>
            <dl className="mt-4 grid grid-cols-2 gap-2 text-sm">
              <dt className="text-muted">Conversion</dt>
              <dd>
                {!data.conversion.enabled
                  ? "Turned off (TRANSCODE_ENABLED=false)"
                  : !data.conversion.ffmpeg_found
                    ? "Unavailable: FFmpeg was not found"
                    : `On, ${data.conversion.default_profile} by default${
                        data.conversion.max_profile === "1080p"
                          ? ""
                          : `, ${data.conversion.max_profile} at most`
                      }, ${data.conversion.max_sessions} at a time`}
              </dd>
            </dl>
            <p className="mt-2 text-xs text-faint">
              Files this browser can't play are converted on this server while you watch. Choosing
              another audio track or subtitles inside the file also uses conversion.
            </p>
          </Section>

          <Section title="Sources">
            {data.torrent_search.any_enabled && (
              <label className="mb-4 flex items-center justify-between gap-4 text-sm">
                <span>
                  <span className="block font-medium">Auto-source</span>
                  <span className="text-muted">
                    When you add a title, automatically find and inspect the best torrent so it's
                    ready to play.
                  </span>
                </span>
                <input
                  type="checkbox"
                  className="size-5 accent-glow"
                  checked={data.torrent_search.auto_source_enabled}
                  disabled={update.isPending}
                  onChange={(event) => update.mutate({ auto_source_enabled: event.target.checked })}
                />
              </label>
            )}
            <p className="mb-3 text-sm text-muted">
              Torrent files, magnet links, and open catalogs you have added.
            </p>
            <LinkButton to="/sources">Manage sources</LinkButton>
          </Section>

          <Section title="Torrent engine">
            <dl className="grid grid-cols-2 gap-2 text-sm">
              <dt className="text-muted">Status</dt>
              <dd>
                {data.torrent_engine.running
                  ? `Running, ${data.torrent_engine.active_torrents} of ${data.torrent_engine.max_active_sessions} sessions in use`
                  : "Idle. No peer connections are open."}
              </dd>
              <dt className="text-muted">Peer discovery</dt>
              <dd>
                DHT {data.torrent_engine.dht_enabled ? "on" : "off"}, peer exchange{" "}
                {data.torrent_engine.pex_enabled ? "on" : "off"}
              </dd>
            </dl>
          </Section>

          <Section title="Metadata providers">
            <ul className="space-y-3 text-sm">
              {data.metadata_providers.map((provider) => (
                <li key={provider.id}>
                  <div className="flex items-center justify-between gap-4">
                    <span className="font-medium">{provider.display_name}</span>
                    <span className={provider.configured ? "text-ok" : "text-faint"}>
                      {provider.configured ? "Active" : "Not set up"}
                    </span>
                  </div>
                  {!provider.configured && provider.id === "tmdb" && (
                    <p className="mt-1 text-muted">
                      Movies need TMDB. Set <code className="text-paper">TMDB_API_KEY</code> in the
                      server's <code className="text-paper">.env</code> file and restart.
                    </p>
                  )}
                  <p className="mt-1 text-xs text-faint">{provider.attribution}</p>
                </li>
              ))}
            </ul>
          </Section>
        </>
      )}

      <StorageSection />
      <DevicesSection />
      <BackupsSection />
      <DiagnosticsSection />

      <Section title="Not available yet">
        <p className="text-sm text-muted">
          Image-based subtitles (such as PGS and VobSub) can't be shown, and conversion uses the CPU
          only: hardware encoders aren't used. Intro and credit skipping isn't offered, because
          files and metadata don't mark them reliably.
        </p>
      </Section>
    </div>
  );
}
