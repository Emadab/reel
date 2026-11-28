// Shows, books and games: response shapes, client and TanStack Query hooks (backend: app/routers/media.py).
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { whenCalm } from "../lib/celebrate";
import { request } from "./client";
import type { MapData, MapDot } from "../components/TasteMapView";
import type { PosterArtColors, Recommendations } from "./types";

export type Kind = "show" | "book" | "game";
export type RunPrecision = "day" | "month" | "year" | "unknown";

export type ItemCard = {
  id: number;
  kind: Kind;
  title: string;
  year: number | null;
  subtitle: string | null;
  poster: string | null;
  poster_sm: string | null;
  backdrop: string | null;
  palette: string[];
  poster_art: PosterArtColors;
  genres: string[];
  item_status: "released" | "upcoming" | "returning" | "ended" | "canceled";
  endless: boolean;
  status: string | null;
  shelf: string | null;
  in_library: boolean;
  my_rating: number | null;
  progress: Progress;
  run_no: number;
  sticky: boolean;
  allowed: string[]; // next statuses the backend accepts
  added_at: string | null;
};

export type Progress = {
  watched?: number; aired?: number; total?: number; // shows
  unit?: "page" | "percent" | "minutes"; current?: number; // books (total shared)
  hours?: number; percent?: number; // games
};

export type Episode = {
  id: number; season: number; number: number; title: string | null; overview: string | null;
  airstamp: string | null; aired: boolean; runtime: number | null; still: string | null; special: boolean; watched: boolean;
  watched_on: string | null; watched_precision: RunPrecision | null;
};

export type RunOut = {
  id: number; run_no: number; status: string | null; status_source: "user" | "derived";
  started_on: string | null; finished_on: string | null; date_precision: RunPrecision;
  progress: Progress; goal: Goal | null; variant: Record<string, string>; rating: number | null; review: string | null;
  season_ratings: Record<string, number>;
  show_rating: number | null; // shows: the whole show scored over its seasons' average
};
export type Goal = "main" | "main_extras" | "completionist";

export type ItemDetail = ItemCard & {
  original_title: string | null;
  overview: string | null;
  tagline: string | null;
  tags: string[];
  release_date: string | null;
  details: Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
  people: { name: string; role: string; character: string | null; photo: string | null }[];
  owned: boolean;
  platforms: string[];
  runs: RunOut[];
  suggest: string | null;
  seasons?: { number: number; name: string | null; premiere: string | null; rating: number | null; episodes: Episode[] }[];
  next_episode?: Episode | null;
  upcoming_episode?: Episode | null;
  collection?: { name: string; items: ItemCard[] } | null;
  time_left?: number | null;
  follow?: FollowState;
  external_ids: Record<string, string>;
  neighbors: { item: ItemCard; score: number | null }[];
  neighbors_pending: boolean;
  collection_pending?: boolean; // games: box art for the rest of the series is being fetched
  scores_pending?: boolean; // shows: IMDb / RT / Metacritic are being fetched
};

export type MediaLibrary = { counts: Record<string, number>; items: ItemCard[]; genres: string[] };
export type Hit = {
  kind: Kind; source: string; ext_id: string; title: string; year: number | null; subtitle: string | null;
  cover_url: string | null; item_id: number | null;
};
export type MediaSearch = { local: ItemCard[]; results: Hit[]; offline?: string };
export type UpNext = { item: ItemCard; episode: Episode; progress: Progress; last: string };
export type Upcoming = { item: ItemCard; episode: Episode };

export type Note = { id: number; type: string; title: string; text: string; path: string | null; item_id: number | null; created_at: string; seen: boolean };
export type CalendarEntry = { at: string; day: string; item: ItemCard; label: string; title: string | null; aired: boolean };
export type FollowState = { notify: boolean; priority: boolean };
export type FollowRow = { id: number; target_kind: "author" | "series"; target_id: string; name: string };

