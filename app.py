from concurrent.futures import ThreadPoolExecutor, as_completed
from operator import itemgetter
import re
import threading
import time
import xml.etree.ElementTree as ET
import requests
import urllib3
import streamlit as st

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

st.set_page_config(page_title="Preferensi Sinyal Kehidupan", layout="wide")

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
    adapter = requests.adapters.HTTPAdapter(pool_connections=12, pool_maxsize=24, max_retries=0)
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
            tunggu = 0.12 - (sekarang - _LAST_OKX_CALL)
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

def _hitung_ema(data, periode):
    if len(data) < periode:
        return sum(data) / len(data)
    k = 2 / (periode + 1)
    ema = sum(data[:periode]) / periode
    for harga in data[periode:]:
        ema = (harga * k) + (ema * (1 - k))
    return ema

def get_okx_teknikal(coin, period, length=14):
    inst_id = f"{coin}-USDT-SWAP"
    res, err = fetch_okx("/api/v5/market/candles", {"instId": inst_id, "bar": period, "limit": 100})
    if err or not res:
        return None, err
    raw_data = res.get("data", [])
    if res.get("code") != "0" or len(raw_data) <= 52:
        return None, f"Data candle tidak cukup: {res}"

    if period in ("1H", "1D"):
        candles = list(reversed(raw_data[1:]))
    else:
        candles = list(reversed(raw_data))

    closes = [float(c[4]) for c in candles]
    current_price = float(raw_data[0][4])

    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, len(closes))]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, len(closes))]

    avg_gain = sum(gains[:length]) / length
    avg_loss = sum(losses[:length]) / length
    prev_rsi = 50.0

    for i in range(length, len(gains)):
        if i == len(gains) - 1:
            prev_rsi = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + (avg_gain / avg_loss)))
        avg_gain = (avg_gain * (length - 1) + gains[i]) / length
        avg_loss = (avg_loss * (length - 1) + losses[i]) / length

    rsi = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + (avg_gain / avg_loss)))
    rsi_naik = rsi > prev_rsi

    ema20 = _hitung_ema(closes, 20)
    ema50 = _hitung_ema(closes, 50)

    return {
        "price": current_price,
        "close_ref": closes[-1],
        "rsi": rsi,
        "rsi_naik": rsi_naik,
        "ema20": ema20,
        "ema50": ema50,
    }, None






KATA_BULLISH = (
    "surge", "soar", "rally", "bull", "bullish", "inflow", "inflows", "adopt", "adoption",
    "approve", "approved", "ath", "gain", "gains", "accumulate", "accumulation", "rate cut",
    "rise", "rises", "jump", "jumps", "rebound", "recovery", "etf", "boost", "breakout"
)
KATA_BEARISH = (
    "crash", "plunge", "drop", "drops", "bear", "bearish", "outflow", "outflows", "hack", "hacked",
    "exploit", "lawsuit", "ban", "banned", "dump", "liquidation", "liquidations", "inflation",
    "hawkish", "fall", "falls", "slump", "sell-off", "selloff", "decline", "warning", "sec sues"
)

RE_BULLISH = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in KATA_BULLISH) + r")\b", re.IGNORECASE)
RE_BEARISH = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in KATA_BEARISH) + r")\b", re.IGNORECASE)

def _skor_teks_berita(teks):
    return len(RE_BULLISH.findall(teks)) - len(RE_BEARISH.findall(teks))

