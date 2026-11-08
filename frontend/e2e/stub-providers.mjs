// Local stand-in for the TMDB and TVmaze HTTP APIs, used only by Playwright.
// Titles are invented, and artwork is a generated gradient.
import { createServer } from "node:http";
import { deflateSync } from "node:zlib";

const PORT = Number(process.env.STUB_PORT ?? 9911);
let online = true;

function crc32(buffer) {
  let crc = ~0;
  for (const byte of buffer) {
    crc ^= byte;
    for (let bit = 0; bit < 8; bit += 1) crc = (crc >>> 1) ^ (0xedb88320 & -(crc & 1));
  }
  return ~crc >>> 0;
}

function chunk(type, data) {
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length);
  const body = Buffer.concat([Buffer.from(type), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([length, body, crc]);
}

function gradientPng(seed, width, height) {
  const rows = [];
  for (let y = 0; y < height; y += 1) {
    const row = [0];
    for (let x = 0; x < width; x += 1) {
      const t = (x / width + y / height) / 2;
      row.push(
        40 + (seed % 120) * t,
        30 + ((seed * 7) % 90) * (1 - t),
        50 + ((seed * 3) % 110) * t,
      );
    }
    rows.push(Buffer.from(row));
  }
  const header = Buffer.alloc(13);
  header.writeUInt32BE(width, 0);
  header.writeUInt32BE(height, 4);
  header.set([8, 2, 0, 0, 0], 8);
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", header),
    chunk("IDAT", deflateSync(Buffer.concat(rows))),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

const row = (id, title, kind, year, genre) => ({
  id,
  media_type: kind,
  [kind === "movie" ? "title" : "name"]: title,
  [kind === "movie" ? "release_date" : "first_air_date"]: `${year}-05-01`,
  overview: `${title} is a synthetic fixture for automated tests.`,
  poster_path: `/poster${id}.png`,
  backdrop_path: `/backdrop${id}.png`,
  genre_ids: [genre],
  original_language: "en",
});

const CATALOG = [
  row(1, "The Clockwork Orchard", "movie", 1998, 18),
  row(2, "Emberfall", "tv", 2015, 18),
  row(3, "Deep Currents", "movie", 2019, 99),
  row(4, "FrameFlow Test Reel", "movie", 2021, 18),
];

function movie(entry) {
  const documentary = entry.genre_ids[0] === 99;
  return {
    ...entry,
    original_title: entry.title,
    runtime: entry.id === 4 ? 2 : 104,
    genres: [{ id: entry.genre_ids[0], name: documentary ? "Documentary" : "Drama" }],
    spoken_languages: [{ iso_639_1: "en" }],
    vote_average: 7.6,
    credits: {
      cast: [{ name: "Mara Lindqvist", character: "The Keeper" }],
      crew: [{ name: "Ivo Tanaka", job: "Director" }],
    },
  };
}

function series(entry) {
  return {
    ...entry,
    original_name: entry.name,
    episode_run_time: [48],
    genres: [{ id: 18, name: "Drama" }],
    seasons: [{ season_number: 1 }, { season_number: 2 }],
    vote_average: 8.1,
    credits: { cast: [{ name: "Noor Haddad", character: "Captain" }], crew: [] },
  };
}

function season(number) {
  return {
    id: 1000 + number,
    name: `Season ${number}`,
    episodes: [1, 2, 3].map((episode) => ({
      id: number * 100 + episode,
      episode_number: episode,
      name: `S${number} Chapter ${episode}`,
      overview: "A synthetic episode.",
      runtime: 48,
      still_path: `/still${number}${episode}.png`,
    })),
  };
}

function route(path, url) {
  if (path === "/3/search/multi") {
    const q = (url.searchParams.get("query") ?? "").toLowerCase();
    const results = CATALOG.filter((e) => (e.title ?? e.name).toLowerCase().includes(q));
    return { results };
  }
  if (path.startsWith("/3/genre/")) {
    return {
      genres: [
        { id: 18, name: "Drama" },
        { id: 99, name: "Documentary" },
      ],
    };
  }
  const movieMatch = path.match(/^\/3\/movie\/(\d+)$/);
  if (movieMatch) {
    const entry = CATALOG.find((e) => e.id === Number(movieMatch[1]) && e.media_type === "movie");
    return entry ? movie(entry) : null;
  }
  if (path === "/3/tv/2") return series(CATALOG[1]);
  const seasonMatch = path.match(/^\/3\/tv\/2\/season\/(\d+)$/);
  if (seasonMatch) return season(Number(seasonMatch[1]));
  if (path === "/search/shows") return [];
  return null;
}

createServer((request, response) => {
  const url = new URL(request.url, "http://stub");
  if (url.pathname === "/__control/online" || url.pathname === "/__control/offline") {
    online = url.pathname.endsWith("online");
    response.setHeader("Access-Control-Allow-Origin", "*");
    response.end("ok");
    return;
  }
  if (!online) {
    response.writeHead(503).end();
    return;
  }
  const image = url.pathname.match(/\/(?:w\d+\/)?(\w+?)(\d+)\.png$/);
  if (image) {
    const wide = image[1] !== "poster";
    const png = gradientPng(Number(image[2]) * 37, wide ? 320 : 200, wide ? 180 : 300);
    response.writeHead(200, { "Content-Type": "image/png" }).end(png);
    return;
  }
  const body = route(url.pathname, url);
  response.writeHead(body ? 200 : 404, { "Content-Type": "application/json" });
  response.end(JSON.stringify(body ?? {}));
}).listen(PORT, "127.0.0.1", () => console.log(`stub providers on ${PORT}`));
