# ==========================================
# BAGIAN 1 dari 8: KONFIGURASI & KONEKSI API
# ==========================================
from concurrent.futures import ThreadPoolExecutor, as_completed
from operator import itemgetter
import math
import re
import threading
import time
import xml.etree.ElementTree as ET
import requests
import urllib3
import streamlit as st

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

st.set_page_config(page_title="Preferensi Sinyal 5 Pilar Pro", layout="wide")

DAFTAR_KOIN = (
    ("BTC", "Bitcoin"),
    ("ETH", "Ethereum"),
    ("SOL", "Solana"),
    ("BNB", "BNB"),
    ("XRP", "XRP"),
    ("ICP", "ICP"),
    ("NOT", "Not Coin"),
    ("SATS", "Sats"),
)

ALIAS_BERITA_KOIN = {
    "BTC": ("btc", "bitcoin"),
    "ETH": ("eth", "ethereum"),
    "SOL": ("sol", "solana"),
    "BNB": ("bnb", "binance coin"),
    "XRP": ("xrp", "ripple"),
    "ICP": ("icp", "internet computer"),
    "NOT": ("notcoin", "not coin"),
    "SATS": ("sats", "ordinals", "brc-20"),
}

DEFILLAMA_CHAIN = {
    "BTC": "Bitcoin",
    "ETH": "Ethereum",
    "SOL": "Solana",
    "BNB": "BSC",
    "XRP": "Ripple",
    "ICP": "ICP",
}

COINGECKO_ID = {
    "BTC": "bitcoin",
    "ETH": "ethereum",
    "SOL": "solana",
    "BNB": "binancecoin",
    "XRP": "ripple",
    "ICP": "internet-computer",
    "NOT": "notcoin",
    "SATS": "1000sats-ordinals",
}

PROTO = "https://"
OKX_HOSTS = ("www." + "okx.com", "www." + "okx.me")

