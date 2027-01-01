# NSE Market-Desk Momentum-Breakout Screener

Real-time multi-timeframe (`15m`, `1h`, `1d`) momentum-breakout screener for NSE (India) equities using **Yahoo Finance (`yfinance`)** by default, with **Zerodha Kite Connect** (`--provider kite`) also supported.

## Setup & Installation

```bash
pip install -r requirements.txt
```

## Getting Zerodha Kite Connect Credentials

1. Create an app on the [Kite Connect developer console](https://developers.kite.trade/) to obtain your **API Key** and **API Secret** (historical data requires the paid Connect plan).
2. Kite has no headless login: each trading day, log in at `https://kite.zerodha.com/connect/login?v=3&api_key=YOUR_API_KEY`. The redirect URL carries a one-time `request_token`.
3. Set either today's `KITE_ACCESS_TOKEN`, or `KITE_API_SECRET` + `KITE_REQUEST_TOKEN` (exchanged once and cached for the day). Never commit these.

### PowerShell (Windows)
```powershell
$env:KITE_API_KEY="your_api_key"
$env:KITE_API_SECRET="your_api_secret"
$env:KITE_REQUEST_TOKEN="todays_request_token"
# or: $env:KITE_ACCESS_TOKEN="todays_access_token"
```

### Static IP via proxy (optional)
Kite requires API calls to come from your registered static IP. To route only Kite traffic through a proxy on that IP:
```powershell
$env:KITE_PROXY="http://user:pass@host:port"      # or socks5h://user:pass@host:port; IPv6 hosts in [brackets]
python screener.py --check-ip                     # prints the IP Kite will see; must match the IP registered in Kite
```

## Angel One SmartAPI (`--provider angelone`)

Set `ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`, `ANGEL_TOTP_SECRET` (Base32 TOTP secret). Angel logs in headlessly with TOTP, so no daily manual step is needed.

For a static IP, route Angel traffic through your proxy and register that proxy's IP in the SmartAPI portal:
```powershell
$env:ANGEL_PROXY="http://user:pass@host:port"     # or socks5h://...; IPv6 hosts in [brackets]
python screener.py --provider angelone --check-ip # IP Angel will see; must match the registered IP
```
REST calls go to `https://apiconnect-v2.angelone.in` by default (override with `ANGEL_API_ROOT`). The `--ws` websocket does not use the proxy; leave it off when a static IP is enforced.

### Optional Telegram Alerts
```powershell
$env:TELEGRAM_BOT_TOKEN="your_bot_token"
$env:TELEGRAM_CHAT_ID="your_chat_id"
```

## Usage

Run a single live scan across all three timeframes (`15m`, `1h`, `1d`) with near-misses:
```powershell
python screener.py --once --near --tf "15m,1h,1d"
```
*(Note: In PowerShell, wrap `"15m,1h,1d"` in quotes because unquoted `,1d` is parsed by PowerShell as decimal `1`.)*

Run continuously during NSE market hours (Mon–Fri, `09:15–15:30` IST) every 180s (using `yfinance` by default, or add `--provider kite`):
```powershell
python screener.py --near --tf "15m,1h,1d"
```

Other useful flags:
- `--provider kite` — use Zerodha Kite Connect (requires the env vars above)
- `--provider yfinance` — use Yahoo Finance (`.NS`, `auto_adjust=False`, default)
- `--closed-only` — drop the still-forming latest bar (handles `15:15–15:30` 1h bar & `15:30` daily close)
- `--volume` — require latest bar volume `> 1.5x` 20-bar average (uses time-of-day cumulative 15m `RVol` on forming bars)
- `--symbols my_list.txt` — load custom symbols (`#` comments supported)
- `--refresh-fno [path]` — download current NSE F&O underlyings from NSE's `fo_mktlots.csv`
- `--refresh-cache` — force re-download of cached ScripMaster and historical candles
- `--ws` — enable Phase 2 `SmartWebSocketV2` live tick updates for forming bars
- `--asof "2026-12-02 13:15"` — replay a historical scan at a past IST timestamp
- `--backtest` — evaluate 1, 3, 5, 10-bar forward returns and max drawdown on `1d` and `1h`
- `--sweep` — run parameter grid sweep (`contraction_ratio` 0.70..1.05, `1h` coil width 2.0..3.5%, `15m` coil width 1.0..1.5%) with a **First-Half (H1) / Second-Half (H2) split** (pick candidate parameters on H1 and verify stability out-of-sample on H2 before editing `CONFIG`)
- `--always` — scan even outside NSE market hours
- `--telegram` — send Telegram alerts for new signals (tags `(forming)` vs `(confirmed)`)
- `--telegram-confirm` — send Telegram follow-up messages when a forming signal confirms or fades at bar close

## Legacy Desktop App & Streamlit Dashboard (`legacy/`)

The older local Streamlit dashboard (`legacy/dashboard.py`), WebView wrapper (`legacy/app_launcher.py`), and PyInstaller spec (`legacy/TightCoilScreener.spec`) have been moved to `legacy/`. The primary web UI lives in `docs/`.

To still run the legacy Streamlit dashboard locally:
```powershell
streamlit run legacy/dashboard.py
```

### Legacy Windows `.exe` (optional)

If rebuilt from `legacy/TightCoilScreener.spec`, `dist\TightCoilScreener.exe` supports:
- **Desktop App mode (default)**: Opens the Streamlit dashboard inside Edge WebView2 (`cache/`, `signals_log.csv`, `fno_symbols.txt` saved next to the `.exe`).
- **Terminal CLI mode**: Pass CLI flags directly, e.g.:
  ```powershell
  .\dist\TightCoilScreener.exe --cli --once --near --tf "15m,1h,1d"
  .\dist\TightCoilScreener.exe --cli --backtest
  ```
- **Rebuild**:
  ```powershell
  pyinstaller --noconfirm --clean legacy/TightCoilScreener.spec
  ```

## Configuration

All rule thresholds, lookbacks, contraction metrics, rate-limit parameters, and cache settings are centralized in `CONFIG` at the top of `screener.py`.

## `providers.py` — Market Data Layer

`providers.py` is a **library module, not a script**: it has no `__main__` or CLI, so `python providers.py` does nothing. It is imported by `screener.py`, `export_site.py` and the legacy dashboard, and runs whenever you run those.

**What it provides**
- **Data providers** behind one interface (`MarketDataProvider.fetch_ohlcv(symbol, timeframe, lookback_days)`): `YFinanceProvider` (default, `.NS` with `.BO` fallback), `KiteProvider` (Zerodha) and `AngelOneProvider` (SmartAPI). Select one with `screener.py --provider yfinance|kite|angelone`.
- **Disk cache** (`CandleDiskCache`, under `cache/<provider>/`): stores candles per symbol and timeframe so later runs fetch only recent bars. `--refresh-cache` bypasses it.
- **Rate limiting** (`RateLimiter`): thread-safe min-gap, per-second and per-minute caps, used by all three providers. The default is **2 requests per second** (`CONFIG["rate_limit"]` in `screener.py`, or `--max-rps N`). `YFinanceProvider` downloads one ticker per request, and an empty result is retried once. Yahoo reports throttling as "possibly delisted", so after 5 empty results in a row it pauses for 20s and does **not** cache those symbols as missing.
- **Candle cleaning and validation**: `normalize_ohlcv_df`, `sanitize_candles`, `validate_candles` and `resample_daily_to_weekly`. Bad candles (for example `low > min(open, close)` or negative volume) show up as "Skipped irregular candles" in the scan report.
- **Symbol universes**: `fetch_nse_fno_symbols`, `fetch_nse_all_equity_symbols`, `fetch_nse_liquid_mcap_symbols` and `fetch_nse_young_ipo_symbols` download NSE lists and write the `*_symbols.txt` files.
- **Live ticks** (optional, `--ws`): `TickAggregator` and WebSocket wrappers for forming bars.
- **Secret redaction**: log filter that masks API keys, tokens and TOTP secrets.

**Using it directly from Python**
```python
from pathlib import Path
from providers import YFinanceProvider, fetch_nse_young_ipo_symbols

prov = YFinanceProvider(cache_dir=Path("cache"))
df = prov.fetch_ohlcv("RELIANCE", "1d", lookback_days=60)   # OHLCV DataFrame, IST index
ipos = fetch_nse_young_ipo_symbols()                         # list of recently listed symbols
```

To exercise it from the command line, run the scanner on a small list:
```powershell
python screener.py --provider yfinance --symbols my_list.txt --tf "1d,1w" --once --always
```

## `sector_export.py` — Sector Desk Data Refresh

`sector_export.py` is a **runnable script** (unlike `providers.py`). It refreshes the Sector Desk JSON files in `docs/data/sector/` that the website reads (`docs/sector.js`, `docs/sector-rrg.js`). It reuses `RateLimiter` and `now_ist` from `providers.py`.

**Run it**
```powershell
python sector_export.py
```
It takes no flags. It always writes to `docs/data/sector/` and caches closes in `cache/sector/`. To call it from code, use `refresh_sector_data(sector_dir, cache_dir=None, trade_date=None)`; it returns a summary of which files were updated and which were kept. `export_site.py --include-sector` and `--sector-only` call the same function.

**What it refreshes** (weekends roll back to the previous Friday)

| Output file | Source |
|---|---|
| `rs.json` | NSE daily bhavcopy (prices, % change) and the 52-week high/low CSV |
| `indices.json`, `read.json` | NSE `allIndices` |
| `news.json` | NSE corporate announcements |
| `leaders.json`, `clusters.json`, `closes.json`, `rrg.json` | computed from a daily-close matrix for tracked symbols (Sector Leaders, High Clusters, Breadth Explorer, JdK-style RRG for sectors and industries, weekly and daily) |

Tracked symbols come from `liquid_mcap_300_symbols.txt`, `fno_symbols.txt` and `young_ipo_symbols.txt`, plus every symbol in `sector_map.json` that has an industry. Closes are downloaded from Yahoo Finance in chunks of 100 and stored in `cache/sector/sector_1d_closes.parquet`, so later runs only fetch the missing days.

`sessions.json`, `sectors.json`, `setups-daily.json`, `setups-weekly.json` and `highs-lows.json` are seeded files that this script does not regenerate.

**Design rule:** it never invents numbers. If a feed is down or a file can't be computed, the existing file is left untouched and a warning is logged. The printed summary lists `updated` and `kept_seeded` files.

**Automation:** the `Update Sector Desk Data` workflow (`.github/workflows/update-sector-data.yml`) runs it Mon–Fri at 19:00 IST, after the test suite, and commits changes in `docs/data/sector/`.

**Rate limiting:** NSE requests go through a `RateLimiter` capped at 2 requests per second and 40 per minute. The Yahoo Finance close download is not rate-limited.

## Static Website on GitHub Pages (`github.io`)

You can publish a free, auto-updated web dashboard with interactive **TradingView Lightweight Charts** directly from `docs/` via GitHub Actions:

1. **Generate data locally (optional test)**:
   ```powershell
   python export_site.py --output-dir docs/data
   ```
   Preview locally before pushing:
   ```powershell
   python -m http.server 8765 -d docs
   ```
   Then open `http://localhost:8765`.
2. **Push to GitHub** (`main` branch), making sure `.github/workflows/update-site.yml`, `export_site.py`, `requirements-ci.txt`, and `docs/` are committed.
3. **Enable GitHub Pages**: In your GitHub repo go to **Settings → Pages → Build and deployment** and set **Source** to **GitHub Actions**. `deploy-pages.yml` combines `docs/` from `main` with the generated data from the `data` branch.
4. **Enable Workflow Write Access**: Go to **Settings → Actions → General → Workflow permissions**, select **Read and write permissions**, and save.

   Daily runs commit generated data (`docs/data/summary.json`, `docs/data/charts/`, `docs/data/sector/`, `signals_log.csv`) to the `data` branch, never to `main`. Scheduled runs are skipped on the holidays in `nse_holidays.json`; manual runs always proceed. To preview the latest data locally, run `bash tools/data_branch.sh hydrate` (discard afterwards with `git checkout -- docs/data signals_log.csv`).
5. **Optional Telegram Breakout Alerts in GitHub Actions**:
   - Create a bot via `@BotFather` on Telegram and get your `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
   - In your GitHub repo go to **Settings → Secrets and variables → Actions → New repository secret** and add:
     - `TELEGRAM_BOT_TOKEN`
     - `TELEGRAM_CHAT_ID`
   - Never commit tokens in code or files. When both secrets are set, `export_site.py` sends a Telegram summary (symbol, timeframe, close, breakout level, stop, risk%) whenever NEW breakouts appear vs the previous run; when unset, alerts are skipped silently.
6. **Trigger & Automate**: Go to **Actions → Update Market-Desk Screener Site → Run workflow** once immediately. Afterwards:
   - The scanner (`export_site.py --output-dir docs/data`) runs once on weekdays at `18:00 IST` (`12:30 UTC`), after market close, and commits updates to `docs/data/` and `signals_log.csv`.
   - Evening EOD Sector Data refresh (`export_site.py --sector-only --output-dir docs/data`) runs Mon–Fri at `19:15 IST` (`13:45 UTC`) so intraday scans stay fast.
   - To re-seed `docs/data/sector/*.json` from `/reference/sector-desk/`, run `python tools/convert_sector_reference.py`. To refresh public NSE feeds (Bhavcopy prices, `allIndices`, corporate announcements) locally, run `python export_site.py --sector-only --output-dir docs/data`.
   - Web dashboard features: **Scanner** (`1W/1D/1H/15M`, `All / F&O / Young IPO`, Market Read strip, Leading Sectors filter, clickable Sector `#Rank` badges), **Watchlist** (Coiling setups + local Holdings & Corporate Announcements), **Sectors** (Market Read, Last Sessions heatmap, Top 7 sectors & strongest stocks, Fresh Highs/Lows, NSE Indices ranking), **Rotation** (interactive Daily/Weekly RRG canvas), **Swing Setups** (Daily & Weekly setups by sector), **Trade Journal** (`localStorage` + R-multiple equity curve + JSON import/export), **Tools** (Stock Finder & unified Position Size Calculator synced with Chart Inspector), **How it works** drawer, `"?"` header tooltips, `Ctrl+K` / `Esc` search, CSV export, `NSE:SYMBOL` watchlist copy, and mobile cards (`<= 960px`).

## Running Tests

```bash
python -m pytest -v
```

## Starting the updates on time

GitHub often runs timed workflows hours late. A free scheduler such as cron-job.org can start them instead; the GitHub timers stay as a backup and skip when the work is already done.

1. In GitHub, open Settings > Developer settings > Fine-grained tokens and create a token for this repository only, with **Actions: Read and write**. Note its expiry date.
2. Create two jobs in the scheduler, Monday to Friday, time zone Asia/Kolkata:

| Job | Time | URL |
|---|---|---|
| Screener | 18:00 | `https://api.github.com/repos/BParesh89/PB-market-desk/actions/workflows/update-site.yml/dispatches` |
| Sector data | 20:00 | `https://api.github.com/repos/BParesh89/PB-market-desk/actions/workflows/update-sector-data.yml/dispatches` |

3. For each job set the method to `POST`, add the headers `Authorization: Bearer <token>` and `Accept: application/vnd.github+json`, and use this body:

```json
{"ref": "main", "inputs": {"scheduled": "true"}}
```

A response of `204 No Content` means the run was accepted. Keep the token out of this repository.
