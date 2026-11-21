export type MediaType = "movie" | "series" | "documentary" | "unknown";
export type TypeFilter = "movie" | "series" | "documentary";

export interface Progress {
  fraction: number;
  position_seconds: number;
  duration_seconds: number;
}

export interface Card {
  id: string;
  media_type: MediaType;
  is_documentary: boolean;
  title: string;
  year: number | null;
  overview: string | null;
  genres: string[];
  poster_url: string | null;
  backdrop_url: string | null;
  in_my_list: boolean;
  progress: Progress | null;
  // Continue Watching: the episode to resume, or the next one when is_up_next.
  episode_id?: string | null;
  episode_label?: string | null;
  episode_title?: string | null;
  is_up_next?: boolean;
}

export interface MediaRail {
  kind: "media";
  id: string;
  title: string;
  items: Card[];
}

export interface GenreRail {
  kind: "genres";
  id: string;
  title: string;
  genres: { name: string; count: number }[];
}

export type Rail = MediaRail | GenreRail;

export interface Home {
  featured: Card | null;
  rails: Rail[];
  library_size: number;
}

export interface Credit {
  name: string;
  role: "cast" | "crew";
  job: string | null;
  character: string | null;
}

export interface Episode {
  id: string;
  episode_number: number;
  title: string | null;
  overview: string | null;
  air_date: string | null;
  runtime_seconds: number | null;
  still_url: string | null;
  progress: Progress | null;
  is_watched: boolean;
}

export interface Season {
  id: string;
  season_number: number;
  title: string | null;
  overview: string | null;
  air_date: string | null;
  poster_url: string | null;
  episodes: Episode[];
}

export interface MediaDetail extends Card {
  original_title: string | null;
  release_date: string | null;
  runtime_seconds: number | null;
  languages: string[];
  credits: Credit[];
  age_rating: string | null;
  rating: { value: number; scale: number; source: string; retrieved_at: string | null } | null;
  seasons: Season[];
  up_next: UpNext | null;
  metadata: {
    provider: string | null;
    external_id: string | null;
    confidence: number | null;
    attribution: string | null;
  };
}

export interface UpNext {
  episode_id: string;
  season_number: number;
  episode_number: number;
  label: string;
  title: string | null;
  resume: boolean;
  position_seconds: number;
}

export interface SearchResult {
  provider: string;
  provider_name: string;
  external_id: string;
  media_type: MediaType;
  is_documentary: boolean;
  title: string;
  year: number | null;
  overview: string | null;
  language: string | null;
  genres: string[];
  poster_url: string | null;
  media_id: string | null;
}

export interface MatchCandidate extends SearchResult {
  confidence: number;
}

export interface ProviderStatus {
  provider: string;
  display_name: string;
  status: "ok" | "cached" | "unavailable" | "not_configured";
  message: string | null;
}

export interface SearchResponse {
  query: string;
  library: Card[];
  discovered: SearchResult[];
  providers: ProviderStatus[];
}

