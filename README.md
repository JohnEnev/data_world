# DataWorld Hybrid

![DataWorld: an isometric city of GitHub repos that flips to a medieval kingdom](docs/demo.gif)

**Live demo:** _coming soon — add the deployment URL here after redeploying_


**Generative Isometric SimCity for Real-World Data — Powered by ClickHouse (11.2B rows), F13 Espresso Semantic SVGs, and Tavily Web Context.**

DataWorld Hybrid turns live open-source telemetry from ClickHouse's 11.2-billion-row `github.events` table into an interactive, living isometric city. Instead of asking an image model to hallucinate numbers onto a flat raster bitmap, DataWorld composes **data-exact proportions, animated contributor highways, time-travel physics, and outage blast-radius simulations** from single-object **F13 Espresso** semantic vector landmarks paired with pixel-aligned `photo: true` 3D renders.

---

## Key Capabilities

1. **Two Root Worlds + 3-Level Rabbit-Hole Exploration**
   - **AI Ecosystem (`ai-ecosystem`):** PyTorch, Hugging Face, vLLM, llama.cpp, TensorFlow, LangChain — drill down into **Hugging Face** (`transformers`, `diffusers`, `datasets`, `tokenizers`, `accelerate`, `peft`) or **Inference Stack** (`pytorch`, `vllm`, `llama.cpp`, `ollama`, `sglang`, `triton`).
   - **Database Kingdom (`database-ecosystem`):** ClickHouse, DuckDB, Supabase, PostgreSQL, Redis, Apache Kafka — switch worlds in one click from the top bar.
   - **Level-3 Espresso Deep-Dive:** Generate sanitized, data-grounded **Espresso Line Charts** and **Contributor Ecosystem Flowcharts** on demand from real ClickHouse metrics, with fullscreen inspection and SVG download.
   - **Live Custom Repo Injection:** Type any `owner/repo` into the top bar to query ClickHouse live, discover shared contributors against the active world, and drop a new tower onto the isometric grid.

2. **F13 Espresso Semantic SVG Compiler & 2D↔3D X-Ray (`photo: true`)**
   - Espresso generates single-object isometric landmarks (`1024×688` SVG + pixel-aligned transparent RGBA PNG) containing semantic XML comments (`<!--window-->`, `<!--light strip-->`, `<!--colorful panel-->`, `<!--glass facade-->`, `<!--rooftop-->`, `<!--base plinth-->`, `<!--castle wall-->`, `<!--torch-->`, `<!--flag-->`).
   - `svg_compiler.py` preserves those XML comments via `ET.TreeBuilder(insert_comments=True)`, strips unsafe XSS vectors (`<script>`, `on*`, `<foreignObject>`, external/JS URLs), namespaces IDs to prevent inline DOM collisions, and tags each component 1:1 with `data-semantic-part` and CSS role classes (`dw-glow`, `dw-accent`, `dw-roof`, `dw-facade`, `dw-base`).
   - **2D Vector ↔ 3D Photo X-Ray Slider:** Cross-fades every landmark simultaneously between live vector DOM and its pixel-aligned 3D render.
   - **Live Activity Pulse & Semantic Spotlight:** Pulses `dw-glow` windows/torches at a frequency proportional to ClickHouse activity, tints `dw-accent` panels/flags by growth in share of GitHub activity, and spotlights individual semantic parts in one click.

3. **Two Visual Metaphors (Preserving Full State)**
   - Flip instantly between **Modern Tech City** and **Medieval Kingdom** (12 distinct single-object Espresso landmarks, 6 per theme) while preserving selected repo, ClickHouse telemetry, contributor roads, time-travel position, and breadcrumbs.

4. **23-Month Time-Travel Scrub Bar (`Jun 2024 → Apr 2026`)**
   - Play/Pause or scrub across 23 months of ClickHouse `github.events` history at **0 ms client latency**. Every tower grows/shrinks with its **share of all GitHub activity** that month (toggle to raw event counts), updates its monthly badge and window pulse rate, and tracks the active month on the Inspector sparkline.

5. **⚡ Butterfly / Shock Mode ("Simulate Outage")**
   - Toggle any tower offline to black out its semantic `dw-glow` SVG windows live in the DOM, turn connected ClickHouse shared-contributor roads into crimson/amber alert corridors, highlight every impacted neighbor (`⚠ N devs`), and compute a live **Shock Blast Radius Card** (`% of scene activity offline` + `shared contributors disrupted`).

6. **ClickHouse Transparency & Web Context (Tavily)**
   - Collapsible bottom **ClickHouse SQL Console** showing exact SQL, server-side **ClickHouse Engine time** (`statistics.elapsed`), rows scanned (`statistics.rows_read`), and one-click SQL copy.
   - **Context from the Web (Tavily)** fetches clean, HTML-stripped, 2–3 bullet engineering milestone summaries anchored to the repository's ClickHouse peak and latest analysed month.