@st.cache_data(ttl=300, show_spinner=False)
def get_sentimen_global():
    def _ambil_fng():
        for path_fng in ("/fng/?limit=1", "/fng/"):
            try:
                r = SESSION.get(PROTO + "api." + "alternative.me" + path_fng, timeout=4, verify=False)
                if r.status_code == 200:
                    data_list = r.json().get("data", [])
                    if data_list:
                        item = data_list[0]
                        return int(item.get("value", 50)), item.get("value_classification", "Neutral")
            except Exception:
                continue
        try:
            r = SESSION.get(PROTO + "alternative." + "me/crypto/fear-and-greed-index/", timeout=4, verify=False)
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
            ("Cointelegraph", "cointelegraph." + "com", "/rss"),
            ("CoinDesk", "www." + "coindesk.com", "/arc/outboundfeeds/rss/"),
            ("Decrypt", "decrypt." + "co", "/feed"),
        )
        skor_mentah = 0
        judul_list = []
        sumber_aktif = ""
        for nama_rss, host_rss, path_rss in sumber_rss:
            try:
                r = SESSION.get(PROTO + host_rss + path_rss, timeout=4, verify=False)
                if r.status_code == 200 and len(r.content) > 200:
                    root = ET.fromstring(r.content)
                    items = root.findall(".//item")[:20]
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

    def _ambil_dxy():
        sumber_dxy = (
            ("query1.finance." + "yahoo.com", "/v8/finance/chart/DX-Y.NYB?interval=1d&range=5d"),
            ("query2.finance." + "yahoo.com", "/v8/finance/chart/DX-Y.NYB?interval=1d&range=5d"),
            ("query1.finance." + "yahoo.com", "/v8/finance/chart/UUP?interval=1d&range=5d"),
        )
        for host_dxy, path_dxy in sumber_dxy:
            try:
                r = SESSION.get(PROTO + host_dxy + path_dxy, timeout=4, verify=False)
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

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_fng = pool.submit(_ambil_fng)
        f_rss = pool.submit(_ambil_rss)
        f_dxy = pool.submit(_ambil_dxy)
        fng_val, fng_class = f_fng.result()
        skor_berita_mentah, judul_berita, sumber_berita_aktif = f_rss.result()
        dxy_val, dxy_chg = f_dxy.result()

    label_berita = "Bullish" if skor_berita_mentah >= 2 else ("Bearish" if skor_berita_mentah <= -2 else "Netral")
    label_dxy = "Bullish Kripto" if dxy_chg <= -0.25 else ("Bearish Kripto" if dxy_chg >= 0.25 else "Netral")

    s_fng = 0.0
    if fng_val is not None:
        s_fng = max(-0.85, min(0.85, (50.0 - fng_val) / 60.0))

    s_news = max(-1.0, min(1.0, skor_berita_mentah / 5.0))
    s_dxy = max(-0.8, min(0.8, -dxy_chg * 1.2))
    skor_global_gabungan = (s_fng * 0.40) + (s_news * 0.30) + (s_dxy * 0.30)

    return {
        "skor_global": skor_global_gabungan,
        "fng_val": fng_val,
        "fng_class": fng_class,
        "skor_berita": skor_berita_mentah,
        "label_berita": label_berita,
        "sumber_berita": sumber_berita_aktif,
        "judul_berita": judul_berita,
        "dxy_val": dxy_val,
        "dxy_chg": dxy_chg,
        "label_dxy": label_dxy,
    }

def analisis_berita_spesifik_koin(kode, daftar_judul):
    keywords = ALIAS_BERITA_KOIN.get(kode, (kode.lower(),))
    pola_koin = re.compile(r"\b(?:" + "|".join(re.escape(k) for k in keywords) + r")\b", re.IGNORECASE)
    berita_terkait = [j for j in daftar_judul if pola_koin.search(j)]
    skor_koin = sum(_skor_teks_berita(j) for j in berita_terkait)
    return berita_terkait, skor_koin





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

def cek_long_short(rasio):
    if rasio >= 2.20:
        return "⚠️ Ritel Terlalu Ramai Long (Waspada Long Squeeze) — Posisi beli ritel terlalu padat, rawan dibanting turun.", "error"
    elif 1.35 <= rasio < 2.20:
        return "🟡 Condong Long (Hati-hati Crowded) — Mayoritas akun pasang posisi naik, perhatikan konfirmasi volume.", "info"
    elif 0.85 <= rasio < 1.35:
        return "⚖️ Posisi Akun Seimbang — Pembeli dan penjual relatif berimbang.", "info"
    elif 0.55 <= rasio < 0.85:
        return "🟢 Mayoritas Akun Short (Potensi Bahan Bakar Naik) — Banyak posisi jual terbuka yang bisa terlikuidasi jika harga memantul.", "success"
    return "💎 Ritel Panik Short Ekstrem (Waspada Short Squeeze) — Sangat rawan ditarik naik mendadak.", "success"

def cek_ritel_vs_whale(akun, volume):
    if akun > 1.8 and volume < 0.92:
        return "🚨 DISTRIBUSI / JEBAKAN NAIK (Ritel Long, Taker Jual Dominan)", "Akun ritel ramai-ramai beli, tetapi volume eksekusi market justru didominasi tekanan jual. Waspada koreksi turun (Short).", "error"
    elif akun < 0.72 and volume > 1.12:
        return "💎 AKUMULASI / JEBAKAN TURUN (Ritel Short, Taker Beli Dominan)", "Akun ritel panik jual, tetapi volume eksekusi market agresif menyerap beli. Peluang pantulan naik (Long).", "success"
    elif 0.85 <= akun <= 1.8 and volume > 1.15:
        return "🚀 MOMENTUM NAIK SEHAT (Volume Beli Agresif Mendukung)", "Tekanan beli agresif di market lebih besar dari tekanan jual tanpa kepadatan ritel ekstrem. Fokus cari peluang Beli (Long).", "success"
    elif 0.72 <= akun <= 1.35 and volume < 0.85:
        return "🐻 TEKANAN JUAL KUAT (Volume Jual Agresif Dominan)", "Eksekusi jual agresif menekan pasar secara konsisten. Fokus cari peluang Jual (Short).", "warning"
    return "⚖️ ARUS DANA NETRAL", "Perbandingan posisi akun dan agresivitas volume belum menunjukkan anomali besar. Tunggu konfirmasi lebih kuat.", "info"