export type RunRef = { id: number; status: string; finished_on: string; precision: RunPrecision; rating: number | null; run_no: number };
export type TimelineEntry = ItemCard & { run: RunRef };
export type MediaTimeline = {
  year: number;
  totals: { finished: number; approx: number; hours?: number; episodes?: number; pages?: number };
  months: { month: number; items: TimelineEntry[]; approx: TimelineEntry[]; activity: number }[];
  year_only: TimelineEntry[];
};
export type MediaStats = {
  kpis: { items: number; finished: number; dropped: number; drop_rate: number | null; in_progress: number; active_days: number;
    avg_rating: number | null; hours?: number; episodes?: number; pages?: number };
  genres: { name: string; value: number; count?: number }[];
  people: { title: string; rows: { name: string; count: number }[] }[];
  ratings: { bin: number; count: number }[];
  mean: number | null;
  heatmap: { start: string; end: string; days: { date: string; count: number }[] };
};
export type AllStats = { rows: { kind: "movie" | Kind; label: string; finished: number; finished_label: string; hours: number | null; pages: number | null; drop_rate: number | null; drop_label: string | null }[]; hours: number };
export type MediaRec = ItemCard & { score: number; because: ItemCard[]; reasons: string[]; why: string | null; overview: string | null; wildcard: boolean; liked: boolean };
/** The same shape as the film page's recommendations (model line and health panel), minus onboarding. */
export type MediaRecs = { items: MediaRec[]; model: Recommendations["model"]; computing: boolean; health: Recommendations["health"] };
export type MediaMap = { count: number; points: (MapDot & { status?: string | null })[]; clusters: MapData["clusters"]; default_selected: number | null };
export type MediaExplain = { item: ItemCard & { score: number | null; wildcard: boolean }; nearest: { item: ItemCard; similarity: number }[]; note: string };
export type ImportRow = { raw: { title: string; author: string | null; status: string; rating: number | null; date: string | null; precision: string }; status: "pending" | "matched" | "ambiguous" | "unmatched"; ext_id?: string | null; include?: boolean; options?: { ext_id: string; title: string; year: number | string | null; subtitle?: string | null }[] };
export type MediaImportJob = { id: number; source: string; committed: boolean; state: string; progress: { done: number; total: number }; summary: { matched: number; ambiguous: number; unmatched: number; included: number }; rows: ImportRow[] };

export type MediaSort = "recent" | "watched" | "rating" | "year" | "title";