---

## System Architecture

```mermaid
flowchart LR
    CH["ClickHouse Playground\n(github.events · 11.2B rows)"] -->|"Primary-index SQL\n(event_type, repo_name, date)"| BE["Python 3.13 Server\n(server.py · stdlib only)"]
    ES["F13 Espresso API\n(12 photo:true landmarks +\nLevel-3 line charts & flowcharts)"] -->|"SVG + aligned RGBA PNG"| COMP["Semantic SVG Compiler\n(svg_compiler.py)"]
    COMP -->|"Sanitized 1:1 semantic DOM\n(dw-glow, dw-accent, dw-roof)"| BE
    TV["Tavily Search API\n(Web Context)"] -->|"HTML-cleaned milestone bullets"| BE
    BE <-->|"WAL cache + asset files"| DB["SQLite cache.db\n+ assets/*.svg, *.png"]
    BE -->|"JSON APIs + Static ES Modules"| UI["Isometric Web UI\n(index.html · styles.css · app.js)"]
```

### ClickHouse Query Optimization (`clickhouse_client.py`)
- `github.events` uses sorting key `(event_type, repo_name, toDate(created_at))`. Every query filters on `event_type IN ('WatchEvent', 'PullRequestEvent', 'PushEvent', 'IssuesEvent', 'ForkEvent', 'ReleaseEvent')` AND `repo_name IN (...)` so ClickHouse hits its primary index in **tens of milliseconds**.
- **Analysis window: `2024-06-01` through `2026-04-30`**, with 3-month momentum comparing `Feb–Apr 2026` vs `Nov 2025–Jan 2026`. A month counts as complete only if every day is present *and* platform-wide volume is at least 60% of the trailing six-month median (`assess_months()`); April 2026 is the last month that passes (May 2026 is at ~43% of trend; Jun–Aug 2026 are nearly empty).
- **Caveat: the playground copy of `github.events` shrinks over time** (e.g. platform-wide stars fall from 6.4M/month in Jun 2024 to 2.0M in Mar 2026), so raw counts decline for almost every repo. Headline growth is therefore **relative to the platform**: each event type (stars, PRs, issues, forks, releases) is measured against the same type platform-wide, and the five shares are combined with fixed reference weights, giving a repo's *share of GitHub activity* and its change. Raw counts and the raw change are still shown next to it. `PushEvent` cannot be baselined platform-wide (it exceeds the playground's 1B-row read cap, which truncates silently), so pushes are shown but excluded from the share metric.
- Custom repos resolve case-insensitively (`Anthropics/Claude-Code` → `anthropics/claude-code`) and return a clear error when a repo has no events in the window.
- Automatically merges `ggerganov/llama.cpp` → `ggml-org/llama.cpp` in SQL for continuous history across the organization rename, and validates custom user repos against `^[A-Za-z0-9_.-]{1,64}/[A-Za-z0-9_.-]{1,100}$`.

---

## Partner APIs, Frameworks & Tech Stack (Zero Dependencies)

| Layer / Partner | Technology & Role |
| :--- | :--- |
| **F13 Espresso API** | OpenAI-compatible `POST /v1/chat/completions` (`model: "espresso"`). Generates 12 single-object isometric vector landmarks (`photo: true`, semantic XML comments `<!--window-->`, `<!--light strip-->`, `<!--colorful panel-->`) plus on-demand Level-3 **line charts** and **ecosystem flowcharts** with automatic `429 Retry-After` pacing. |
| **ClickHouse** | Public ClickHouse SQL Playground (`github.events`, **11.2B rows**, sorting key `(event_type, repo_name, toDate(created_at))`) — real-time repo metrics, shared-contributor road graphs, 23-month time-travel histories, and live custom `owner/repo` queries reporting true server-side engine time (`statistics.elapsed`) and `rows_read`. |
| **Tavily Search API** | `POST https://api.tavily.com/search` (`include_answer: true`, `max_results: 4`) — fetches HTML-scrubbed engineering release & milestone context anchored to each repository's ClickHouse peak and latest complete month. |
| **Backend** | Pure **Python 3.13** stdlib (`http.server.ThreadingHTTPServer`, `concurrent.futures`, `sqlite3`, `urllib.request`, `xml.etree.ElementTree`, `json`). **Zero `pip install` required.** |
| **Frontend** | Vanilla **HTML5**, modern **CSS3** custom properties & animations, and **ES-module JavaScript** (`static/index.html`, `static/styles.css`, `static/app.js`) with inline sanitized SVG DOM manipulation. **Zero `npm install` or build step required.** |
| **Local Cache & Offline Fallback** | Local SQLite WAL cache (`cache.db`), cached Espresso vector/photo assets (`assets/`), and captured ClickHouse snapshot (`fallback_data.json`). |