def cek_tren_dan_rsi(teknikal):
    price = teknikal["close_ref"]
    rsi = teknikal["rsi"]
    rsi_naik = teknikal["rsi_naik"]
    ema20 = teknikal["ema20"]
    ema50 = teknikal["ema50"]

    uptrend = price > ema20 and ema20 > ema50
    downtrend = price < ema20 and ema20 < ema50
    label_tren = "Uptrend (Harga > EMA20 > EMA50)" if uptrend else ("Downtrend (Harga < EMA20 < EMA50)" if downtrend else "Sideways / Transisi EMA")

    if rsi >= 70:
        if uptrend:
            return f"🔥 Overbought di Tengah Uptrend ({label_tren}) — Momentum masih kuat, tapi jangan kejar beli di pucuk; tunggu koreksi sehat.", "warning"
        return f"🚨 Overbought di Area Lemah ({label_tren}) — Rawan koreksi turun tajam.", "error"
    elif rsi <= 30:
        if not downtrend or rsi_naik:
            return f"❄️ Oversold Mulai Memantul ({label_tren}) — Harga jenuh jual dan RSI mulai berbalik naik, potensi pantulan terbuka.", "success"
        return f"⚠️ Oversold di Downtrend Kuat ({label_tren}) — Jangan buru-buru menangkap pisau jatuh sebelum RSI berbalik naik.", "warning"
    elif uptrend and 50 <= rsi < 70:
        return f"🟢 Tren & Momentum Bullish ({label_tren}) — Struktur harga dan tenaga kenaikan masih sehat.", "success"
    elif downtrend and 30 < rsi <= 50:
        return f"🔴 Tren & Momentum Bearish ({label_tren}) — Struktur harga dan tekanan turun masih mendominasi.", "warning"
    return f"⚖️ Momentum Netral ({label_tren}) — Pasar sedang konsolidasi.", "info"

def cek_funding_rate(rate):
    if rate is None:
        return "⚪ Data Funding Rate tidak tersedia saat ini.", "info"
    if rate > 0.03:
        return f"🔴 Biaya Long Terlalu Mahal ({rate:+.4f}%) — Leverage Long terlalu menumpuk, rawan Long Squeeze.", "warning"
    elif rate < -0.01:
        return f"🟢 Funding Negatif ({rate:+.4f}%) — Posisi Short membayar Long, berpotensi memicu pantulan Short Squeeze.", "success"
    return f"⚖️ Biaya Pendanaan Normal ({rate:+.4f}%) — Leverage pasar futures masih dalam batas wajar.", "info"

def cek_fear_greed(val, kelas):
    if val is None:
        return "⚪ Data indeks ketakutan & keserakahan sedang tidak tersedia.", "info"
    if val <= 25:
        return f"💎 Pasar Ketakutan Ekstrem ({val} - {kelas}) — Secara kontrarian, area ini sering menjadi zona akumulasi.", "success"
    elif val >= 75:
        return f"🚨 Pasar Euforia Ekstrem ({val} - {kelas}) — Pelaku pasar terlalu serakah, waspada koreksi mendadak.", "warning"
    return f"⚖️ Psikologi Pasar Terjaga ({val} - {kelas}) — Sentimen ritel global berada di area moderat.", "info"

def cek_berita_dan_makro(skor_berita, label_berita, dxy_chg, label_dxy, kode="", skor_koin=0, jml_berita_koin=0):
    info_koin = ""
    if kode and jml_berita_koin > 0:
        info_koin = f" | Berita Khusus {kode}: {jml_berita_koin} artikel ({skor_koin:+d} poin)"
    elif kode:
        info_koin = f" | Berita Khusus {kode}: Tidak ada berita spesifik"

    if label_berita == "Bullish" or "Bullish" in label_dxy:
        return f"🟢 Sentimen Eksternal Mendukung (Berita Global: {label_berita} / {skor_berita:+d} poin | DXY: {label_dxy}{info_koin}).", "success"
    elif label_berita == "Bearish" or "Bearish" in label_dxy:
        return f"🔴 Sentimen Eksternal Menekan (Berita Global: {label_berita} / {skor_berita:+d} poin | DXY: {label_dxy}{info_koin}).", "warning"
    return f"⚖️ Sentimen Eksternal Netral (Berita Global: {label_berita} / {skor_berita:+d} poin | DXY: {label_dxy}{info_koin}).", "info"