export const mediaApi = {
  library: (kind: Kind, p: { status?: string[]; genre?: string[]; sort?: MediaSort }) =>
    request<MediaLibrary>("GET", `/media/${kind}/library`, { params: p }),
  search: (kind: Kind, q: string) => request<MediaSearch>("GET", `/media/${kind}/search`, { params: { q } }),
  add: (kind: Kind, body: { ext_id: string; shelf?: string; status?: string }) => request<ItemCard>("POST", `/media/${kind}/items`, { body }),
  item: (id: number) => request<ItemDetail>("GET", `/media/items/${id}`),
  refresh: (id: number) => request<ItemDetail>("POST", `/media/items/${id}/refresh`),
  patch: (id: number, body: Partial<{ shelf: string; owned: boolean; platforms: string[]; priority: number; endless: boolean }>) =>
    request<ItemDetail>("PATCH", `/media/items/${id}`, { body }),
  remove: (id: number) => request<void>("DELETE", `/media/items/${id}`),
  setStatus: (id: number, status: string) => request<ItemDetail>("POST", `/media/items/${id}/status`, { body: { status } }),
  startRun: (id: number, body: { status: string; goal?: Goal | null; started_on?: string | null; finished_on?: string | null; date_precision?: RunPrecision; rating?: number | null }) =>
    request<ItemDetail>("POST", `/media/items/${id}/runs`, { body }),
  patchRun: (runId: number, body: Partial<{ rating: number; clear_rating: boolean; review: string; goal: Goal; variant: Record<string, string>; started_on: string; finished_on: string; clear_started: boolean; clear_finished: boolean; date_precision: RunPrecision }>) =>
    request<ItemDetail>("PATCH", `/media/runs/${runId}`, { body }),
  deleteRun: (runId: number) => request<void>("DELETE", `/media/runs/${runId}`),
  progress: (runId: number, body: Partial<{ unit: string; current: number; total: number; hours: number; percent: number }>) =>
    request<ItemDetail>("POST", `/media/runs/${runId}/progress`, { body }),
  episodes: (id: number, body: { episode_ids?: number[]; season?: number; watched: boolean; watched_on?: string; date_precision?: RunPrecision; on_air_dates?: boolean }) =>
    request<ItemDetail>("POST", `/media/items/${id}/episodes`, { body }),
  rateSeason: (id: number, season: number, rating: number | null) =>
    request<ItemDetail>("PATCH", `/media/items/${id}/seasons/${season}`, { body: { rating } }),
  history: (id: number, body: { upto_season: number | null; started_on?: string; finished_on?: string; date_precision: RunPrecision; rating?: number | null; on_air_dates?: boolean; variant?: Record<string, string> }) =>
    request<ItemDetail>("POST", `/media/items/${id}/history`, { body }),
  upNext: () => request<UpNext[]>("GET", "/media/shows/up-next"),
  upcoming: () => request<Upcoming[]>("GET", "/media/shows/upcoming"),
  notifications: () => request<{ unseen: number; items: Note[] }>("GET", "/notifications"),
  seen: (ids?: number[]) => request<void>("POST", "/notifications/seen", { body: { ids: ids ?? null } }),
  calendar: (kind: Kind) => request<CalendarEntry[]>("GET", `/media/${kind}/calendar`),
  follow: (id: number, body: { notify?: boolean; priority?: boolean }) => request<FollowState>("POST", `/media/items/${id}/follow`, { body }),
  follows: () => request<FollowRow[]>("GET", "/follows"),
  addFollow: (body: { target_kind: "author" | "series"; target_id: string; name: string }) => request<FollowRow[]>("POST", "/follows", { body }),
  removeFollow: (id: number) => request<void>("DELETE", `/follows/${id}`),
  timeline: (kind: Kind, year: number) => request<MediaTimeline>("GET", `/media/${kind}/timeline`, { params: { year } }),
  years: (kind: Kind) => request<{ year: number; total: number; approx: number }[]>("GET", `/media/${kind}/timeline/years`),
  stats: (kind: Kind | "all", range: string) => request<MediaStats>("GET", `/media/${kind}/stats`, { params: { range } }),
  allStats: (range: string) => request<AllStats>("GET", "/media/all/stats", { params: { range } }),
  recs: (kind: Kind, wild = false) => request<MediaRecs>("GET", `/media/${kind}/recommendations${wild ? "?wild=true" : ""}`),
  feedback: (id: number, like: boolean) => request<{ liked: boolean }>("POST", `/media/items/${id}/feedback`, { body: { like } }),
  seenIt: (id: number, rating: number | null) => request<ItemDetail>("POST", `/media/items/${id}/seen`, { body: { rating } }),
  recompute: (kind: Kind) => request<void>("POST", `/media/${kind}/recommendations/recompute`),
  tastemap: (kind: Kind) => request<MediaMap>("GET", `/media/${kind}/tastemap`),
  explain: (kind: Kind, id: number) => request<MediaExplain>("GET", `/media/${kind}/tastemap/explain/${id}`),
  importUpload: (source: string, file: File) => {
    const fd = new FormData();
    fd.append("files", file);
    return request<{ job_id: number; rows: number }>("POST", `/media/import/${source}`, { body: fd });
  },
  importJob: (id: number) => request<MediaImportJob>("GET", `/media/import/${id}`),
  patchImportRow: (id: number, i: number, body: { ext_id?: string; include?: boolean }) => request<unknown>("PATCH", `/media/import/${id}/rows/${i}`, { body }),
  commitImport: (id: number) => request<{ created: number; skipped: number }>("POST", `/media/import/${id}/commit`),
  backlog: () => request<(ItemCard & { hours_left: number | null })[]>("GET", "/media/backlog"),
};

export const useMediaLibrary = (kind: Kind, p: { status?: string[]; genre?: string[]; sort?: MediaSort }) =>
  useQuery({ queryKey: ["media", kind, "library", p], queryFn: () => mediaApi.library(kind, p), placeholderData: keepPreviousData });
export const useMediaSearch = (kind: Kind, q: string) =>
  useQuery({ queryKey: ["media", kind, "search", q], queryFn: () => mediaApi.search(kind, q), enabled: q.trim().length >= 2, placeholderData: keepPreviousData, retry: false });
export const useItem = (id: number) =>
  useQuery({ queryKey: ["media", "item", id], queryFn: () => mediaApi.item(id), enabled: id > 0, refetchInterval: (q) => (q.state.data?.neighbors_pending || q.state.data?.scores_pending || q.state.data?.collection_pending ? 1500 : false) });
export const useNotifications = (enabled: boolean) =>
  useQuery({ queryKey: ["media", "notifications"], queryFn: mediaApi.notifications, enabled, refetchInterval: 60_000 });