---

## HTTP API Reference

| Method & Route | Description |
| :--- | :--- |
| `GET /` | Serves the DataWorld interactive web application |
| `GET /api/health` | Server health, ClickHouse target, cached landmark counts (`city` / `medieval`), API key status |
| `GET /api/scenes` | Lists all worlds, child neighborhoods (`root_worlds`, `scenes`), and themes |
| `GET /api/scene/<scene_id>?theme=city\|medieval` | Returns ClickHouse metrics, shared-contributor roads, 23-month `monthly_totals` (with `share_ppm`) for Time-Travel, compiled semantic SVG landmarks + aligned PNG URLs, and SQL telemetry |
| `GET /api/entity/<owner>/<repo>/history` | 23-month ClickHouse activity history (`Jun 2024 – Apr 2026`) incl. per-month `share_ppm` + SQL & engine timing |
| `POST /api/entity/custom` | Queries ClickHouse live for any custom GitHub `owner/repo` and its shared-contributor roads against the active scene |
| `POST /api/tavily/explain` | Fetches Tavily milestone bullets + clickable citations anchored to ClickHouse peak/latest months |
| `POST /api/espresso/visual` | Generates/serves Level-3 Espresso **line chart** or **ecosystem flowchart** SVG |
| `POST /api/espresso/landmark` | Generates a single `photo: true` Espresso landmark on demand |
| `GET /assets/<file>` | Serves cached Espresso `.svg` and `.png` assets |

---

## Setup, Prewarm & Run

### 1. Environment Variables
Copy `.env.example` to `.env` in the repository root and add your keys:

```bash
cp .env.example .env
```

```env
ESPRESSO_API_KEY=your_f13_espresso_key
TAVILY_API_KEY=your_tavily_key

# Optional overrides (defaults to public ClickHouse Playground github.events)
CLICKHOUSE_URL=https://sql-clickhouse.clickhouse.com
CLICKHOUSE_USER=demo
CLICKHOUSE_PASSWORD=
CLICKHOUSE_DATABASE=default

# Deployment / safety (all optional)
ADMIN_TOKEN=            # only requests with a matching X-Admin-Token header may use force_refresh / ?refresh=1
SITE_URL=               # absolute origin for og:/twitter: tags (otherwise derived from the request Host)
ESPRESSO_TIMEOUT_S=50   # total live-Espresso budget per call; keep below Vercel maxDuration (60s)
DW_RL_HEAVY=40/60       # per-IP POST / heavy route limit (calls/seconds)
DW_RL_PAID_IP=8/600     # per-IP live Espresso/Tavily calls
DW_RL_PAID_GLOBAL=80/3600  # live Espresso/Tavily calls per instance
```

**Credit protection:** `force_refresh` is ignored unless the request carries a matching `X-Admin-Token`; Espresso/Tavily prompts are built server-side from the repo id and ClickHouse data (client-sent labels, metrics and roads are ignored); live paid calls are rate limited per IP and per instance and cached results always keep working.

### 2. Prewarm ClickHouse & F13 Espresso Assets *(Optional — prewarmed assets are included!)*
Prewarms all 4 scenes (`ai-ecosystem`, `huggingface`, `inference-stack`, `database-ecosystem`), 23-month histories for all 20 unique repos, plus the platform-wide baseline, all 12 `photo: true` Espresso landmarks (paced 1.5s apart to respect 2 req/s limits), and 2 Level-3 Espresso visuals:

```bash
python3 prewarm.py --update-fallback
```

Helpful flags:
- `python3 prewarm.py --skip-espresso --skip-charts --update-fallback` — refresh ClickHouse caches only
- `python3 prewarm.py --skip-clickhouse --skip-charts` — generate/verify Espresso landmarks only
- `python3 prewarm.py --force` — regenerate ignoring existing cache

### 3. Run the Server
```bash
python3 server.py
# Listening on http://127.0.0.1:8001 (override with PORT=8002 HOST=0.0.0.0)
```

### 4. Run Offline Verification Tests
Runs the full local unit + in-memory HTTP test suite (semantic SVG compiler, XSS sanitization, 1:1 DOM parity, legacy cache migration, ClickHouse SQL builder, Database Kingdom, Time-Travel `monthly_totals`, Tavily HTML/filler cleaning, and all HTTP routes) with **zero external network calls**:

```bash
python3 -m py_compile *.py
DATAWORLD_QUIET=1 python3 -W default test_local.py
node --check static/app.js
```

---

## Keyboard Shortcuts

- `Esc` — Close modal or deselect current tower
- `M` — Toggle **Modern Tech City** ↔ **Medieval Kingdom**
- `D` — Toggle **Day** ↔ **Night Telemetry** mode
- `I` — Collapse / expand the right Inspector Drawer (full-screen projector mode)