def buat_kesimpulan(rasio_akun, rasio_volume, teknikal, funding_rate, skor_global, period="5m", skor_berita_koin=0):
    s_vol = max(-0.75, min(0.75, (rasio_volume - 1.0) * 1.8))
    s_kontra = max(-0.55, min(0.55, (1.05 - rasio_akun) * 0.45))

    bonus_jebakan = 0.0
    if rasio_akun > 1.8 and rasio_volume < 0.92:
        bonus_jebakan = -0.35
    elif rasio_akun < 0.72 and rasio_volume > 1.12:
        bonus_jebakan = 0.35

    skor_derivatif = max(-1.0, min(1.0, s_vol + s_kontra + bonus_jebakan))

    price = teknikal["close_ref"]
    rsi = teknikal["rsi"]
    rsi_naik = teknikal["rsi_naik"]
    ema20 = teknikal["ema20"]
    ema50 = teknikal["ema50"]

    uptrend = price > ema20 and ema20 > ema50
    downtrend = price < ema20 and ema20 < ema50
    jarak_ema = ((price - ema20) / ema20) * 100 if ema20 > 0 else 0.0
    skor_tren = max(-0.85, min(0.85, jarak_ema * 0.35))
    if uptrend:
        skor_tren = max(skor_tren, 0.45)
    elif downtrend:
        skor_tren = min(skor_tren, -0.45)

    if rsi <= 30:
        skor_rsi = 0.75 if (rsi_naik or not downtrend) else 0.10
    elif rsi >= 70:
        skor_rsi = -0.75 if (not rsi_naik or not uptrend) else -0.15
    else:
        skor_rsi = ((rsi - 50.0) / 20.0) * 0.50

    skor_teknikal = max(-1.0, min(1.0, (skor_tren * 0.60) + (skor_rsi * 0.40)))

    if funding_rate is None:
        skor_funding = 0.0
    else:
        skor_funding = max(-0.85, min(0.85, (-funding_rate) * 20.0))

    s_koin = max(-1.0, min(1.0, skor_berita_koin / 2.0))
    skor_sentimen_total = (skor_global * 0.70) + (s_koin * 0.30) if skor_berita_koin != 0 else skor_global

    if period == "5m":
        b_deriv, b_tek, b_fund, b_sent = 0.45, 0.40, 0.10, 0.05
    elif period == "1H":
        b_deriv, b_tek, b_fund, b_sent = 0.35, 0.35, 0.15, 0.15
    else:
        b_deriv, b_tek, b_fund, b_sent = 0.25, 0.35, 0.15, 0.25

    skor_total = (
        (skor_derivatif * b_deriv)
        + (skor_teknikal * b_tek)
        + (skor_funding * b_fund)
        + (skor_sentimen_total * b_sent)
    )

    persen_beli = max(0.0, min(100.0, ((skor_total + 1.0) / 2.0) * 100.0))
    persen_jual = 100.0 - persen_beli

    if persen_beli >= 63:
        return (
            "Beli",
            f"{persen_beli:.0f}%",
            "🟢 KESIMPULAN: PELUANG BELI (LONG)",
            f"Arus dana derivatif, struktur EMA/RSI, dan konteks pasar pada timeframe **{period}** selaras mendukung kenaikan (**{persen_beli:.1f}%**).",
            persen_beli,
            persen_jual,
            "success",
        )
    elif persen_jual >= 63:
        return (
            "Jual",
            f"{persen_jual:.0f}%",
            "🔴 KESIMPULAN: PELUANG JUAL (SHORT)",
            f"Tekanan jual derivatif, struktur EMA/RSI, dan konteks pasar pada timeframe **{period}** selaras mendukung penurunan (**{persen_jual:.1f}%**).",
            persen_beli,
            persen_jual,
            "error",
        )
    return (
        "Tahan",
        f"{max(persen_beli, persen_jual):.0f}%",
        "🟡 KESIMPULAN: TAHAN / WAIT & SEE",
        f"Sinyal antar indikator pada timeframe **{period}** belum mencapai konsensus kuat (ambang minimal 63%). Hindari masuk posisi terburu-buru.",
        persen_beli,
        persen_jual,
        "warning",
    )





@st.cache_data(ttl=25, show_spinner=False)
def _cached_ls_5m(kode):
    val, _ = get_okx_long_short(kode, "5m")
    return val

@st.cache_data(ttl=25, show_spinner=False)
def _cached_vol_5m(kode):
    vol, w_l, w_s, _ = get_okx_whale_volume(kode, "5m")
    return vol, w_l, w_s

@st.cache_data(ttl=25, show_spinner=False)
def _cached_tek_5m(kode):
    tek, _ = get_okx_teknikal(kode, "5m")
    return tek

