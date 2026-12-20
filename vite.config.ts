import { readFileSync } from "node:fs";
import { defineConfig, type Plugin, type ProxyOptions } from "vite";
import react from "@vitejs/plugin-react";

// Base path: "/ssbmagazine/" for GitHub Pages (default). The Cloudflare
// Worker build serves the site from the domain root and sets VITE_BASE=/
// (worker/scripts/build-site.mjs).
function basePath(value: string | undefined) {
  const base = value?.trim();
  if (!base) return "/ssbmagazine/";
  return `/${base.replace(/^\/+|\/+$/g, "")}/`.replace(/^\/\/$/, "/");
}

// Dev server only: /api (search, suggestions) and /pdf go to a running Worker.
// SSBM_API_ORIGIN picks it: the deployed Worker by default, or a local one
// (`npm run dev` in worker/, http://127.0.0.1:8787). The Worker refuses API
// calls from other sites, so the proxy drops the localhost Origin and Referer.
const apiOrigin = process.env.SSBM_API_ORIGIN?.trim() || "https://ssbmagazine.ssbmagazine.workers.dev";
const toWorker: ProxyOptions = {
  target: apiOrigin,
  changeOrigin: true,
  configure: (proxy) => {
    proxy.on("proxyReq", (proxyReq) => {
      proxyReq.removeHeader("origin");
      proxyReq.removeHeader("referer");
    });
  },
};

// Dev server only, opt-in (SSBM_MOCK_ARTICLES=1 npm run dev): answers
// GET /api/article/:id (the contract in src/lib/api.ts, type Article) before
// the Worker has the route. "<edition>-aNN" takes the NN-th catalogued piece
// of that edition from public/data/catalogue.json for the title, series and
// page; the text is placeholder. Ids ending in -withheld, -lowq, -notext or
// -missing give those answers; "<edition>-a00" is a well-formed id that is not
// found.
function articleMock(): Plugin {
  return {
    name: "ssbm-article-mock",
    apply: "serve",
    configureServer(server) {
      if (!process.env.SSBM_MOCK_ARTICLES) return;
      server.middlewares.use("/api/article/", (req, res) => {
        const send = (status: number, body: unknown) => {
          res.statusCode = status;
          res.setHeader("Content-Type", "application/json; charset=utf-8");
          res.end(JSON.stringify(body));
        };
        const id = decodeURIComponent((req.url ?? "").replace(/^\//, "").split("?")[0]);
        const variant = /-(withheld|lowq|notext|missing)$/.exec(id)?.[1];
        const base = variant ? id.slice(0, -variant.length - 1) : id;
        const m = /^(.+)-a(\d+)$/.exec(base);
        if (!m || variant === "missing" || Number(m[2]) === 0) return send(404, { error: "not_found" });
        type Entry = { edition: string; page: number; title?: string; authors?: string[]; ref: string };
        type Group = { id: string; name: string; gloss?: string | null; entries: Entry[] };
        const cat = JSON.parse(readFileSync("public/data/catalogue.json", "utf8")) as {
          series: Group[];
          authors: Group[];
        };
        const pieces = cat.series
          .flatMap((s) => s.entries.filter((e) => e.edition === m[1]).map((e) => ({ e, s })))
          .sort((a, b) => a.e.page - b.e.page);
        if (pieces.length === 0) return send(404, { error: "not_found" });
        const { e, s } = pieces[(Number(m[2]) - 1) % pieces.length];
        const author = cat.authors.find((a) => e.authors?.includes(a.id))?.name ?? null;
        const readable = !variant;
        send(200, {
          id,
          edition: m[1],
          page: e.page,
          pageEnd: e.page + 1,
          title: variant === "withheld" ? null : (e.title ?? s.name),
          series: { id: s.id, name: s.name, gloss: s.gloss ?? null },
          author,
          readable,
          reason: variant === "withheld" ? "withheld" : variant === "lowq" ? "low_quality" : variant === "notext" ? "no_text" : null,
          paragraphs: readable
            ? [
                "[dev mock] ఇది నమూనా పాఠం. అసలు వ్యాసం పాఠం వర్కర్ నుంచి వస్తుంది.",
                "బాలవికాస్ పిల్లలు ప్రతి నెలా ఈ పత్రిక కోసం ఎదురుచూస్తారు. ఒక్కో సంచికలో కథలు, పద్యాలు, ఆటలు, స్వామి సందేశం ఉంటాయి. ఈ వాక్యాలు పేజీ ఎలా కనిపిస్తుందో చూడడానికి మాత్రమే.",
                "పొడవైన పేరా ఎలా చదవడానికి అనువుగా ఉంటుందో చూడడానికి ఈ వాక్యం కాస్త పొడవుగా రాశాం: సత్యం, ధర్మం, శాంతి, ప్రేమ, అహింస అనే ఐదు విలువలను పిల్లలు కథల ద్వారా, పాటల ద్వారా, ఆటల ద్వారా నేర్చుకుంటారు; గురువులు వాటిని తరగతుల్లో వివరిస్తారు.",
              ]
            : [],
        });
      });
    },
  };
}

export default defineConfig({
  base: basePath(process.env.VITE_BASE),
  plugins: [react(), articleMock()],
  server: {
    proxy: {
      "/api": toWorker,
      "/pdf": toWorker,
    },
  },
});
