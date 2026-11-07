import type { Tracks } from "../../api/types";

export interface HlsHandlers {
  onFatal: (message: string) => void;
  /** The playlist belongs to settings that changed; fetch the session again. */
  onStale: () => void;
}

const HLS_TYPE = "application/vnd.apple.mpegurl";

/**
 * Plays a converted session. hls.js is loaded only when needed, so direct play does
 * not pay for it. Segments can take a while when the swarm is slow, so the loader
 * waits much longer than its defaults before giving up.
 */
export async function attachHls(
  element: HTMLVideoElement,
  url: string,
  startAt: number,
  handlers: HlsHandlers,
): Promise<() => void> {
  const { default: Hls } = await import("hls.js/light");
  if (!Hls.isSupported()) {
    if (element.canPlayType(HLS_TYPE)) {
      element.src = url;
      element.currentTime = startAt;
      return () => element.removeAttribute("src");
    }
    handlers.onFatal("This browser can't play converted video.");
    return () => undefined;
  }
  const patient = {
    maxTimeToFirstByteMs: 120_000,
    maxLoadTimeMs: 240_000,
    timeoutRetry: { maxNumRetry: 2, retryDelayMs: 0, maxRetryDelayMs: 0 },
    errorRetry: { maxNumRetry: 8, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
  };
  const hls = new Hls({
    startPosition: startAt,
    maxBufferLength: 30,
    fragLoadPolicy: { default: patient },
  });
  let recoveries = 0;
  hls.on(Hls.Events.ERROR, (_event, data) => {
    const status = data.response?.code;
    if (status === 410) {
      handlers.onStale();
      return;
    }
    if (!data.fatal) return;
    if (data.type === Hls.ErrorTypes.MEDIA_ERROR && recoveries < 2) {
      recoveries += 1;
      hls.recoverMediaError();
    } else if (data.type === Hls.ErrorTypes.NETWORK_ERROR && recoveries < 3) {
      recoveries += 1;
      hls.startLoad();
    } else {
      handlers.onFatal(
        status === 422
          ? "Conversion failed for this file."
          : "The converted stream stopped. Going back and starting again may help.",
      );
    }
  });
  hls.loadSource(url);
  hls.attachMedia(element);
  return () => hls.destroy();
}

/**
 * Whether this browser can play the file itself, from what the server probed.
 * Null means the file was not probed, so the browser gets a chance to try.
 */
export function canPlayDirectly(
  tracks: Tracks | undefined,
  element: HTMLVideoElement,
): boolean | null {
  const direct = tracks?.direct_play;
  if (!direct) return null;
  if (direct.mime === null) return false;
  return element.canPlayType(direct.mime) !== "";
}