@st.cache_data(ttl=300, show_spinner=False)
def _cached_data_1h(kode):
    ls, _ = get_okx_long_short(kode, "1H")
    vol, w_l, w_s, _ = get_okx_whale_volume(kode, "1H")
    tek, _ = get_okx_teknikal(kode, "1H")
    return ls, vol, w_l, w_s, tek

@st.cache_data(ttl=900, show_spinner=False)
def _cached_data_1d(kode):
    ls, _ = get_okx_long_short(kode, "1D")
    vol, w_l, w_s, _ = get_okx_whale_volume(kode, "1D")
    tek, _ = get_okx_teknikal(kode, "1D")
    return ls, vol, w_l, w_s, tek

@st.cache_data(ttl=30, show_spinner=False)
def _cached_fund(kode):
    fund, _ = get_okx_funding_rate(kode)
    return fund

def muat_data_koin_mtf(kode):
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_fund = pool.submit(_cached_fund, kode)
        f_ls5 = pool.submit(_cached_ls_5m, kode)
        f_v5 = pool.submit(_cached_vol_5m, kode)
        f_t5 = pool.submit(_cached_tek_5m, kode)
        f_1h = pool.submit(_cached_data_1h, kode)
        f_1d = pool.submit(_cached_data_1d, kode)

        fund = f_fund.result()
        ls5 = f_ls5.result()
        v5, wl5, ws5 = f_v5.result()
        t5 = f_t5.result()
        ls1h, v1h, wl1h, ws1h, t1h = f_1h.result()
        ls1d, v1d, wl1d, ws1d, t1d = f_1d.result()

    return {
        "5m": {"rasio_akun": ls5, "rasio_volume": v5, "whale_long": wl5, "whale_short": ws5, "funding_rate": fund, "teknikal": t5},
        "1H": {"rasio_akun": ls1h, "rasio_volume": v1h, "whale_long": wl1h, "whale_short": ws1h, "funding_rate": fund, "teknikal": t1h},
        "1D": {"rasio_akun": ls1d, "rasio_volume": v1d, "whale_long": wl1d, "whale_short": ws1d, "funding_rate": fund, "teknikal": t1d},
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
    st.session_state["timeframe"] = "1H"

st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.5rem;
        padding-bottom: 2rem;
        max-width: 850px;
    }
    div.stButton > button[kind="primary"] {
        background-color: #10893E;
        border-color: #10893E;
        color: white;
        width: 100%;
        border-radius: 8px;
        font-weight: 600;
        padding: 0.45rem 0.75rem;
        margin-top: 6px;
    }
    div.stButton > button[kind="primary"]:hover {
        background-color: #0b6b2f;
        border-color: #0b6b2f;
    }
    .coin-card {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 4px 2px 6px 2px;
    }
    .coin-name {
        font-size: 1.05rem;
        font-weight: 700;
        margin: 0;
    }
    .coin-price {
        font-size: 0.92rem;
        opacity: 0.85;
    }
    .mtf-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 8px;
        margin: 6px 0 6px 0;
    }
    .mtf-box {
        border-radius: 8px;
        padding: 6px 8px;
        text-align: center;
        font-size: 0.82rem;
    }
    .mtf-label {
        font-size: 0.74rem;
        opacity: 0.75;
        margin-bottom: 2px;
    }
    .badge-beli {
        background-color: rgba(16, 137, 62, 0.16);
        color: #16a34a;
        border: 1px solid rgba(22, 163, 74, 0.4);
        font-weight: 700;
    }
    .badge-jual {
        background-color: rgba(220, 38, 38, 0.16);
        color: #ef4444;
        border: 1px solid rgba(239, 68, 68, 0.4);
        font-weight: 700;
    }
    .badge-tahan {
        background-color: rgba(217, 119, 6, 0.16);
        color: #f59e0b;
        border: 1px solid rgba(245, 158, 11, 0.4);
        font-weight: 700;
    }
    .konfluensi-bar {
        font-size: 0.8rem;
        font-weight: 600;
        padding: 5px 8px;
        border-radius: 6px;
        background-color: rgba(128, 128, 128, 0.08);
        margin-bottom: 4px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)