export const useCalendar = (kind: Kind) => useQuery({ queryKey: ["media", kind, "calendar"], queryFn: () => mediaApi.calendar(kind) });
export const useFollows = (enabled: boolean) => useQuery({ queryKey: ["media", "follows"], queryFn: mediaApi.follows, enabled });
export const useMediaTimeline = (kind: Kind, year: number) =>
  useQuery({ queryKey: ["media", kind, "timeline", year], queryFn: () => mediaApi.timeline(kind, year), placeholderData: keepPreviousData });
export const useMediaYears = (kind: Kind) => useQuery({ queryKey: ["media", kind, "years"], queryFn: () => mediaApi.years(kind) });
export const useMediaStats = (kind: Kind, range: string) =>
  useQuery({ queryKey: ["media", kind, "stats", range], queryFn: () => mediaApi.stats(kind, range), placeholderData: keepPreviousData });
export const useAllStats = (range: string, enabled: boolean) =>
  useQuery({ queryKey: ["media", "all", "stats", range], queryFn: () => mediaApi.allStats(range), enabled });
export const useMediaRecs = (kind: Kind, wild = false) =>
  useQuery({ queryKey: ["media", kind, "recs", wild], queryFn: () => mediaApi.recs(kind, wild), refetchInterval: (q) => (q.state.data?.computing ? 4000 : false) });
export const useMediaMap = (kind: Kind) => useQuery({ queryKey: ["media", kind, "map"], queryFn: () => mediaApi.tastemap(kind) });
export const useMediaExplain = (kind: Kind, id: number | null) =>
  useQuery({ queryKey: ["media", kind, "explain", id], queryFn: () => mediaApi.explain(kind, id!), enabled: id != null, placeholderData: keepPreviousData });
export const useBacklog = () => useQuery({ queryKey: ["media", "backlog"], queryFn: mediaApi.backlog });
export const useUpNext = (enabled: boolean) => useQuery({ queryKey: ["media", "show", "up-next"], queryFn: mediaApi.upNext, enabled });
export const useUpcoming = () => useQuery({ queryKey: ["media", "show", "upcoming"], queryFn: mediaApi.upcoming });

/** Any media write can change every media view; movie queries are left alone. */
type EpisodesBody = Parameters<typeof mediaApi.episodes>[1];

/** The item with these episodes marked, and its next episode moved on: what the server will answer, shown now. */
export function withEpisodes(d: ItemDetail, ids: Set<number>, watched: boolean): ItemDetail {
  const seasons = d.seasons?.map((s) => ({ ...s, episodes: s.episodes.map((e) => (ids.has(e.id) ? { ...e, watched } : e)) }));
  const next = seasons?.flatMap((s) => (s.number > 0 ? s.episodes : [])).find((e) => e.aired && !e.watched) ?? null;
  return { ...d, seasons, next_episode: next };
}

/**
 * Ticking episodes, optimistically: the item's cache changes on the spot (callers celebrate first, then call this
 * after the burst's first frame), the save runs behind it, and the server's answer plus every refetch it causes
 * wait until the burst has played out, so nothing re-renders under it. A failed save rolls back.
 */
export function useEpisodeTick(itemId: number, onError?: (e: unknown) => void) {
  const qc = useQueryClient();
  const key = ["media", "item", itemId];
  return useMutation({
    mutationFn: (b: EpisodesBody) => mediaApi.episodes(itemId, b),
    onMutate: (b) => {
      const prev = qc.getQueryData<ItemDetail>(key);
      if (prev && b.episode_ids) qc.setQueryData(key, withEpisodes(prev, new Set(b.episode_ids), b.watched));
      return { prev };
    },
    onError: (e, _b, ctx) => {
      if (ctx?.prev) qc.setQueryData(key, ctx.prev);
      onError?.(e);
    },
    onSuccess: (d) =>
      whenCalm(() => {
        qc.setQueryData(key, d);
        void qc.invalidateQueries({ queryKey: ["media"], predicate: (q) => q.queryKey[2] !== itemId });
      }),
  });
}

export function useMediaMut<A, R>(fn: (a: A) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (data) => {
      if (data && typeof data === "object" && "runs" in (data as object)) qc.setQueryData(["media", "item", (data as unknown as ItemDetail).id], data);
      void qc.invalidateQueries({ queryKey: ["media"] });
    },
  });
}