export interface CandidatesResponse {
  candidates: MatchCandidate[];
  providers: ProviderStatus[];
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface ProviderInfo {
  id: string;
  display_name: string;
  configured: boolean;
  attribution: string;
  media_types: string[];
}

export interface AppSettings {
  featured_enabled: boolean;
  next_episode_countdown_seconds: number;
  metadata_providers: ProviderInfo[];
  torrent_engine: TorrentEngineInfo;
  conversion: {
    enabled: boolean;
    ffmpeg_found: boolean;
    default_profile: string;
    max_profile: string;
    max_sessions: number;
  };
  torrent_search: {
    any_enabled: boolean;
    auto_source_enabled: boolean;
  };
}

export interface Ready {
  status: "ok" | "degraded" | "failed";
  version: string;
  checks: { name: string; status: "ok" | "degraded" | "failed"; detail: string | null }[];
}

export type AuthorizationState = "authorized_catalog" | "user_supplied" | "unverified" | "disabled";

export type Availability =
  "pending_metadata" | "inspecting" | "ready" | "metadata_timeout" | "rejected" | "failed";

export interface SourceFile {
  index: number;
  path: string;
  size_bytes: number;
  media_kind: "video" | "subtitle";
  season: number | null;
  episode: number | null;
  episode_id: string | null;
  is_selected: boolean;
  content_type: string;
  playability: Playability;
}

export interface Source {
  id: string;
  media_id: string | null;
  media_title: string | null;
  provider_id: string;
  provider_name: string;
  kind: "torrent_file" | "magnet" | "catalog_torrent";
  display_name: string;
  info_hash: string;
  authorization_state: AuthorizationState;
  rights_confirmation_at: string | null;
  rights_statement: string | null;
  rights_url: string | null;
  availability_status: Availability;
  status_message: string | null;
  total_size_bytes: number | null;
  file_count: number | null;
  hidden_file_count: number;
  metadata_match_confidence: number | null;
  health: SourceHealth;
  files: SourceFile[];
  created_at: string;
}

export interface CatalogProvider {
  id: string;
  display_name: string;
  enabled: boolean;
  source_policy: string | null;
}

export interface CatalogResult {
  provider_id: string;
  provider_name: string;
  source_id: string;
  title: string;
  year: number | null;
  description: string | null;
  rights_statement: string;
  rights_url: string | null;
}

export interface CatalogSearch {
  results: CatalogResult[];
  unavailable: string[];
}

export interface TorrentEngineInfo {
  version: string;
  running: boolean;
  listening: boolean;
  listen_port: number | null;
  active_torrents: number;
  max_active_sessions: number;
  dht_enabled: boolean;
  pex_enabled: boolean;
}

export type Playability = "direct" | "browser_dependent" | "needs_transcode";

export type SessionStatus =
  | "starting"
  | "buffering"
  | "ready"
  | "rebuffering"
  | "unavailable"
  | "error"
  | "closed"
  | "interrupted";

export interface PlaybackSession {
  id: string;
  token: string;
  stream_url: string;
  media_id: string;
  episode_id: string | null;
  source_id: string;
  source_name: string;
  file_name: string;
  media_title: string;
  content_type: string;
  playability: Playability;
  status: SessionStatus;
  message: string | null;
  size_bytes: number;
  duration_seconds: number | null;
  resume_position_seconds: number | null;
  buffer: {
    buffered_bytes: number;
    buffered_seconds: number;
    startup_bytes: number;
    startup_progress: number;
    /** Parts of the file on disk, as [start, end] fractions of it. */
    downloaded_spans: [number, number][];
  };
  network: {
    peers: number;
    seeds: number;
    download_rate: number;
    upload_rate: number;
    downloaded_bytes: number;
  };
  delivery: Delivery;
  started_at: string;
}

export type ProfileId = "1080p" | "720p" | "480p";

export interface Delivery {
  mode: "direct" | "hls";
  state: "direct" | "preparing" | "ready" | "failed";
  message: string | null;
  profile: ProfileId | null;
  audio_stream: number | null;
  generation: number;
  playlist_url: string | null;
  converting: "idle" | "running" | "paused" | "finished" | "failed" | null;
  converted_until_seconds: number | null;
}

export interface NextEpisode {
  episode_id: string;
  label: string;
  title: string | null;
  still_url: string | null;
  available: boolean;
  source_id: string | null;
  source_name: string | null;
  file_index: number | null;
}

export interface SourceHealth {
  active: boolean;
  downloading: boolean;
  download_progress: number | null;
  last_status: string | null;
  last_played_at: string | null;
  download_rate: number | null;
  peers: number | null;
  message: string | null;
}

export interface SubtitleTrack {
  id: string;
  kind: "external" | "embedded";
  language: string | null;
  label: string;
  available: boolean;
  requires_conversion: boolean;
  url: string | null;
  reason: string | null;
}

export interface Tracks {
  probe: "pending" | "running" | "ready" | "failed";
  duration_seconds: number | null;
  container: string | null;
  video: {
    codec: string;
    width: number | null;
    height: number | null;
    frame_rate: number | null;
  } | null;
  audio: {
    index: number;
    codec: string;
    language: string | null;
    title: string | null;
    channels: number | null;
    default: boolean;
  }[];
  audio_switching: "single" | "conversion" | "unavailable";
  subtitles: SubtitleTrack[];
  direct_play: { mime: string | null; reason: string | null } | null;
  conversion_available: boolean;
  qualities: { id: ProfileId; label: string; height: number }[];
}

export interface Device {
  id: string;
  name: string;
  created_at: string;
  last_seen_at: string | null;
  last_address: string | null;
  current: boolean;
}

export interface AuthStatus {
  lan_enabled: boolean;
  trusted: boolean;
  local: boolean;
  device: Device | null;
}

export interface CacheUsage {
  media_bytes: number;
  conversion_bytes: number;
  artwork_bytes: number;
  backup_bytes: number;
  limit_bytes: number;
  default_limit_bytes: number;
  limit_is_default: boolean;
  sources: {
    source_id: string;
    name: string | null;
    title: string | null;
    bytes: number;
    active: boolean;
    last_used: string;
  }[];
}

export interface Backup {
  name: string;
  size_bytes: number;
  created_at: string;
  app_version: string | null;
  schema_revision: string | null;
  includes: string[];
}

export interface Diagnostics {
  app: { version: string; commit: string; environment: string; lan_access: boolean };
  database: { ok: boolean; schema: string | null; latest: string | null };
  tools: { ffmpeg: string | null; ffprobe: string | null };
  torrent_engine: {
    version: string;
    running: boolean;
    listening: boolean;
    listen_port: number | null;
    active_torrents: number;
    max_sessions: number;
  };
  metadata_network: { dns: "auto" | "doh" | "system"; proxy: boolean; doh_error: string | null };
  providers: {
    id: string;
    name: string;
    configured: boolean;
    paused_after_failures: boolean;
    api_host: string | null;
  }[];
  cache: {
    media_bytes: number;
    limit_bytes: number;
    conversion_bytes: number;
    artwork_bytes: number;
    backup_bytes: number;
    cached_sources: number;
    evicted_bytes_since_start: number;
  };
  sessions: {
    id: string;
    status: string;
    delivery: string;
    profile: string | null;
    converting: string | null;
    buffered_seconds: number;
    download_rate: number;
    peers: number;
  }[];
  conversion: { enabled: boolean; max_sessions: number; running: number };
  process: {
    uptime_seconds: number;
    memory_bytes: number;
    cpu_seconds: number;
    child_cpu_seconds: number;
    open_files: number | null;
    threads: number | null;
  };
  recent_problems: { time: string | null; level: string; event: string; [key: string]: unknown }[];
}

export interface TorrentSearchResult {
  provider_id: string;
  provider_name: string;
  name: string;
  info_hash: string;
  magnet_uri: string;
  size_bytes: number;
  seeders: number;
  leechers: number;
  category: string | null;
}

export interface TorrentSearchResponse {
  results: TorrentSearchResult[];
  unavailable: string[];
}

export interface NetworkResult {
  name: string;
  host: string;
  reached: boolean;
  detail: string;
  milliseconds: number;
  verdict: "reachable" | "unreachable" | "dns_blocked" | "dns_blocked_bypassed";
  system_dns_works: boolean | null;
  doh_works: boolean | null;
}