if st.session_state["halaman"] == "utama":
    st.markdown("<h3 style='text-align: center; margin-bottom: 0.2rem;'>📊 PREFERENSI SINYAL KEHIDUPAN</h3>", unsafe_allow_html=True)
    st.markdown("<p style='text-align: center; font-size: 0.85rem; opacity: 0.75; margin-bottom: 1rem;'>Sinyal Derivatif, Tren EMA & Sentimen Pasar (5m Live • 1H & 1D Closed)</p>", unsafe_allow_html=True)

    if st.button("🔄 Refresh", use_container_width=True):
        _cached_ls_5m.clear()
        _cached_vol_5m.clear()
        _cached_tek_5m.clear()
        _cached_data_1h.clear()
        _cached_data_1d.clear()
        _cached_fund.clear()
        _raw_all_prices.clear()
        get_sentimen_global.clear()
        st.rerun()

    with ThreadPoolExecutor(max_workers=3) as pool_top:
        f_p = pool_top.submit(_raw_all_prices)
        f_i = pool_top.submit(_raw_usd_to_idr)
        f_g = pool_top.submit(get_sentimen_global)
        all_prices = f_p.result()
        kurs_idr, sumber_kurs = f_i.result()
        data_global = f_g.result()

    with st.container(border=True):
        st.markdown("**🌐 Kondisi Sentimen Global Saat Ini**")
        g1, g2, g3 = st.columns(3)

        if data_global["fng_val"] is not None:
            fng_v = data_global["fng_val"]
            fng_cls = data_global["fng_class"]
            ikon_fng = "🟢" if fng_v <= 40 else ("🔴" if fng_v >= 65 else "🟡")
            g1.markdown(
                f'<div style="font-size:0.85rem; opacity:0.8;">Fear & Greed</div>'
                f'<div style="font-size:1.55rem; font-weight:700; line-height:1.2;">{fng_v} / 100</div>'
                f'<div style="font-size:0.82rem; margin-top:2px;">{ikon_fng} {fng_cls}</div>',
                unsafe_allow_html=True,
            )
        else:
            g1.markdown('<div style="font-size:0.85rem; opacity:0.8;">Fear & Greed</div><div style="font-size:1.55rem; font-weight:700;">-</div><div style="font-size:0.82rem;">⚪ Tidak Tersedia</div>', unsafe_allow_html=True)

        if data_global["dxy_val"] is not None:
            dxy_v = data_global["dxy_val"]
            dxy_c = data_global["dxy_chg"]
            lbl_dxy = data_global["label_dxy"]
            ikon_dxy = "🟢" if "Bullish" in lbl_dxy else ("🔴" if "Bearish" in lbl_dxy else "🟡")
            g2.markdown(
                f'<div style="font-size:0.85rem; opacity:0.8;">Dolar (DXY)</div>'
                f'<div style="font-size:1.55rem; font-weight:700; line-height:1.2;">{dxy_v:.2f}</div>'
                f'<div style="font-size:0.82rem; margin-top:2px;">{ikon_dxy} {lbl_dxy} ({dxy_c:+.2f}%)</div>',
                unsafe_allow_html=True,
            )
        else:
            g2.markdown('<div style="font-size:0.85rem; opacity:0.8;">Dolar (DXY)</div><div style="font-size:1.55rem; font-weight:700;">-</div><div style="font-size:0.82rem;">⚪ Tidak Tersedia</div>', unsafe_allow_html=True)

        lbl_brt = data_global["label_berita"]
        skor_brt = data_global["skor_berita"]
        ikon_brt = "🟢" if lbl_brt == "Bullish" else ("🔴" if lbl_brt == "Bearish" else "🟡")
        g3.markdown(
            f'<div style="font-size:0.85rem; opacity:0.8;">Skor Berita</div>'
            f'<div style="font-size:1.55rem; font-weight:700; line-height:1.2;">{skor_brt:+d} Poin</div>'
            f'<div style="font-size:0.82rem; margin-top:2px;">{ikon_brt} {lbl_brt}</div>',
            unsafe_allow_html=True,
        )

    slot_koin = {kode: st.empty() for kode, _ in DAFTAR_KOIN}
    for kode, nama in DAFTAR_KOIN:
        with slot_koin[kode].container(border=True):
            st.caption(f"⏳ Memuat {nama} ({kode})...")

    def _render_kartu(kode, nama, data_mtf):
        harga = all_prices.get(kode)
        _, skor_b_koin = analisis_berita_spesifik_koin(kode, data_global["judul_berita"])

        ringkasan = {}
        html_grid = '<div class="mtf-grid">'
        for tf, label_tf in (("5m", "5m (Live)"), ("1H", "1H (Closed)"), ("1D", "1D (Closed)")):
            d_tf = data_mtf.get(tf, {})
            rasio_akun = d_tf.get("rasio_akun")
            rasio_volume = d_tf.get("rasio_volume")
            teknikal = d_tf.get("teknikal")
            funding_rate = d_tf.get("funding_rate")

            if rasio_akun is not None and rasio_volume is not None and teknikal is not None:
                if not harga:
                    harga = teknikal["price"]
                sinyal_singkat, persen_str, _, _, _, _, _ = buat_kesimpulan(
                    rasio_akun,
                    rasio_volume,
                    teknikal,
                    funding_rate,
                    data_global["skor_global"],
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

            if st.button(f"Lihat Detail {nama}", key=f"btn_{kode}", type="primary"):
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
    else:
        st.caption("💱 Kurs Rupiah tidak tersedia, harga ditampilkan dalam USD.")






else:
    col_back, col_tf_det = st.columns((1.2, 1.8), vertical_alignment="bottom")
    with col_back:
        if st.button("⬅️ Kembali", use_container_width=True):
            st.session_state["halaman"] = "utama"
            st.rerun()

    with col_tf_det:
        tf_options = ("5m", "1H", "1D")
        idx_tf = tf_options.index(st.session_state["timeframe"]) if st.session_state["timeframe"] in tf_options else 1
        period = st.selectbox("⏱️ Time Frame", tf_options, index=idx_tf, key="tf_detail")
        st.session_state["timeframe"] = period

    kode_aktif = st.session_state["koin_terpilih"]
    nama_aktif = dict(DAFTAR_KOIN).get(kode_aktif, kode_aktif)

    st.markdown(f"### 📊 Detail {nama_aktif} ({kode_aktif})")

    data_mtf_aktif = muat_data_koin_mtf(kode_aktif)
    data_k = data_mtf_aktif.get(period, {})
    kurs_idr, sumber_kurs = _raw_usd_to_idr()
    data_global = get_sentimen_global()

    rasio_akun = data_k.get("rasio_akun")
    rasio_volume = data_k.get("rasio_volume")
    whale_long = data_k.get("whale_long")
    whale_short = data_k.get("whale_short")
    funding_rate = data_k.get("funding_rate")
    teknikal = data_k.get("teknikal")

    if rasio_akun is not None and rasio_volume is not None and teknikal is not None:
        harga = teknikal["price"]
        nilai_rsi = teknikal["rsi"]
        long_pct = (rasio_akun / (1 + rasio_akun)) * 100
        short_pct = 100 - long_pct

        berita_koin, skor_b_koin = analisis_berita_spesifik_koin(kode_aktif, data_global["judul_berita"])

        teks_harga = format_harga_koin(kode_aktif, harga, kurs_idr)
        label_harga = (
            f"Harga {kode_aktif}-USDT Saat Ini"
            if (kode_aktif == "BTC" or kurs_idr is None)
            else f"Harga {kode_aktif}-IDR (Kurs Rp{kurs_idr:,.0f} via {sumber_kurs})"
        )

        with st.container(border=True):
            st.metric(label=label_harga, value=teks_harga)

        st.subheader("🎯 Kesimpulan Sinyal")
        _, _, rek_judul, rek_ket, p_beli, p_jual, rek_warna = buat_kesimpulan(
            rasio_akun,
            rasio_volume,
            teknikal,
            funding_rate,
            data_global["skor_global"],
            period=period,
            skor_berita_koin=skor_b_koin,
        )
        getattr(st, rek_warna)(f"**{rek_judul}**\n\n{rek_ket}")

        with st.container(border=True):
            k1, k2 = st.columns(2)
            k1.metric("Sinyal Beli (Long)", f"{p_beli:.1f}%")
            k2.metric("Sinyal Jual (Short)", f"{p_jual:.1f}%")

        st.subheader("🔍 Rincian 6 Indikator")

        with st.container(border=True):
            st.markdown("**1. Posisi Akun Ritel (Long/Short Account Ratio)**")
            c1, c2, c3 = st.columns(3)
            c1.metric("Rasio L/S", f"{rasio_akun:.2f}")
            c2.metric("Akun Long", f"{long_pct:.1f}%")
            c3.metric("Akun Short", f"{short_pct:.1f}%")
            pesan_ls, warna_ls = cek_long_short(rasio_akun)
            getattr(st, warna_ls)(pesan_ls)

        with st.container(border=True):
            st.markdown("**2. Agresivitas Volume Pasar (Taker Volume)**")
            w1, w2, w3 = st.columns(3)
            w1.metric("Rasio Vol", f"{rasio_volume:.2f}")
            w2.metric("Beli", f"{whale_long:.1f}%")
            w3.metric("Jual", f"{whale_short:.1f}%")
            judul_whale, pesan_whale, warna_whale = cek_ritel_vs_whale(rasio_akun, rasio_volume)
            getattr(st, warna_whale)(f"**{judul_whale}**\n\n{pesan_whale}")

        with st.container(border=True):
            st.markdown("**3. Struktur Tren (EMA 20/50) & Momentum (RSI 14)**")
            t1, t2, t3 = st.columns(3)
            t1.metric("RSI (14)", f"{nilai_rsi:.2f}", delta="Naik" if teknikal["rsi_naik"] else "Turun")
            t2.metric("EMA 20", format_harga_koin(kode_aktif, teknikal["ema20"], kurs_idr))
            t3.metric("EMA 50", format_harga_koin(kode_aktif, teknikal["ema50"], kurs_idr))
            pesan_rsi, warna_rsi = cek_tren_dan_rsi(teknikal)
            getattr(st, warna_rsi)(pesan_rsi)

        with st.container(border=True):
            st.markdown("**4. Biaya Pendanaan Futures (Funding Rate)**")
            st.metric("Funding Rate", f"{funding_rate:+.4f}%" if funding_rate is not None else "-")
            pesan_fr, warna_fr = cek_funding_rate(funding_rate)
            getattr(st, warna_fr)(pesan_fr)

        with st.container(border=True):
            st.markdown("**5. Psikologi Pasar Global (Fear & Greed Index)**")
            if data_global["fng_val"] is not None:
                fng_v = data_global["fng_val"]
                fng_cls = data_global["fng_class"]
                ikon_fng = "🟢" if fng_v <= 40 else ("🔴" if fng_v >= 65 else "🟡")
                st.markdown(
                    f'<div style="font-size:0.85rem; opacity:0.8;">Skor Psikologi</div>'
                    f'<div style="font-size:1.6rem; font-weight:700; line-height:1.2;">{fng_v} / 100</div>'
                    f'<div style="font-size:0.85rem; margin-top:2px; margin-bottom:8px;">{ikon_fng} {fng_cls}</div>',
                    unsafe_allow_html=True,
                )
            else:
                st.metric("Skor Psikologi", "-")
            pesan_fng, warna_fng = cek_fear_greed(data_global["fng_val"], data_global["fng_class"])
            getattr(st, warna_fng)(pesan_fng)

        with st.container(border=True):
            st.markdown("**6. Narasi Berita & Makroekonomi (DXY)**")
            m1, m2 = st.columns(2)
            lbl_brt_det = data_global["label_berita"]
            skor_brt_det = data_global["skor_berita"]
            ikon_b_det = "🟢" if lbl_brt_det == "Bullish" else ("🔴" if lbl_brt_det == "Bearish" else "🟡")
            m1.markdown(
                f'<div style="font-size:0.85rem; opacity:0.8;">Skor Berita Global</div>'
                f'<div style="font-size:1.55rem; font-weight:700; line-height:1.2;">{skor_brt_det:+d} Poin</div>'
                f'<div style="font-size:0.82rem; margin-top:2px; margin-bottom:8px;">{ikon_b_det} {lbl_brt_det}</div>',
                unsafe_allow_html=True,
            )
            if data_global["dxy_val"] is not None:
                dxy_v_det = data_global["dxy_val"]
                dxy_c_det = data_global["dxy_chg"]
                lbl_dxy_det = data_global["label_dxy"]
                ikon_dxy_det = "🟢" if "Bullish" in lbl_dxy_det else ("🔴" if "Bearish" in lbl_dxy_det else "🟡")
                m2.markdown(
                    f'<div style="font-size:0.85rem; opacity:0.8;">Indeks Dolar (DXY)</div>'
                    f'<div style="font-size:1.55rem; font-weight:700; line-height:1.2;">{dxy_v_det:.2f}</div>'
                    f'<div style="font-size:0.82rem; margin-top:2px; margin-bottom:8px;">{ikon_dxy_det} {lbl_dxy_det} ({dxy_c_det:+.2f}%)</div>',
                    unsafe_allow_html=True,
                )
            else:
                m2.metric("Indeks Dolar (DXY)", "-")

            pesan_bm, warna_bm = cek_berita_dan_makro(
                data_global["skor_berita"],
                data_global["label_berita"],
                data_global["dxy_chg"],
                data_global["label_dxy"],
                kode=kode_aktif,
                skor_koin=skor_b_koin,
                jml_berita_koin=len(berita_koin),
            )
            getattr(st, warna_bm)(pesan_bm)

            if berita_koin:
                with st.expander(f"🎯 Berita Khusus Menyebut {nama_aktif} ({len(berita_koin)} artikel)"):
                    for j in berita_koin:
                        st.markdown(f"- {j}")

            if len(data_global["judul_berita"]) > 0:
                sumber_label = f" ({data_global['sumber_berita']})" if data_global["sumber_berita"] else ""
                with st.expander(f"📰 Lihat 5 Judul Berita Kripto Global Terbaru{sumber_label}"):
                    for j in data_global["judul_berita"][:5]:
                        st.markdown(f"- {j}")
    else:
        st.error("Gagal mengambil data dari API OKX. Silakan muat ulang halaman.")