HEADERS_JSON = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/xml, application/xml, text/html;q=0.9, */*;q=0.8",
}

@st.cache_resource
def get_session():
    s = requests.Session()
    s.headers.update(HEADERS_JSON)
    adapter = requests.adapters.HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=0)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s

SESSION = get_session()
_OKX_LOCK = threading.Lock()
_LAST_OKX_CALL = 0.0

def fetch_okx(endpoint, params):
    global _LAST_OKX_CALL
    last_err = ""
    for _ in range(3):
        with _OKX_LOCK:
            sekarang = time.time()
            tunggu = 0.11 - (sekarang - _LAST_OKX_CALL)
            if tunggu > 0:
                time.sleep(tunggu)
            _LAST_OKX_CALL = time.time()

        for host in OKX_HOSTS:
            try:
                r = SESSION.get(PROTO + host + endpoint, params=params, timeout=4, verify=False)
                if r.status_code == 200:
                    data = r.json()
                    if data.get("code") == "50011":
                        last_err = "Rate limit OKX"
                        time.sleep(0.5)
                        break
                    return data, None
                elif r.status_code == 429:
                    last_err = "HTTP 429 Too Many Requests"
                    time.sleep(0.5)
                    break
                last_err = f"HTTP {r.status_code}"
            except Exception as e:
                last_err = str(e)
    return None, last_err





# ==========================================
# BAGIAN 2 dari 8: HARGA, KURS, & PILAR LIKUIDITAS (25%)
# ==========================================
@st.cache_data(ttl=25, show_spinner=False)
def _raw_all_prices():
    res, _ = fetch_okx("/api/v5/market/tickers", {"instType": "SWAP"})
    prices = {}
    if res and res.get("code") == "0":
        for item in res.get("data", []):
            inst_id = item.get("instId", "")
            if inst_id.endswith("-USDT-SWAP"):
                koin = inst_id.replace("-USDT-SWAP", "")
                prices[koin] = float(item.get("last", 0))
    return prices

@st.cache_data(ttl=3600, show_spinner=False)
def _raw_usd_to_idr():
    sumber_list = (
        ("FloatRates", "www." + "floatrates.com", "/daily/usd.json", ("idr", "rate")),
        ("Frankfurter", "api." + "frankfurter.dev", "/v1/latest?base=USD&symbols=IDR", ("rates", "IDR")),
        ("OpenER-API", "open." + "er-api.com", "/v6/latest/USD", ("rates", "IDR")),
        ("Currency-CDN", "cdn." + "jsdelivr.net", "/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.min.json", ("usd", "idr")),
    )
    for nama, host, path, jalur in sumber_list:
        try:
            r = SESSION.get(PROTO + host + path, timeout=3, verify=False)
            if r.status_code == 200:
                data = r.json()
                for kunci in jalur:
                    data = data[kunci]
                kurs = float(data)
                if kurs > 1000:
                    return kurs, nama
        except Exception:
            continue
    return None, None

def get_okx_long_short(coin, period):
    res, err = fetch_okx("/api/v5/rubik/stat/contracts/long-short-account-ratio", {"ccy": coin, "period": period})
    if err or not res:
        return None, err
    data_list = res.get("data", [])
    if res.get("code") == "0" and len(data_list) > 0:
        idx = 1 if (period in ("1H", "1D") and len(data_list) > 1) else 0
        row = itemgetter(idx)(data_list)
        return float(itemgetter(1)(row)), None
    return None, f"Gagal ambil rasio: {res}"

def get_okx_whale_volume(coin, period):
    res, err = fetch_okx("/api/v5/rubik/stat/taker-volume", {"ccy": coin, "instType": "CONTRACTS", "period": period})
    if err or not res:
        return None, None, None, err
    data_list = res.get("data", [])
    if res.get("code") == "0" and len(data_list) > 0:
        idx = 1 if (period in ("1H", "1D") and len(data_list) > 1) else 0
        row = itemgetter(idx)(data_list)
        sell_vol = float(itemgetter(1)(row))
        buy_vol = float(itemgetter(2)(row))
        ratio_vol = buy_vol / sell_vol if sell_vol > 0 else 1.0
        total = buy_vol + sell_vol
        buy_pct = (buy_vol / total * 100) if total > 0 else 50.0
        sell_pct = (sell_vol / total * 100) if total > 0 else 50.0
        return ratio_vol, buy_pct, sell_pct, None
    return None, None, None, f"Gagal ambil volume: {res}"

def get_okx_open_interest(coin, period):
    res, err = fetch_okx("/api/v5/rubik/stat/contracts/open-interest-volume", {"ccy": coin, "period": period})
    if err or not res:
        return None, 0.0, err
    data_list = res.get("data", [])
    if res.get("code") == "0" and len(data_list) >= 2:
        idx_now = 1 if (period in ("1H", "1D") and len(data_list) > 2) else 0
        idx_prev = idx_now + 1
        oi_now = float(data_list[idx_now][1])
        oi_prev = float(data_list[idx_prev][1])
        oi_chg_pct = ((oi_now - oi_prev) / oi_prev * 100) if oi_prev > 0 else 0.0
        return oi_now, oi_chg_pct, None
    return None, 0.0, "Data OI tidak cukup"

def get_okx_orderbook_imbalance(coin):
    inst_id = f"{coin}-USDT-SWAP"
    res, err = fetch_okx("/api/v5/market/books", {"instId": inst_id, "sz": "20"})
    if err or not res or res.get("code") != "0":
        return 0.0
    data = res.get("data", [])
    if not data:
        return 0.0
    bids = data[0].get("bids", [])
    asks = data[0].get("asks", [])
    vol_bid = sum(float(b[1]) for b in bids)
    vol_ask = sum(float(a[1]) for a in asks)
    total = vol_bid + vol_ask
    if total == 0:
        return 0.0
    return (vol_bid - vol_ask) / total

def get_okx_funding_rate(coin):
    inst_id = f"{coin}-USDT-SWAP"
    res, err = fetch_okx("/api/v5/public/funding-rate", {"instId": inst_id})
    if err or not res:
        return None, err
    if res.get("code") == "0" and len(res.get("data", [])) > 0:
        row = itemgetter(0)(res["data"])
        rate = float(row.get("fundingRate", 0)) * 100
        return rate, None
    return None, f"Gagal ambil funding rate: {res}"





# ==========================================
# BAGIAN 3 dari 8: ON-CHAIN (20%), TEKNIKAL + ATR (8%) & BACKTEST
# ==========================================
@st.cache_data(ttl=1800, show_spinner=False)
def get_onchain_dan_tokenomics():
    tvl_map = {}
    try:
        r = SESSION.get(PROTO + "api." + "llama.fi" + "/v2/chains", timeout=6, verify=False)
        if r.status_code == 200:
            for c in r.json():
                name = c.get("name", "")
                tvl = float(c.get("tvl", 0))
                tvl_map[name] = tvl
    except Exception:
        pass

    cg_map = {}
    try:
        ids_str = ",".join(COINGECKO_ID.values())
        url_cg = (
            PROTO + "api." + "coingecko.com" + "/api/v3/coins/markets"
            f"?vs_currency=usd&ids={ids_str}&order=market_cap_desc&sparkline=false&price_change_percentage=24h,7d"
        )
        r = SESSION.get(url_cg, timeout=6, verify=False)
        if r.status_code == 200:
            for item in r.json():
                cg_id = item.get("id")
                mcap = float(item.get("market_cap") or 0)
                fdv = float(item.get("fully_diluted_valuation") or mcap or 1)
                vol_24h = float(item.get("total_volume") or 0)
                chg_7d = float(item.get("price_change_percentage_7d_in_currency") or 0)
                rasio_suplai = (mcap / fdv) if fdv > 0 else 1.0
                turnover = (vol_24h / mcap) if mcap > 0 else 0.0
                cg_map[cg_id] = {
                    "mcap": mcap,
                    "fdv": fdv,
                    "rasio_suplai": min(1.0, rasio_suplai),
                    "turnover": turnover,
                    "chg_7d": chg_7d,
                }
    except Exception:
        pass

    hasil_koin = {}
    for kode, _ in DAFTAR_KOIN:
        chain_name = DEFILLAMA_CHAIN.get(kode)
        tvl_val = tvl_map.get(chain_name, 0.0) if chain_name else 0.0
        cg_info = cg_map.get(COINGECKO_ID.get(kode), {})

        rasio_suplai = cg_info.get("rasio_suplai", 0.75)
        turnover = cg_info.get("turnover", 0.05)
        chg_7d = cg_info.get("chg_7d", 0.0)

        s_suplai = (rasio_suplai - 0.5) * 1.2
        s_turnover = min(0.5, max(-0.3, (turnover - 0.04) * 4.0))
        s_tvl = 0.25 if tvl_val > 1_000_000_000 else (0.10 if tvl_val > 100_000_000 else 0.0)

        skor_onchain = max(-1.0, min(1.0, s_suplai + s_turnover + s_tvl))

        hasil_koin[kode] = {
            "tvl": tvl_val,
            "rasio_suplai_pct": rasio_suplai * 100,
            "turnover_pct": turnover * 100,
            "chg_7d": chg_7d,
            "skor_onchain": skor_onchain,
        }
    return hasil_koin

def _hitung_series_ema(data, periode):
    if not data:
        return []
    k = 2 / (periode + 1)
    ema_list = [data[0]]
    for harga in data[1:]:
        ema_list.append((harga * k) + (ema_list[-1] * (1 - k)))
    return ema_list

def _hitung_series_rsi(closes, length=14):
    rsi_series = [50.0] * len(closes)
    if len(closes) <= length:
        return rsi_series
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]
    avg_gain = sum(gains[:length]) / length
    avg_loss = sum(losses[:length]) / length
    rsi_series[length] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + (avg_gain / avg_loss)))
    for i in range(length, len(gains)):
        avg_gain = (avg_gain * (length - 1) + gains[i]) / length
        avg_loss = (avg_loss * (length - 1) + losses[i]) / length
        rsi_series[i + 1] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + (avg_gain / avg_loss)))
    return rsi_series

def _jalankan_backtest_historis(closes, highs, lows, volumes, ema9_s, ema21_s, macd_hist_s, rsi_s, atr_val):
    """Simulasi uji historis SPOT responsif (EMA 9/21 Cepat + Volume Spike + RSI Sehat + Fee 0.2%)."""
    if len(closes) < 50 or atr_val <= 0:
        return {"total_trades": 0, "win_rate": 0.0, "net_pnl_pct": 0.0, "wins": 0, "losses": 0}

    wins = 0
    losses = 0
    net_pnl = 0.0
    sedang_hold = False
    entry_p = 0.0
    sl_p = 0.0
    tp_p = 0.0
    fee_spot_pct = 0.20

    for i in range(30, len(closes) - 1):
        c = closes[i]
        h_next = highs[i + 1]
        l_next = lows[i + 1]

        if sedang_hold:
            if l_next <= sl_p:
                losses += 1
                net_pnl += (((sl_p - entry_p) / entry_p) * 100) - fee_spot_pct
                sedang_hold = False
            elif h_next >= tp_p:
                wins += 1
                net_pnl += (((tp_p - entry_p) / entry_p) * 100) - fee_spot_pct
                sedang_hold = False
            continue

        vol_rata20 = sum(volumes[i - 20 : i]) / 20 if i >= 20 else volumes[i]
        vol_kuat = volumes[i] >= (1.15 * vol_rata20)
        tren_cepat = c > ema9_s[i] and ema9_s[i] > ema21_s[i]
        momentum_akselerasi = macd_hist_s[i] > 0 and macd_hist_s[i] > macd_hist_s[i - 1] and (48.0 <= rsi_s[i] <= 68.0)

        if tren_cepat and momentum_akselerasi and vol_kuat:
            sedang_hold = True
            entry_p = c
            sl_p = entry_p - (1.4 * atr_val)
            tp_p = entry_p + (1.8 * atr_val)

    total = wins + losses
    win_rate = (wins / total * 100) if total > 0 else 0.0
    return {
        "total_trades": total,
        "wins": wins,
        "losses": losses,
        "win_rate": win_rate,
        "net_pnl_pct": net_pnl,
    }

def get_okx_teknikal(coin, period, length=14):
    inst_id = f"{coin}-USDT-SWAP"
    res, err = fetch_okx("/api/v5/market/candles", {"instId": inst_id, "bar": period, "limit": 120})
    if err or not res:
        return None, err
    raw_data = res.get("data", [])
    if res.get("code") != "0" or len(raw_data) <= 52:
        return None, f"Data candle tidak cukup: {res}"

    if period in ("1H", "1D"):
        candles = list(reversed(raw_data[1:]))
    else:
        candles = list(reversed(raw_data))

    highs = [float(c[2]) for c in candles]
    lows = [float(c[3]) for c in candles]
    closes = [float(c[4]) for c in candles]
    volumes = [float(c[5]) for c in candles]
    current_price = float(raw_data[0][4])

    # 1. RSI (14)
    rsi_series = _hitung_series_rsi(closes, length)
    rsi = rsi_series[-1]
    prev_rsi = rsi_series[-2] if len(rsi_series) >= 2 else 50.0
    rsi_naik = rsi > prev_rsi

    # 2. EMA Cepat (9 & 21) + EMA Tren (20 & 50)
    ema9_series = _hitung_series_ema(closes, 9)
    ema21_series = _hitung_series_ema(closes, 21)
    ema20_series = _hitung_series_ema(closes, 20)
    ema50_series = _hitung_series_ema(closes, 50)
    ema20 = ema20_series[-1]
    ema50 = ema50_series[-1]

    # 3. MACD (12, 26, 9)
    ema12_series = _hitung_series_ema(closes, 12)
    ema26_series = _hitung_series_ema(closes, 26)
    macd_line = [e12 - e26 for e12, e26 in zip(ema12_series, ema26_series)]
    signal_line = _hitung_series_ema(macd_line, 9)
    macd_hist_series = [m - s for m, s in zip(macd_line, signal_line)]
    macd_hist = macd_hist_series[-1]

    # 4. Bollinger Bands (20, 2)
    bb_window = closes[-20:]
    bb_mid = sum(bb_window) / 20
    variance = sum((x - bb_mid) ** 2 for x in bb_window) / 20
    std_dev = math.sqrt(variance)
    bb_upper = bb_mid + (2 * std_dev)
    bb_lower = bb_mid - (2 * std_dev)
    bb_pos = (closes[-1] - bb_lower) / (bb_upper - bb_lower) if (bb_upper - bb_lower) > 0 else 0.5

    # 5. Konfirmasi Volume
    vol_avg = sum(volumes[-20:]) / 20 if len(volumes) >= 20 else (sum(volumes) / len(volumes))
    vol_spike = (volumes[-1] / vol_avg) if vol_avg > 0 else 1.0

    # 6. ATR (14) untuk Manajemen Risiko Stop-Loss & Take-Profit
    tr_list = []
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        tr_list.append(tr)
    atr14 = sum(tr_list[-14:]) / 14 if len(tr_list) >= 14 else (sum(tr_list) / len(tr_list))

    # 7. Simulasi Backtesting Historis Cepat & Selektif
    hasil_backtest = _jalankan_backtest_historis(
        closes, highs, lows, volumes, ema9_series, ema21_series, macd_hist_series, rsi_series, atr14
    )

    return {
        "price": current_price,
        "close_ref": closes[-1],
        "rsi": rsi,
        "rsi_naik": rsi_naik,
        "ema20": ema20,
        "ema50": ema50,
        "macd_hist": macd_hist,
        "bb_upper": bb_upper,
        "bb_lower": bb_lower,
        "bb_pos": bb_pos,
        "vol_spike": vol_spike,
        "atr14": atr14,
        "backtest": hasil_backtest,
    }, None








# ==========================================
# BAGIAN 4 dari 8: MAKROEKONOMI (35%) & SENTIMEN BERITA (12%)
# ==========================================
KATA_BULLISH = (
    "surge", "soar", "rally", "bull", "bullish", "inflow", "inflows", "adopt", "adoption",
    "approve", "approved", "ath", "gain", "gains", "accumulate", "accumulation", "rate cut",
    "rise", "rises", "jump", "jumps", "rebound", "recovery", "etf", "boost", "breakout", "dovish"
)
KATA_BEARISH = (
    "crash", "plunge", "drop", "drops", "bear", "bearish", "outflow", "outflows", "hack", "hacked",
    "exploit", "lawsuit", "ban", "banned", "dump", "liquidation", "liquidations", "inflation",
    "hawkish", "fall", "falls", "slump", "sell-off", "selloff", "decline", "warning", "sec sues", "rate hike"
)

RE_BULLISH = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in KATA_BULLISH) + r")\b", re.IGNORECASE)
RE_BEARISH = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in KATA_BEARISH) + r")\b", re.IGNORECASE)

def _skor_teks_berita(teks):
    return len(RE_BULLISH.findall(teks)) - len(RE_BEARISH.findall(teks))

def _fetch_yahoo_chart(symbols):
    for sym in symbols:
        for host in ("query1.finance." + "yahoo.com", "query2.finance." + "yahoo.com"):
            try:
                url = f"{PROTO}{host}/v8/finance/chart/{sym}?interval=1d&range=1mo"
                r = SESSION.get(url, timeout=6, verify=False)
                if r.status_code == 200:
                    result_list = r.json().get("chart", {}).get("result", [])
                    if result_list:
                        quote_list = result_list[0].get("indicators", {}).get("quote", [])
                        if quote_list:
                            closes = [float(c) for c in quote_list[0].get("close", []) if c is not None]
                            if len(closes) >= 2:
                                val = closes[-1]
                                chg = ((val - closes[-2]) / closes[-2]) * 100
                                return val, chg
            except Exception:
                continue
    return None, 0.0

@st.cache_data(ttl=300, show_spinner=False)
def get_makro_dan_sentimen():
    def _ambil_fng():
        for path_fng in ("/fng/?limit=1", "/fng/"):
            try:
                r = SESSION.get(PROTO + "api." + "alternative.me" + path_fng, timeout=6, verify=False)
                if r.status_code == 200:
                    data_list = r.json().get("data", [])
                    if data_list:
                        item = data_list[0]
                        return int(item.get("value", 50)), item.get("value_classification", "Neutral")
            except Exception:
                continue
        try:
            r = SESSION.get(PROTO + "alternative." + "me/crypto/fear-and-greed-index/", timeout=6, verify=False)
            if r.status_code == 200:
                match = re.search(r'fng-circle">\s*(\d+)\s*<', r.text)
                if match:
                    val = int(match.group(1))
                    cls = (
                        "Extreme Fear" if val <= 24 else
                        "Fear" if val <= 49 else
                        "Neutral" if val == 50 else
                        "Greed" if val <= 74 else "Extreme Greed"
                    )
                    return val, cls
        except Exception:
            pass
        return None, "Tidak Tersedia"

    def _ambil_rss():
        sumber_rss = (
            ("Cointelegraph", PROTO + "cointelegraph." + "com/rss"),
            ("CoinDesk", PROTO + "www." + "coindesk.com" + "/arc/outboundfeeds/rss/"),
            ("Decrypt", PROTO + "decrypt." + "co/feed"),
        )
        skor_mentah = 0
        judul_list = []
        sumber_aktif = ""
        for nama_rss, url_rss in sumber_rss:
            try:
                r = SESSION.get(url_rss, timeout=6, verify=False)
                if r.status_code == 200 and len(r.content) > 200:
                    root = ET.fromstring(r.content)
                    items = root.findall(".//item")[:25]
                    if items:
                        sumber_aktif = nama_rss
                        for item in items:
                            title_el = item.find("title")
                            judul = title_el.text.strip() if (title_el is not None and title_el.text) else ""
                            if judul:
                                judul_list.append(judul)
                                skor_mentah += _skor_teks_berita(judul)
                        break
            except Exception:
                continue
        return skor_mentah, judul_list, sumber_aktif

    def _ambil_makro_global():
        dxy_val, dxy_chg = _fetch_yahoo_chart(("DX-Y.NYB", "UUP"))
        us10y_val, us10y_chg = _fetch_yahoo_chart(("%5ETNX", "IEF"))
        spx_val, spx_chg = _fetch_yahoo_chart(("%5EGSPC", "SPY"))
        return (dxy_val, dxy_chg), (us10y_val, us10y_chg), (spx_val, spx_chg)

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_fng = pool.submit(_ambil_fng)
        f_rss = pool.submit(_ambil_rss)
        f_makro = pool.submit(_ambil_makro_global)
        fng_val, fng_class = f_fng.result()
        skor_berita_mentah, judul_berita, sumber_berita_aktif = f_rss.result()
        (dxy_val, dxy_chg), (us10y_val, us10y_chg), (spx_val, spx_chg) = f_makro.result()

    label_berita = "Bullish" if skor_berita_mentah >= 2 else ("Bearish" if skor_berita_mentah <= -2 else "Netral")
    label_dxy = "Bullish Kripto" if dxy_chg <= -0.20 else ("Bearish Kripto" if dxy_chg >= 0.20 else "Netral")

    s_dxy = max(-1.0, min(1.0, -dxy_chg * 1.5)) if dxy_val is not None else 0.0
    s_yield = max(-1.0, min(1.0, -us10y_chg * 0.4)) if us10y_val is not None else 0.0
    s_spx = max(-1.0, min(1.0, spx_chg * 0.8)) if spx_val is not None else 0.0
    skor_pilar_makro = (s_dxy * 0.45) + (s_yield * 0.25) + (s_spx * 0.30)

    s_fng = max(-0.85, min(0.85, (50.0 - fng_val) / 60.0)) if fng_val is not None else 0.0
    s_news = max(-1.0, min(1.0, skor_berita_mentah / 5.0))
    skor_pilar_sentimen = (s_fng * 0.50) + (s_news * 0.50)

    return {
        "skor_makro": skor_pilar_makro,
        "skor_sentimen": skor_pilar_sentimen,
        "fng_val": fng_val,
        "fng_class": fng_class,
        "skor_berita": skor_berita_mentah,
        "label_berita": label_berita,
        "sumber_berita": sumber_berita_aktif,
        "judul_berita": judul_berita,
        "dxy_val": dxy_val,
        "dxy_chg": dxy_chg,
        "label_dxy": label_dxy,
        "us10y_val": us10y_val,
        "us10y_chg": us10y_chg,
        "spx_val": spx_val,
        "spx_chg": spx_chg,
    }

def analisis_berita_spesifik_koin(kode, daftar_judul):
    keywords = ALIAS_BERITA_KOIN.get(kode, (kode.lower(),))
    pola_koin = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in keywords) + r")\b", re.IGNORECASE)
    berita_terkait = [j for j in daftar_judul if pola_koin.search(j)]
    skor_koin = sum(_skor_teks_berita(j) for j in berita_terkait)
    return berita_terkait, skor_koin





# ==========================================
# BAGIAN 5 dari 8: INTERPRETASI, ATR RISK & PEMBOBOTAN 5 PILAR
# ==========================================
def format_harga_koin(coin, harga, kurs_idr):
    def fmt_usd(val):
        if val < 0.0001:
            return f"$ {val:,.10f}"
        elif val < 0.01:
            return f"$ {val:,.6f}"
        elif val < 1:
            return f"$ {val:,.4f}"
        return f"$ {val:,.2f}"

    if coin == "BTC" or kurs_idr is None:
        return fmt_usd(harga)

    harga_idr = harga * kurs_idr
    if harga_idr < 0.01:
        return f"Rp. {harga_idr:,.6f}"
    elif harga_idr < 1:
        return f"Rp. {harga_idr:,.4f}"
    elif harga_idr < 1000:
        return f"Rp. {harga_idr:,.3f}"
    return f"Rp. {harga_idr:,.2f}"

def hitung_manajemen_risiko_atr(harga, atr, sinyal_singkat):
    """Menghitung level Cut Loss dan Target Profit otomatis khusus Trading SPOT (selalu posisi Beli)."""
    if atr <= 0 or harga <= 0:
        return None

    sl = harga - (1.5 * atr)
    tp1 = harga + (2.0 * atr)
    tp2 = harga + (3.5 * atr)

    risiko_pct = abs((harga - sl) / harga) * 100
    reward1_pct = abs((tp1 - harga) / harga) * 100
    reward2_pct = abs((tp2 - harga) / harga) * 100
    return {
        "arah": "SPOT",
        "sinyal_saat_ini": sinyal_singkat,
        "entry": harga,
        "sl": max(0.0, sl),
        "tp1": max(0.0, tp1),
        "tp2": max(0.0, tp2),
        "risiko_pct": risiko_pct,
        "reward1_pct": reward1_pct,
        "reward2_pct": reward2_pct,
    }

def cek_likuiditas_derivatif(akun, volume, oi_chg, ob_imb, funding):
    catatan = []
    if akun > 1.8 and volume < 0.92:
        catatan.append("🚨 Jebakan Long Ritel (Ritel ramai beli, Taker jual dominan).")
        level = "error"
    elif akun < 0.72 and volume > 1.12:
        catatan.append("💎 Akumulasi Smart Money (Ritel panik short, Taker beli menyerap).")
        level = "success"
    elif volume > 1.15:
        catatan.append("🚀 Volume beli agresif mendominasi pasar.")
        level = "success"
    elif volume < 0.85:
        catatan.append("🐻 Tekanan jual agresif mendominasi pasar.")
        level = "warning"
    else:
        catatan.append("⚖️ Arus taker beli dan jual relatif seimbang.")
        level = "info"

    if oi_chg > 1.5:
        catatan.append(f"📈 Open Interest naik (+{oi_chg:.2f}%): Modal baru masuk memperkuat pergerakan.")
    elif oi_chg < -1.5:
        catatan.append(f"📉 Open Interest turun ({oi_chg:.2f}%): Terjadi penutupan posisi / likuidasi.")

    if ob_imb > 0.15:
        catatan.append("🧱 Tembok Beli (Bid Wall) lebih tebal di Order Book.")
    elif ob_imb < -0.15:
        catatan.append("🧱 Tembok Jual (Ask Wall) lebih tebal menahan kenaikan.")

    if funding is not None:
        if funding > 0.03:
            catatan.append(f"⚠️ Funding mahal ({funding:+.4f}%): Rawan Long Squeeze.")
        elif funding < -0.01:
            catatan.append(f"💎 Funding negatif ({funding:+.4f}%): Potensi Short Squeeze.")

    return " ".join(catatan), level

def cek_tren_dan_teknikal_lengkap(teknikal):
    price = teknikal["close_ref"]
    rsi = teknikal["rsi"]
    ema20 = teknikal["ema20"]
    ema50 = teknikal["ema50"]
    macd_hist = teknikal["macd_hist"]
    bb_pos = teknikal["bb_pos"]
    vol_spike = teknikal["vol_spike"]

    uptrend = price > ema20 and ema20 > ema50
    downtrend = price < ema20 and ema20 < ema50
    label_tren = "Uptrend (EMA20 > EMA50)" if uptrend else ("Downtrend (EMA20 < EMA50)" if downtrend else "Konsolidasi EMA")
    label_macd = "MACD Bullish" if macd_hist > 0 else "MACD Bearish"
    label_bb = "Dekat Pita Atas BB" if bb_pos > 0.85 else ("Dekat Pita Bawah BB" if bb_pos < 0.15 else "Area Tengah BB")
    label_vol = f"Lonjakan Vol {vol_spike:.1f}x" if vol_spike >= 1.3 else "Vol Normal"

    ringkasan = f"**{label_tren}** • {label_macd} • {label_bb} • {label_vol}."
    if uptrend and macd_hist > 0 and rsi < 70:
        return f"🟢 Struktur Teknikal Sehat: {ringkasan}", "success"
    elif downtrend and macd_hist < 0 and rsi > 30:
        return f"🔴 Struktur Teknikal Lemah: {ringkasan}", "warning"
    elif rsi >= 72 or bb_pos > 0.95:
        return f"⚠️ Area Jenuh Beli (Overbought): {ringkasan} Rawan koreksi jangka pendek.", "warning"
    elif rsi <= 28 or bb_pos < 0.05:
        return f"💎 Area Jenuh Jual (Oversold): {ringkasan} Berpotensi memantul.", "success"
    return f"⚖️ Sinyal Teknikal Campuran: {ringkasan}", "info"

def buat_kesimpulan_5_pilar(
    rasio_akun,
    rasio_volume,
    oi_chg,
    ob_imb,
    teknikal,
    funding_rate,
    data_global,
    data_onchain,
    period="1D",
    skor_berita_koin=0,
):
    skor_makro = data_global["skor_makro"]

    s_vol = max(-0.70, min(0.70, (rasio_volume - 1.0) * 1.7))
    s_kontra = max(-0.45, min(0.45, (1.05 - rasio_akun) * 0.40))
    bonus_jebakan = -0.35 if (rasio_akun > 1.8 and rasio_volume < 0.92) else (0.35 if (rasio_akun < 0.72 and rasio_volume > 1.12) else 0.0)
    arah_vol = 1.0 if rasio_volume >= 1.0 else -1.0
    s_oi = max(-0.30, min(0.30, (oi_chg / 5.0) * arah_vol))
    s_ob = max(-0.25, min(0.25, ob_imb * 0.6))
    s_fund = max(-0.30, min(0.30, (-funding_rate) * 10.0)) if funding_rate is not None else 0.0
    skor_derivatif = max(-1.0, min(1.0, s_vol + s_kontra + bonus_jebakan + s_oi + s_ob + s_fund))

    skor_onchain = data_onchain.get("skor_onchain", 0.0)

    s_koin = max(-1.0, min(1.0, skor_berita_koin / 2.0))
    skor_sentimen = (data_global["skor_sentimen"] * 0.65) + (s_koin * 0.35) if skor_berita_koin != 0 else data_global["skor_sentimen"]

    price = teknikal["close_ref"]
    rsi = teknikal["rsi"]
    ema20 = teknikal["ema20"]
    ema50 = teknikal["ema50"]
    macd_hist = teknikal["macd_hist"]
    bb_pos = teknikal["bb_pos"]

    uptrend = price > ema20 and ema20 > ema50
    downtrend = price < ema20 and ema20 < ema50
    skor_ema = 0.55 if uptrend else (-0.55 if downtrend else ((price - ema20) / ema20 * 10 if ema20 > 0 else 0.0))
    skor_ema = max(-0.85, min(0.85, skor_ema))

    skor_macd = 0.35 if macd_hist > 0 else -0.35
    if rsi <= 30 or bb_pos < 0.10:
        skor_rsi_bb = 0.60
    elif rsi >= 70 or bb_pos > 0.90:
        skor_rsi_bb = -0.60
    else:
        skor_rsi_bb = ((rsi - 50.0) / 25.0) * 0.40

    skor_teknikal = max(-1.0, min(1.0, (skor_ema * 0.45) + (skor_macd * 0.30) + (skor_rsi_bb * 0.25)))

    if period == "1D":
        b_makro, b_lik, b_onchain, b_sent, b_tek = 0.35, 0.25, 0.20, 0.12, 0.08
    elif period == "1H":
        b_makro, b_lik, b_onchain, b_sent, b_tek = 0.25, 0.35, 0.15, 0.12, 0.13
    else:
        b_makro, b_lik, b_onchain, b_sent, b_tek = 0.15, 0.45, 0.10, 0.10, 0.20

    skor_total = (
        (skor_makro * b_makro)
        + (skor_derivatif * b_lik)
        + (skor_onchain * b_onchain)
        + (skor_sentimen * b_sent)
        + (skor_teknikal * b_tek)
    )

    persen_beli = max(0.0, min(100.0, ((skor_total + 1.0) / 2.0) * 100.0))
    persen_jual = 100.0 - persen_beli

    rincian_pilar = {
        "makro": (skor_makro, b_makro * 100),
        "likuiditas": (skor_derivatif, b_lik * 100),
        "onchain": (skor_onchain, b_onchain * 100),
        "sentimen": (skor_sentimen, b_sent * 100),
        "teknikal": (skor_teknikal, b_tek * 100),
    }

    if persen_beli >= 65:
        return (
            "Beli",
            f"{persen_beli:.0f}%",
            "🟢 KESIMPULAN 5 PILAR: PELUANG BELI SPOT KUAT (≥ 65%)",
            f"Konsensus kuat dari Makro, Likuiditas Derivatif, On-Chain, Sentimen, dan Teknikal pada **{period}** mengarah naik (**{persen_beli:.1f}%**).",
            persen_beli,
            persen_jual,
            "success",
            rincian_pilar,
        )
    elif persen_beli >= 62:
        return (
            "Tahan",
            f"{persen_beli:.0f}%",
            "⚡ PERINGATAN DINI: SIAP ENTRY SPOT (62%–64%)",
            f"Arus beli mulai menguat (**{persen_beli:.1f}%**). Siapkan limit order Spot di area support atau masuk bertahap (cicil) sambil menunggu konfirmasi penuh ≥ 65%.",
            persen_beli,
            persen_jual,
            "info",
            rincian_pilar,
        )
    elif persen_jual >= 65:
        return (
            "Jual",
            f"{persen_jual:.0f}%",
            "🔴 KESIMPULAN 5 PILAR: TEKANAN TURUN KUAT (FULL CASH)",
            f"Tekanan turun terkonfirmasi pada timeframe **{period}** (**{persen_jual:.1f}%**). Hindari beli Spot dan amankan posisi dalam bentuk cash.",
            persen_beli,
            persen_jual,
            "error",
            rincian_pilar,
        )
    return (
        "Tahan",
        f"{max(persen_beli, persen_jual):.0f}%",
        "🟡 KESIMPULAN 5 PILAR: TAHAN / WAIT & SEE (< 62%)",
        f"Skor gabungan 5 pilar pada **{period}** masih netral atau berisiko fakeout. Pertahankan cash dan tunggu momentum terkonfirmasi.",
        persen_beli,
        persen_jual,
        "warning",
        rincian_pilar,
    )







# ==========================================
# BAGIAN 6 dari 9: CACHING, MTF & GAYA CSS UI
# ==========================================
@st.cache_data(ttl=25, show_spinner=False)
def _cached_data_5m(kode):
    ls, _ = get_okx_long_short(kode, "5m")
    vol, w_l, w_s, _ = get_okx_whale_volume(kode, "5m")
    _, oi_chg, _ = get_okx_open_interest(kode, "5m")
    tek, _ = get_okx_teknikal(kode, "5m")
    return ls, vol, w_l, w_s, oi_chg, tek

@st.cache_data(ttl=300, show_spinner=False)
def _cached_data_1h(kode):
    ls, _ = get_okx_long_short(kode, "1H")
    vol, w_l, w_s, _ = get_okx_whale_volume(kode, "1H")
    _, oi_chg, _ = get_okx_open_interest(kode, "1H")
    tek, _ = get_okx_teknikal(kode, "1H")
    return ls, vol, w_l, w_s, oi_chg, tek

@st.cache_data(ttl=900, show_spinner=False)
def _cached_data_1d(kode):
    ls, _ = get_okx_long_short(kode, "1D")
    vol, w_l, w_s, _ = get_okx_whale_volume(kode, "1D")
    _, oi_chg, _ = get_okx_open_interest(kode, "1D")
    tek, _ = get_okx_teknikal(kode, "1D")
    return ls, vol, w_l, w_s, oi_chg, tek

@st.cache_data(ttl=25, show_spinner=False)
def _cached_fund_dan_ob(kode):
    fund, _ = get_okx_funding_rate(kode)
    ob_imb = get_okx_orderbook_imbalance(kode)
    return fund, ob_imb

def muat_data_koin_mtf(kode):
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_fob = pool.submit(_cached_fund_dan_ob, kode)
        f_5m = pool.submit(_cached_data_5m, kode)
        f_1h = pool.submit(_cached_data_1h, kode)
        f_1d = pool.submit(_cached_data_1d, kode)

        fund, ob_imb = f_fob.result()
        ls5, v5, wl5, ws5, oi5, t5 = f_5m.result()
        ls1h, v1h, wl1h, ws1h, oi1h, t1h = f_1h.result()
        ls1d, v1d, wl1d, ws1d, oi1d, t1d = f_1d.result()

    return {
        "5m": {"rasio_akun": ls5, "rasio_volume": v5, "whale_long": wl5, "whale_short": ws5, "oi_chg": oi5, "ob_imb": ob_imb, "funding_rate": fund, "teknikal": t5},
        "1H": {"rasio_akun": ls1h, "rasio_volume": v1h, "whale_long": wl1h, "whale_short": ws1h, "oi_chg": oi1h, "ob_imb": ob_imb, "funding_rate": fund, "teknikal": t1h},
        "1D": {"rasio_akun": ls1d, "rasio_volume": v1d, "whale_long": wl1d, "whale_short": ws1d, "oi_chg": oi1d, "ob_imb": ob_imb, "funding_rate": fund, "teknikal": t1d},
    }

def evaluasi_konfluensi_mtf(s_1d, s_1h, s_5m):
    if s_1d == "Beli" and s_1h == "Beli" and s_5m == "Beli":
        return "🔥 KOMPAK BELI (1D + 1H + 5m Selaras Naik)", "#16a34a"
    elif s_1d == "Jual" and s_1h == "Jual" and s_5m == "Jual":
        return "🔥 KOMPAK JUAL (1D + 1H + 5m Selaras Turun)", "#ef4444"
    elif s_1d == "Beli" and s_1h == "Beli" and s_5m != "Beli":
        return "⏳ SIAP BELI — Tunggu 5m Hijau (1D & 1H Sudah Beli)", "#22c55e"
    elif s_1d == "Jual" and s_1h == "Jual" and s_5m != "Jual":
        return "⏳ SIAP JUAL — Tunggu 5m Merah (1D & 1H Sudah Jual)", "#f87171"
    elif s_1d == "Beli" and s_1h == "Jual":
        return "🔄 KOREKSI SEMENTARA (Tren 1D Naik, 1H Sedang Turun)", "#f59e0b"
    elif s_1d == "Jual" and s_1h == "Beli":
        return "🔄 REBOUND SEMENTARA (Tren 1D Turun, 1H Sedang Naik)", "#f59e0b"
    return "⚖️ BELUM SELARAS — Tunggu Konfirmasi Tren Utama", "#9ca3af"

if "halaman" not in st.session_state:
    st.session_state["halaman"] = "utama"
if "koin_terpilih" not in st.session_state:
    st.session_state["koin_terpilih"] = "BTC"
if "timeframe" not in st.session_state:
    st.session_state["timeframe"] = "1D"

st.markdown(
    """
    <style>
    .block-container { padding-top: 1.5rem; padding-bottom: 2rem; max-width: 1120px; }
    [data-testid="stMetricValue"] { font-size: 1.35rem !important; }
    [data-testid="stMetricLabel"] { font-size: 0.85rem !important; }
    div.stButton > button[kind="primary"] {
        background-color: #10893E; border-color: #10893E; color: white;
        width: 100%; border-radius: 8px; font-weight: 600; padding: 0.45rem 0.75rem; margin-top: 6px;
    }
    div.stButton > button[kind="primary"]:hover { background-color: #0b6b2f; border-color: #0b6b2f; }
    .coin-card { display: flex; justify-content: space-between; align-items: center; padding: 4px 2px 6px 2px; }
    .coin-name { font-size: 1.05rem; font-weight: 700; margin: 0; }
    .coin-price { font-size: 0.92rem; opacity: 0.85; }
    .mtf-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 6px 0; }
    .mtf-box { border-radius: 8px; padding: 6px 8px; text-align: center; font-size: 0.82rem; }
    .mtf-label { font-size: 0.74rem; opacity: 0.75; margin-bottom: 2px; }
    .badge-beli { background-color: rgba(16, 137, 62, 0.16); color: #16a34a; border: 1px solid rgba(22, 163, 74, 0.4); font-weight: 700; }
    .badge-jual { background-color: rgba(220, 38, 38, 0.16); color: #ef4444; border: 1px solid rgba(239, 68, 68, 0.4); font-weight: 700; }
    .badge-tahan { background-color: rgba(217, 119, 6, 0.16); color: #f59e0b; border: 1px solid rgba(245, 158, 11, 0.4); font-weight: 700; }
    .konfluensi-bar { font-size: 0.8rem; font-weight: 600; padding: 5px 8px; border-radius: 6px; background-color: rgba(128, 128, 128, 0.08); margin-bottom: 4px; }
    </style>
    """,
    unsafe_allow_html=True,
)






# ==========================================
# BAGIAN 7 dari 8: HALAMAN UTAMA DASHBOARD
# ==========================================
if st.session_state["halaman"] == "utama":
    st.markdown("<h3 style='text-align: center; margin-bottom: 0.2rem;'>📊 PREFERENSI SINYAL 5 PILAR PRO</h3>", unsafe_allow_html=True)
    st.markdown("<p style='text-align: center; font-size: 0.85rem; opacity: 0.75; margin-bottom: 1rem;'>Makro (35%) • Likuiditas (25%) • On-Chain (20%) • Sentimen (12%) • Teknikal (8%)</p>", unsafe_allow_html=True)

    if st.button("🔄 Refresh Semua Data", use_container_width=True):
        _cached_data_5m.clear()
        _cached_data_1h.clear()
        _cached_data_1d.clear()
        _cached_fund_dan_ob.clear()
        _raw_all_prices.clear()
        get_makro_dan_sentimen.clear()
        get_onchain_dan_tokenomics.clear()
        st.rerun()

    with ThreadPoolExecutor(max_workers=4) as pool_top:
        f_p = pool_top.submit(_raw_all_prices)
        f_i = pool_top.submit(_raw_usd_to_idr)
        f_g = pool_top.submit(get_makro_dan_sentimen)
        f_o = pool_top.submit(get_onchain_dan_tokenomics)
        all_prices = f_p.result()
        kurs_idr, sumber_kurs = f_i.result()
        data_global = f_g.result()
        data_onchain_all = f_o.result()

    with st.container(border=True):
        st.markdown("**🌐 Pilar 1 & 4: Makroekonomi Global & Psikologi Pasar**")
        g1, g2, g3, g4 = st.columns(4)

        if data_global["dxy_val"] is not None:
            dxy_c = data_global["dxy_chg"]
            g1.metric("Dolar (DXY)", f"{data_global['dxy_val']:.2f}", f"{dxy_c:+.2f}%", delta_color="inverse")
        else:
            g1.metric("Dolar (DXY)", "-")

        if data_global["us10y_val"] is not None:
            y_c = data_global["us10y_chg"]
            g2.metric("Yield US 10Y", f"{data_global['us10y_val']:.2f}%", f"{y_c:+.2f}%", delta_color="inverse")
        else:
            g2.metric("Yield US 10Y", "-")

        if data_global["spx_val"] is not None:
            s_c = data_global["spx_chg"]
            g3.metric("S&P 500 (Institusi)", f"{data_global['spx_val']:,.0f}", f"{s_c:+.2f}%")
        else:
            g3.metric("S&P 500", "-")

        if data_global["fng_val"] is not None:
            g4.metric("Fear & Greed", f"{data_global['fng_val']}/100", data_global["fng_class"])
        else:
            g4.metric("Fear & Greed", "-")

    slot_koin = {kode: st.empty() for kode, _ in DAFTAR_KOIN}
    for kode, nama in DAFTAR_KOIN:
        with slot_koin[kode].container(border=True):
            st.caption(f"⏳ Memuat analisis 5 pilar {nama} ({kode})...")

    def _render_kartu(kode, nama, data_mtf):
        harga = all_prices.get(kode)
        _, skor_b_koin = analisis_berita_spesifik_koin(kode, data_global["judul_berita"])
        onchain_koin = data_onchain_all.get(kode, {})

        ringkasan = {}
        html_grid = '<div class="mtf-grid">'
        for tf, label_tf in (("5m", "5m (Scalp)"), ("1H", "1H (Intraday)"), ("1D", "1D (Pilar Utama)")):
            d_tf = data_mtf.get(tf, {})
            rasio_akun = d_tf.get("rasio_akun")
            rasio_volume = d_tf.get("rasio_volume")
            teknikal = d_tf.get("teknikal")

            if rasio_akun is not None and rasio_volume is not None and teknikal is not None:
                if not harga:
                    harga = teknikal["price"]
                sinyal_singkat, persen_str, _, _, _, _, _, _ = buat_kesimpulan_5_pilar(
                    rasio_akun=rasio_akun,
                    rasio_volume=rasio_volume,
                    oi_chg=d_tf.get("oi_chg", 0.0),
                    ob_imb=d_tf.get("ob_imb", 0.0),
                    teknikal=teknikal,
                    funding_rate=d_tf.get("funding_rate"),
                    data_global=data_global,
                    data_onchain=onchain_koin,
                    period=tf,
                    skor_berita_koin=skor_b_koin,
                )
                ringkasan[tf] = sinyal_singkat
                if sinyal_singkat == "Beli":
                    kelas_badge, ikon = "badge-beli", "🟢"
                elif sinyal_singkat == "Jual":
                    kelas_badge, ikon = "badge-jual", "🔴"
                else:
                    kelas_badge, ikon = "badge-tahan", "🟡"
                isi_box = f"{ikon} {sinyal_singkat} • {persen_str}"
            else:
                ringkasan[tf] = "Gagal"
                kelas_badge = "badge-tahan"
                isi_box = "Gagal"

            html_grid += f'<div class="mtf-box {kelas_badge}"><div class="mtf-label">{label_tf}</div><div>{isi_box}</div></div>'
        html_grid += "</div>"

        with slot_koin[kode].container(border=True):
            teks_harga = format_harga_koin(kode, harga, kurs_idr) if harga else "-"
            st.markdown(
                f'<div class="coin-card">'
                f'<div class="coin-name">{nama} <span style="font-size:0.8rem; opacity:0.6;">({kode})</span></div>'
                f'<div class="coin-price">{teks_harga}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            st.markdown(html_grid, unsafe_allow_html=True)

            teks_konf, warna_konf = evaluasi_konfluensi_mtf(
                ringkasan.get("1D"), ringkasan.get("1H"), ringkasan.get("5m")
            )
            st.markdown(
                f'<div class="konfluensi-bar" style="color: {warna_konf};">{teks_konf}</div>',
                unsafe_allow_html=True,
            )

            if st.button(f"Lihat Rincian 5 Pilar {nama}", key=f"btn_{kode}", type="primary"):
                st.session_state["koin_terpilih"] = kode
                st.session_state["halaman"] = "detail"
                st.rerun()

    with ThreadPoolExecutor(max_workers=2) as pool_k:
        fut_map = {pool_k.submit(muat_data_koin_mtf, kode): (kode, nama) for kode, nama in DAFTAR_KOIN}
        for fut in as_completed(fut_map):
            kode, nama = fut_map[fut]
            _render_kartu(kode, nama, fut.result())

    if kurs_idr is not None:
        st.caption(f"💱 Kurs aktif: 1 USD = Rp {kurs_idr:,.0f} (via {sumber_kurs})")





# ==========================================
# BAGIAN 8 dari 9: DETAIL KESIMPULAN, RISK ATR & BACKTEST
# ==========================================
else:
    col_back, col_tf_det = st.columns((1.2, 1.8), vertical_alignment="bottom")
    with col_back:
        if st.button("⬅️ Kembali", use_container_width=True):
            st.session_state["halaman"] = "utama"
            st.rerun()

    with col_tf_det:
        tf_options = ("5m", "1H", "1D")
        idx_tf = tf_options.index(st.session_state["timeframe"]) if st.session_state["timeframe"] in tf_options else 2
        period = st.selectbox("⏱️ Time Frame Analisis", tf_options, index=idx_tf, key="tf_detail")
        st.session_state["timeframe"] = period

    kode_aktif = st.session_state["koin_terpilih"]
    nama_aktif = dict(DAFTAR_KOIN).get(kode_aktif, kode_aktif)

    st.markdown(f"### 📊 Analisis 5 Pilar Pro: {nama_aktif} ({kode_aktif})")

    data_mtf_aktif = muat_data_koin_mtf(kode_aktif)
    data_k = data_mtf_aktif.get(period, {})
    kurs_idr, sumber_kurs = _raw_usd_to_idr()
    data_global = get_makro_dan_sentimen()
    data_onchain_all = get_onchain_dan_tokenomics()
    onchain_aktif = data_onchain_all.get(kode_aktif, {})

    rasio_akun = data_k.get("rasio_akun")
    rasio_volume = data_k.get("rasio_volume")
    whale_long = data_k.get("whale_long")
    whale_short = data_k.get("whale_short")
    oi_chg = data_k.get("oi_chg", 0.0)
    ob_imb = data_k.get("ob_imb", 0.0)
    funding_rate = data_k.get("funding_rate")
    teknikal = data_k.get("teknikal")

    if rasio_akun is not None and rasio_volume is not None and teknikal is not None:
        harga = teknikal["price"]
        berita_koin, skor_b_koin = analisis_berita_spesifik_koin(kode_aktif, data_global["judul_berita"])
        teks_harga = format_harga_koin(kode_aktif, harga, kurs_idr)

        with st.container(border=True):
            st.metric(label=f"Harga {kode_aktif} Saat Ini", value=teks_harga)

        st.subheader("🎯 Kesimpulan Terbobot 5 Pilar")
        sinyal_utama, _, rek_judul, rek_ket, p_beli, p_jual, rek_warna, rincian = buat_kesimpulan_5_pilar(
            rasio_akun=rasio_akun,
            rasio_volume=rasio_volume,
            oi_chg=oi_chg,
            ob_imb=ob_imb,
            teknikal=teknikal,
            funding_rate=funding_rate,
            data_global=data_global,
            data_onchain=onchain_aktif,
            period=period,
            skor_berita_koin=skor_b_koin,
        )
        getattr(st, rek_warna)(f"**{rek_judul}**\n\n{rek_ket}")

        with st.container(border=True):
            k1, k2 = st.columns(2)
            k1.metric("Probabilitas Naik (Beli Spot)", f"{p_beli:.1f}%")
            k2.metric("Probabilitas Turun (Tekanan Jual)", f"{p_jual:.1f}%")

        st.caption(f"**Kontribusi Skor per Pilar pada Timeframe {period}:**")
        label_pilar = [
            ("1. Makro", "makro"),
            ("2. Likuiditas", "likuiditas"),
            ("3. On-Chain", "onchain"),
            ("4. Sentimen", "sentimen"),
            ("5. Teknikal", "teknikal"),
        ]
        baris_p1 = st.columns(3)
        baris_p2 = st.columns(2)
        for idx_p, (judul_p, key_p) in enumerate(label_pilar):
            skor_p, bobot_p = rincian[key_p]
            ikon_p = "🟢" if skor_p > 0.1 else ("🔴" if skor_p < -0.1 else "🟡")
            target_col = baris_p1[idx_p] if idx_p < 3 else baris_p2[idx_p - 3]
            target_col.metric(f"{judul_p} ({bobot_p:.0f}%)", f"{ikon_p} {skor_p:+.2f}")

        st.subheader("🛡️ Kalkulator Manajemen Risiko Otomatis — Mode SPOT (Berbasis ATR 14)")
        risk_data = hitung_manajemen_risiko_atr(harga, teknikal.get("atr14", 0.0), sinyal_utama)
        if risk_data:
            with st.container(border=True):
                if sinyal_utama == "Beli":
                    st.markdown("**Skenario Posisi: SPOT (Beli / Akumulasi)** — *Momentum mendukung entry beli.*")
                elif sinyal_utama == "Jual":
                    st.markdown("**Skenario Posisi: SPOT (Simulasi Batas Risiko)** — ⚠️ *Sinyal pasar sedang Turun, sebaiknya tahan cash dan tunggu konfirmasi hijau sebelum entry Spot.*")
                else:
                    st.markdown("**Skenario Posisi: SPOT (Simulasi Rencana Entry)** — *Sinyal masih Tahan/Netral, gunakan level ini sebagai acuan jika mulai cicil beli.*")

                r1, r2 = st.columns(2)
                r1.metric("Harga Entry Spot", format_harga_koin(kode_aktif, risk_data["entry"], kurs_idr))
                r2.metric(
                    "Batas Cut Loss (1.5x ATR)",
                    format_harga_koin(kode_aktif, risk_data["sl"], kurs_idr),
                    f"-{risk_data['risiko_pct']:.2f}%",
                    delta_color="inverse",
                )

                r3, r4 = st.columns(2)
                r3.metric(
                    "Target Profit 1 (2.0x ATR)",
                    format_harga_koin(kode_aktif, risk_data["tp1"], kurs_idr),
                    f"+{risk_data['reward1_pct']:.2f}%",
                )
                r4.metric(
                    "Target Profit 2 (3.5x ATR)",
                    format_harga_koin(kode_aktif, risk_data["tp2"], kurs_idr),
                    f"+{risk_data['reward2_pct']:.2f}%",
                )
                st.caption("Level Cut Loss & Target Profit khusus posisi Spot (beli di bawah, jual di atas) menyesuaikan volatilitas asli pasar (ATR 14).")

        st.subheader(f"📈 Uji Historis / Backtest Spot ({period} — 70 Candle Terakhir)")
        bt = teknikal.get("backtest", {})
        with st.container(border=True):
            b1, b2, b3, b4 = st.columns(4)
            b1.metric("Total Sinyal Beli", f"{bt.get('total_trades', 0)}x")
            b2.metric("Win Rate Spot", f"{bt.get('win_rate', 0.0):.1f}%")
            b3.metric("Menang / Kalah", f"{bt.get('wins', 0)}W / {bt.get('losses', 0)}L")
            net_pnl = bt.get("net_pnl_pct", 0.0)
            b4.metric("Estimasi Net PnL", f"{net_pnl:+.2f}%", delta_color="normal")
            st.caption("Simulasi khusus Beli Spot berdasarkan tren naik EMA 20/50 + MACD dengan target TP 2.2x ATR dan batas Cut Loss 1.5x ATR.")







               # ==========================================
        # BAGIAN 9 dari 9: RINCIAN INDIKATOR PER PILAR
        # ==========================================
        st.subheader("🔍 Rincian Indikator per Pilar")

        # PILAR 1
        with st.container(border=True):
            st.markdown(f"**1. Makroekonomi & Likuiditas Institusi (Bobot {rincian['makro'][1]:.0f}%)**")
            m1, m2, m3 = st.columns(3)
            m1.metric("Indeks Dolar (DXY)", f"{data_global['dxy_val']:.2f}" if data_global["dxy_val"] else "-", f"{data_global['dxy_chg']:+.2f}%", delta_color="inverse")
            m2.metric("Yield Obligasi US10Y", f"{data_global['us10y_val']:.2f}%" if data_global["us10y_val"] else "-", f"{data_global['us10y_chg']:+.2f}%", delta_color="inverse")
            m3.metric("S&P 500 (Risk Appetite)", f"{data_global['spx_val']:,.0f}" if data_global["spx_val"] else "-", f"{data_global['spx_chg']:+.2f}%")
            st.info("DXY dan Yield US10Y yang melemah mendorong likuiditas institusi masuk ke aset berisiko seperti kripto.")

        # PILAR 2
        with st.container(border=True):
            st.markdown(f"**2. Likuiditas & Pasar Derivatif (Bobot {rincian['likuiditas'][1]:.0f}%)**")
            d1, d2 = st.columns(2)
            d1.metric("Rasio Akun L/S", f"{rasio_akun:.2f}")
            d2.metric("Taker Beli/Jual", f"{rasio_volume:.2f}", f"Beli {whale_long:.0f}%")

            d3, d4 = st.columns(2)
            d3.metric("Perubahan OI", f"{oi_chg:+.2f}%")
            d4.metric("Funding Rate", f"{funding_rate:+.4f}%" if funding_rate is not None else "-")
            pesan_lik, warna_lik = cek_likuiditas_derivatif(rasio_akun, rasio_volume, oi_chg, ob_imb, funding_rate)
            getattr(st, warna_lik)(pesan_lik)

        # PILAR 3
        with st.container(border=True):
            st.markdown(f"**3. Data On-Chain & Tokenomics (Bobot {rincian['onchain'][1]:.0f}%)**")
            o1, o2, o3 = st.columns(3)
            tvl_v = onchain_aktif.get("tvl", 0.0)
            tvl_str = f"$ {tvl_v / 1e9:.2f} Miliar" if tvl_v >= 1e9 else (f"$ {tvl_v / 1e6:.1f} Juta" if tvl_v > 0 else "N/A (Non-DeFi)")
            o1.metric("TVL Ekosistem (DeFiLlama)", tvl_str)
            o2.metric("Suplai Beredar (Anti-Unlock)", f"{onchain_aktif.get('rasio_suplai_pct', 0):.1f}%")
            o3.metric("Perputaran Vol/MCap 24j", f"{onchain_aktif.get('turnover_pct', 0):.2f}%")
            st.info("Rasio suplai beredar mendekati 100% menandakan minim risiko tekanan jual akibat jadwal token unlock.")

        # PILAR 4
        with st.container(border=True):
            st.markdown(f"**4. Sentimen Pasar & Narasi Berita (Bobot {rincian['sentimen'][1]:.0f}%)**")
            s1, s2, s3 = st.columns(3)
            s1.metric("Fear & Greed Index", f"{data_global['fng_val']}/100" if data_global["fng_val"] else "-", data_global["fng_class"])
            s2.metric("Sentimen Berita Global", f"{data_global['skor_berita']:+d} Poin", data_global["label_berita"])
            s3.metric(f"Berita Khusus {kode_aktif}", f"{len(berita_koin)} Artikel", f"{skor_b_koin:+d} Poin")

            if berita_koin:
                with st.expander(f"🎯 Lihat Berita Khusus {nama_aktif}"):
                    for j in berita_koin:
                        st.markdown(f"- {j}")
            if data_global["judul_berita"]:
                with st.expander(f"📰 Lihat 5 Berita Kripto Global Terbaru ({data_global['sumber_berita']})"):
                    for j in data_global["judul_berita"][:5]:
                        st.markdown(f"- {j}")

        # PILAR 5
        with st.container(border=True):
            st.markdown(f"**5. Indikator Teknikal Lengkap (Bobot {rincian['teknikal'][1]:.0f}%)**")
            t1, t2 = st.columns(2)
            t1.metric("RSI (14)", f"{teknikal['rsi']:.2f}", "Naik" if teknikal["rsi_naik"] else "Turun")
            t2.metric("MACD Histogram", f"{teknikal['macd_hist']:+.4f}")

            t3, t4 = st.columns(2)
            t3.metric("Posisi Bollinger", f"{teknikal['bb_pos']*100:.0f}%")
            t4.metric("Lonjakan Volume", f"{teknikal['vol_spike']:.2f}x")
            pesan_tek, warna_tek = cek_tren_dan_teknikal_lengkap(teknikal)
            getattr(st, warna_tek)(pesan_tek)
    else:
        st.error("Gagal mengambil data lengkap dari API OKX. Silakan klik Refresh.")

