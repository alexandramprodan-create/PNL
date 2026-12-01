import datetime
import hmac
import html
import io
import json
import re
import shutil
import unicodedata
import urllib.request
from pathlib import Path
import xml.etree.ElementTree as ET
import pandas as pd
import streamlit as st

st.set_page_config(
    page_title="Panou Global P&L — PAPAYA FOOD SRL",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .block-container { padding-top: 1.3rem; padding-bottom: 2.5rem; }
    .company-banner {
        background: linear-gradient(135deg, #0b2447 0%, #19376d 55%, #1d4ed8 100%);
        color: #ffffff;
        padding: 18px 22px;
        border-radius: 14px;
        margin-bottom: 14px;
        box-shadow: 0 8px 20px rgba(11, 36, 71, 0.14);
    }
    .company-title {
        font-size: 1.5rem;
        font-weight: 700;
        margin: 0 0 8px 0;
        letter-spacing: 0.3px;
    }
    .company-meta {
        font-size: 0.92rem;
        display: flex;
        flex-wrap: wrap;
        gap: 10px 18px;
        align-items: center;
    }
    .meta-chip {
        background: rgba(255, 255, 255, 0.14);
        padding: 4px 10px;
        border-radius: 8px;
    }
    .nav-label {
        font-size: 0.78rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.7px;
        color: #1e3a8a;
        margin-bottom: 8px;
    }
    div[data-testid="stMetric"] {
        background-color: #ffffff;
        border: 1px solid #e2e8f0;
        padding: 12px 14px;
        border-radius: 12px;
        box-shadow: 0 2px 6px rgba(15, 23, 42, 0.04);
    }
    </style>
    """,
    unsafe_allow_html=True,
)

def _secret(name: str):
    """Citește o parolă din Streamlit Secrets (nu din cod). Returnează None dacă nu există."""
    try:
        v = st.secrets.get(name)
        return str(v) if v else None
    except Exception:
        return None


def _is_local() -> bool:
    """True doar când aplicația rulează pe propriul calculator (localhost)."""
    try:
        host = (st.context.headers.get("Host") or "").lower()
    except Exception:
        return False
    return host.startswith(("localhost", "127.0.0.1", "[::1]"))


def require_login() -> None:
    app_pw = _secret("APP_PASSWORD")
    if app_pw is None:
        if _is_local():
            return
        st.error(
            "Aplicația nu are parolă de acces setată. Adaugă APP_PASSWORD în Settings → Secrets "
            "(Streamlit Cloud) ca să poată fi deschisă."
        )
        st.stop()
    if st.session_state.get("auth_ok"):
        return
    st.markdown("### 🔒 Acces protejat")
    pw = st.text_input("Parola de acces", type="password")
    if pw:
        if hmac.compare_digest(pw.encode(), app_pw.encode()):
            st.session_state.auth_ok = True
            st.rerun()
        else:
            st.error("Parolă greșită.")
    st.stop()


require_login()

BASE_DIR = Path(__file__).parent
SAVE_DIR = BASE_DIR / "date_salvate"
SAVE_DIR.mkdir(exist_ok=True)
STATE_FILE = SAVE_DIR / "stare_curenta.json"
XML_SAVED_CSV = SAVE_DIR / "xml_curent.csv"
XML_REF_FILE = SAVE_DIR / "referinta_preturi_xml.json"
BANK_EXP_CAT_CSV = SAVE_DIR / "categorii_cheltuieli_extras.csv"
REG_EXP_CAT_CSV = SAVE_DIR / "categorii_cheltuieli_registru.csv"
REG_SAVED_CSV = SAVE_DIR / "registru_curent.csv"
BANK_SAVED_CSV = SAVE_DIR / "extras_curent.csv"
TIPS_SAVED_CSV = SAVE_DIR / "tips_ospatari_curent.csv"
HISTORY_FILE = SAVE_DIR / "istoric_luni_pnl.json"
SALES_SAVED_JSON = SAVE_DIR / "rapoarte_vanzari_salvate.json"

CURS_DEFAULT = 5.3427
TIPS_TAX_RATE = 0.10

RO_MONTHS_TITLE = {
    1: "Ianuarie", 2: "Februarie", 3: "Martie", 4: "Aprilie",
    5: "Mai", 6: "Iunie", 7: "Iulie", 8: "August",
    9: "Septembrie", 10: "Octombrie", 11: "Noiembrie", 12: "Decembrie",
}


def get_current_date_info() -> dict:
    now = datetime.datetime.now()
    first_day = now.date().replace(day=1)
    return {
        "iso": now.strftime("%Y-%m-%d"),
        "ro_short": now.strftime("%d.%m.%Y"),
        "year": now.year,
        "month": now.month,
        "month_label": f"{now.year}-{now.month:02d} ({RO_MONTHS_TITLE[now.month]})",
        "first_day": first_day,
        "today": now.date(),
    }


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_online_eur_ron(fallback_rate: float = CURS_DEFAULT) -> tuple[float, str]:
    try:
        req = urllib.request.Request("https://www.bnr.ro/nbrfxrates.xml", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        pub_date = ""
        for el in root.iter():
            if el.tag.endswith("Cube") and el.attrib.get("date"):
                pub_date = el.attrib["date"]
            if el.tag.endswith("Rate") and el.attrib.get("currency") == "EUR":
                val = float((el.text or "").strip().replace(",", "."))
                if val > 0:
                    return round(val, 4), f"BNR ({pub_date or 'oficial'})"
    except Exception:
        pass

    try:
        req = urllib.request.Request("https://api.frankfurter.app/latest?from=EUR&to=RON", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        val = float(payload.get("rates", {}).get("RON", 0.0))
        if val > 0:
            return round(val, 4), f"ECB / Frankfurter ({payload.get('date', 'live')})"
    except Exception:
        pass

    return float(fallback_rate), f"Curs piață ({get_current_date_info()['ro_short']})"


DATE_INFO = get_current_date_info()

# În primele 10 zile ale lunii, implicit se analizează luna precedentă (închiderea lunii).
_t = DATE_INFO["today"]
if _t.day <= 10:
    _DEF_Y, _DEF_M = (_t.year - 1, 12) if _t.month == 1 else (_t.year, _t.month - 1)
else:
    _DEF_Y, _DEF_M = _t.year, _t.month

SECTIONS = [
    "Panou Global",
    "Vânzări & Încasări",
    "Cheltuieli (Reg & Extras)",
    "Angajați & Salarii",
    "Tips / Bacșiș",
    "Taxe & Bugete",
    "Facturi XML & Prețuri",
    "Extras Bancar",
    "Registru Casă",
    "Globalizare Luni",
]

CATEGORII_CHELTUIELI = [
    "Materii prime / Furnizori",
    "Consumabile",
    "Utilități",
    "Servicii",
    "Chirie",
    "Parcare",
    "Angajați (Avans/Lichidare/Salarii)",
    "Taxe & Bugete",
    "Alte cheltuieli",
]

DEFAULT_RULES = {
    "Transfer intern": "transfer intre conturi, transfer propriu, intre conturile proprii, alimentare cont, virament intern, transfer intern, depunere numerar, depunere cash, versare numerar, retragere numerar, ridicare numerar",
    "Bolt": "bolt, bolt operations, bolt food",
    "Wolt": "wolt, wolt romania",
    "Glovo": "glovo, glovoapp, glovo ro, glovo romania",
    "Returo": "returo, sgr, garantie returnare, garantii sgr",
    "Card": "pos, incasari card, decontare card, decontare pos, comerciant, netopia, mobilpay, euplatesc, sumup, viva, worldline, elavon, stripe, card",
    "Diferente monetar": "diferenta monetar, eroare monetar, rectificare monetar, diferenta casa, plus casa, minus casa",
}

NEW_INTERN_KWS = ["depunere numerar", "depunere cash", "versare numerar", "retragere numerar", "ridicare numerar"]

DEFAULT_EXP_RULES = {
    "Materii prime / Furnizori": "marfa, materie prima, materii prime, alimente, bautura, bauturi, carne, peste, legume, fructe, lactate, branza, faina, ulei, vin, bere, cafea, car com, artigiano",
    "Consumabile": "alver, detergent, degresant, saci, manusi, caserole, pungi, folie, servetele, hartie, pahare, paie, etichete, metro, selgros, carrefour, lidl, pepco",
    "Utilități": "utilitati, parklake utilitati, rds, digi, curent, energie electrica, gaz, gaze, apa canal, salubritate, gunoi, internet, telefon",
    "Servicii": "fantana, expressoft, ddd, deratizare, ssm, psi, isu, dsp, dsv, contabilitate, it, software, mentenanta, reparatii, transport, combustibil, curatenie, marketing",
    "Chirie": "chirie, parklake chirie, chirie spatiu, chirie terasa, redeventa, locatiune",
    "Parcare": "parcare, tichet parcare, abonament parcare, parklake parcare, tpark, tpbi",
    "Angajați (Avans/Lichidare/Salarii)": "avans, lichidare, salariu, salarii, stat plata, supliment, prima, prime, plic",
    "Taxe & Bugete": "buget local, taxe locale, impozite si taxe locale, primarie, buget de stat, bugete, trezorerie, anaf, tva, cam, impozit, taxe",
    "Alte cheltuieli": "banca, comision bancar, credit, diverse",
}

DEFAULT_STATE = {
    "companie_nume": "PAPAYA FOOD SRL",
    "companie_cui": "",
    "companie_locatie": "Nuova Plate — ParkLake (Unit F139)",
    "companie_detalii": "",
    "luna_curenta": DATE_INFO["month_label"],
    "foloseste_vanzare_rapoarte": True,
    "vanzare_totala_baza": 0.0,
    "procent_lei": 0.0,
    "protocol_lei": 0.0,
    "aport_asociat_lei": 0.0,
    "salarii_extra_lei": 0.0,
    "suplimente_ture_lei": 0.0,
    "plic_angajati_lei": 0.0,
    "prime_angajati_lei": 0.0,
    "chirie_extra_lei": 0.0,
    "chelt_extra_lei": 0.0,
    "buget_local_manual_lei": 0.0,
    "tva_manual_lei": 0.0,
    "cam_manual_lei": 0.0,
    "alte_bugete_manual_lei": 0.0,
    "curs_valutar": CURS_DEFAULT,
    "curs_sursa": f"Curs piață ({DATE_INFO['ro_short']})",
    "sold_start_casa": 0.0,
    "foloseste_cheltuieli_extras_in_pnl": True,
    "foloseste_cheltuieli_registru_in_pnl": True,
    "reg_kw_nonvanzare": "retragere, ridicare numerar, alimentare casa, aport, imprumut, restituire imprumut, transfer",
    "tips_exclus_din_profit": False,
    "include_alte_in_incasat": False,
    "reg_kw_diferente_monetar": "diferenta, diferente, eroare monetar, rectificare, plus monetar, minus monetar, lipsa, surplus",
    "reg_kw_tips_dp": "bacsis, tips, dispozitie de plata, dispozitie plata, dp bacsis, dp tips, predare bacsis",
    "reg_ignore_date_filter": False,
    "bank_rules": DEFAULT_RULES.copy(),
    "exp_rules": DEFAULT_EXP_RULES.copy(),
}

CATEGORII_INCASARI_BANCARE = ["Card", "Bolt", "Wolt", "Glovo", "Returo", "Diferente monetar", "Alte încasări"]


def norm(s) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()


def kw_list(text: str) -> list[str]:
    return [norm(k) for k in re.split(r"[,\n]", text or "") if k.strip()]


def has_kw(text: str, kws: list[str]) -> bool:
    for k in kws:
        if not k:
            continue
        if len(k) >= 4:
            if k in text:
                return True
        else:
            if re.search(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])", text):
                return True
    return False


def parse_amount(val) -> float:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace("\xa0", "").replace(" ", "")
    s = re.sub(r"[^\d,.\-+()]", "", s)
    if not s:
        return 0.0
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-+()")
    if not s:
        return 0.0
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if s.count(",") == 1 else s.replace(",", "")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        v = float(s)
    except ValueError:
        return 0.0
    return -v if neg else v


def pct_of_sales(val: float, sales: float) -> float:
    if sales and sales > 0:
        return float(val) / float(sales) * 100.0
    return 0.0


def classify_tax_detail(txt_raw: str) -> str:
    t = norm(txt_raw)
    if any(k in t for k in ("buget local", "taxe locale", "impozit local", "impozite locale", "primarie", "impozit cladiri", "impozit teren")):
        return "Buget local"
    if "tva" in t:
        return "TVA"
    if any(k in t for k in ("impozit tips", "bacsis", "tips")):
        return "Impozit tips (10%)"
    if "cam" in t or "asiguratoare de munca" in t:
        return "CAM"
    if any(k in t for k in ("buget", "trezorerie", "anaf", "impozit", "taxe")):
        return "Alte bugete / taxe"
    return "Alte bugete / taxe"


def classify_expense_text(txt_raw: str, rules_kw: dict[str, list[str]]) -> str:
    t = norm(txt_raw)
    if any(k in t for k in ("avans", "lichidare")):
        return "Angajați (Avans/Lichidare/Salarii)"
    for cat_name in CATEGORII_CHELTUIELI:
        if has_kw(t, rules_kw.get(cat_name, [])):
            return cat_name
    return "Alte cheltuieli"


def load_saved_state() -> dict:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            merged = DEFAULT_STATE.copy()
            merged.update(data)
            merged["bank_rules"] = {**DEFAULT_RULES, **(merged.get("bank_rules") or {})}
            merged["exp_rules"] = {**DEFAULT_EXP_RULES, **(merged.get("exp_rules") or {})}
            interni = merged["bank_rules"].get("Transfer intern", "")
            for kw_new in NEW_INTERN_KWS:
                if norm(kw_new) not in norm(interni):
                    interni = f"{interni}, {kw_new}"
            merged["bank_rules"]["Transfer intern"] = interni
            return merged
        except Exception:
            pass
    return DEFAULT_STATE.copy()


def save_state_to_disk(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def load_history() -> list[dict]:
    if HISTORY_FILE.exists():
        try:
            data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
    return []


def save_history_to_disk(hist: list[dict]) -> None:
    HISTORY_FILE.write_text(json.dumps(hist, indent=2, ensure_ascii=False), encoding="utf-8")


def load_saved_xml() -> pd.DataFrame:
    if XML_SAVED_CSV.exists():
        try:
            return pd.read_csv(XML_SAVED_CSV)
        except Exception:
            return pd.DataFrame()
    return pd.DataFrame()


def save_xml_to_disk(df: pd.DataFrame) -> None:
    df.to_csv(XML_SAVED_CSV, index=False)


def load_xml_ref() -> dict:
    if XML_REF_FILE.exists():
        try:
            data = json.loads(XML_REF_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_xml_ref(ref_map: dict) -> None:
    XML_REF_FILE.write_text(json.dumps(ref_map, indent=2, ensure_ascii=False), encoding="utf-8")


def load_map_csv(path: Path, col_key: str, col_val: str) -> dict:
    if path.exists():
        try:
            g_df = pd.read_csv(path)
            if {col_key, col_val}.issubset(g_df.columns):
                return dict(zip(g_df[col_key].astype(str), g_df[col_val].astype(str)))
        except Exception:
            pass
    return {}


def save_map_csv(path: Path, col_key: str, col_val: str, mapping: dict) -> None:
    rows = [{col_key: k, col_val: v} for k, v in mapping.items()]
    pd.DataFrame(rows, columns=[col_key, col_val]).to_csv(path, index=False)


def empty_sales_bundle() -> dict:
    return {
        "interval": "",
        "location": "",
        "grand_total": 0.0,
        "vat_total": 0.0,
        "payments": [],
        "rev_centers": [],
        "departments": [],
        "sources": [],
    }


def load_saved_sales_bundle() -> dict:
    base = empty_sales_bundle()
    if SALES_SAVED_JSON.exists():
        try:
            data = json.loads(SALES_SAVED_JSON.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                base.update(data)
        except Exception:
            pass
    return base


def save_sales_bundle_to_disk(bundle: dict) -> None:
    SALES_SAVED_JSON.write_text(json.dumps(bundle, indent=2, ensure_ascii=False), encoding="utf-8")


def reset_all_to_empty() -> None:
    if SAVE_DIR.exists():
        for p in SAVE_DIR.iterdir():
            try:
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink()
            except Exception:
                pass
    st.cache_data.clear()
    st.session_state.saved_state = DEFAULT_STATE.copy()
    st.session_state.sales_bundle = empty_sales_bundle()
    st.session_state.df_xml_persisted = pd.DataFrame()
    st.session_state.xml_ref_prices = {}
    st.session_state.bank_exp_manual_map = {}
    st.session_state.reg_exp_cat_manual_map = {}
    st.session_state.history_luni = []


@st.cache_data(show_spinner=False)
def read_raw_grid_bytes(raw_bytes: bytes, file_name: str) -> list[list]:
    name = file_name.lower()
    if name.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
        ws = wb.active
        return [
            [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
            for r in range(1, ws.max_row + 1)
        ]
    try:
        import xlrd
        bk = xlrd.open_workbook(file_contents=raw_bytes)
        sh = bk.sheet_by_index(0)
        return [
            [sh.cell_value(r, c) for c in range(sh.ncols)]
            for r in range(sh.nrows)
        ]
    except Exception:
        df = pd.read_excel(io.BytesIO(raw_bytes), header=None)
        return df.where(pd.notna(df), None).values.tolist()


@st.cache_data(show_spinner=False)
def parse_sales_report_bytes(raw_bytes: bytes, file_name: str) -> dict:
    grid = read_raw_grid_bytes(raw_bytes, file_name)
    info = {
        "kind": "unknown",
        "file_name": file_name,
        "interval": "",
        "location": "",
        "grand_total": 0.0,
        "vat_total": 0.0,
        "rows": [],
    }
    if not grid:
        return info

    flat_texts = []
    for row in grid:
        for cell in row:
            if cell is not None and str(cell).strip() != "":
                flat_texts.append(str(cell).strip())
                m_int = re.search(r"Interval\s*:\s*([^\n\r]+)", str(cell), flags=re.IGNORECASE)
                if m_int and not info["interval"]:
                    info["interval"] = m_int.group(1).strip()
                if str(cell).strip().upper().startswith("Z:") and not info["interval"]:
                    info["interval"] = str(cell).strip()
                if "NUOVA PLATE" in str(cell).upper() and not info["location"]:
                    info["location"] = str(cell).strip()

    joined_head = norm(" ".join(flat_texts[:25]))

    if "payment method" in joined_head:
        info["kind"] = "payments"
        for row in grid:
            label = str(row[0]).strip() if len(row) > 0 and row[0] is not None else ""
            amt = parse_amount(row[1]) if len(row) > 1 else 0.0
            vat = parse_amount(row[2]) if len(row) > 2 else 0.0
            pct = parse_amount(row[3]) if len(row) > 3 else 0.0
            pct_val = pct * 100.0 if 0 < abs(pct) <= 1.0 else pct
            if not label:
                continue
            if norm(label) == "grand total":
                if amt != 0.0:
                    info["grand_total"] = amt
                if vat != 0.0:
                    info["vat_total"] = vat
            elif norm(label) not in ("payment method", "interval:", "sales by payment method"):
                if amt != 0.0 or vat != 0.0:
                    info["rows"].append(
                        {
                            "Forma_Plata": label,
                            "Venit_cu_TVA": amt,
                            "TVA": vat,
                            "Pondere_pct": pct_val,
                        }
                    )
        if info["grand_total"] == 0.0 and info["rows"]:
            info["grand_total"] = sum(r["Venit_cu_TVA"] for r in info["rows"])
        if info["vat_total"] == 0.0 and info["rows"]:
            info["vat_total"] = sum(r["TVA"] for r in info["rows"])
        return info

    if "revenue center" in joined_head:
        info["kind"] = "rev_centers"
        for row in grid:
            loc = str(row[0]).strip() if len(row) > 0 and row[0] is not None else ""
            rc = str(row[1]).strip() if len(row) > 1 and row[1] is not None else ""
            amt = parse_amount(row[2]) if len(row) > 2 else 0.0
            vat = parse_amount(row[3]) if len(row) > 3 else 0.0
            orders = int(round(parse_amount(row[4]))) if len(row) > 4 else 0
            avg_rev = parse_amount(row[5]) if len(row) > 5 else 0.0
            pct = parse_amount(row[7]) if len(row) > 7 else 0.0
            pct_val = pct * 100.0 if 0 < abs(pct) <= 1.0 else pct

            if loc and "total" in norm(loc):
                if amt != 0.0:
                    info["grand_total"] = amt
                if vat != 0.0:
                    info["vat_total"] = vat
            elif rc and norm(rc) != "revenue center":
                if amt != 0.0 or orders > 0:
                    info["rows"].append(
                        {
                            "Centru_Venit": rc,
                            "Venit_cu_TVA": amt,
                            "TVA": vat,
                            "Nr_Comenzi": orders,
                            "Medie_Comanda": avg_rev,
                            "Pondere_pct": pct_val,
                        }
                    )
        if info["grand_total"] == 0.0 and info["rows"]:
            info["grand_total"] = sum(r["Venit_cu_TVA"] for r in info["rows"])
        if info["vat_total"] == 0.0 and info["rows"]:
            info["vat_total"] = sum(r["TVA"] for r in info["rows"])
        return info

    if "sales by departments" in joined_head or any(norm(x) == "department" for x in flat_texts):
        info["kind"] = "departments"
        current_dept = None
        dept_map = {}

        for row in grid:
            c0 = str(row[0]).strip() if len(row) > 0 and row[0] is not None else ""
            c1 = parse_amount(row[1]) if len(row) > 1 else 0.0
            c2 = parse_amount(row[2]) if len(row) > 2 else 0.0
            c6 = parse_amount(row[6]) if len(row) > 6 else 0.0

            if not c0:
                continue
            n0 = norm(c0)
            if n0.startswith("total"):
                tot_amt = c1 if c1 != 0.0 else c2
                if tot_amt != 0.0:
                    info["grand_total"] = tot_amt
                current_dept = None
                continue
            if n0.startswith("vat "):
                if current_dept is not None:
                    vat_amt = c1 if c1 != 0.0 else c2
                    if "0" in n0 and not any(d in n0 for d in ("11", "21")):
                        dept_map[current_dept]["VAT_0"] += vat_amt
                    elif "11" in n0:
                        dept_map[current_dept]["VAT_11"] += vat_amt
                    elif "21" in n0:
                        dept_map[current_dept]["VAT_21"] += vat_amt
                    else:
                        dept_map[current_dept]["Alte_TVA"] += vat_amt
                continue

            if n0 in ("sales by departments", "nuova plate parklake", "department", "papaya food s.r.l.", "end of report", "webreports") or n0.startswith("z:") or re.search(r"\d{1,2}\.[a-z]{3}\.\d{4}", n0) or "the report presents" in n0 or "powered by" in n0:
                continue
            if re.fullmatch(r"\d+(\.\d+)?", n0) and float(n0) > 40000:
                continue

            amt_dept = c2 if c2 != 0.0 else c1
            pct_dept = c6 * 100.0 if 0 < abs(c6) <= 1.0 else c6
            if amt_dept != 0.0 or pct_dept != 0.0:
                current_dept = c0
                dept_map[current_dept] = {
                    "Departament": c0,
                    "Valoare_cu_TVA": amt_dept,
                    "Pondere_pct": pct_dept,
                    "VAT_0": 0.0,
                    "VAT_11": 0.0,
                    "VAT_21": 0.0,
                    "Alte_TVA": 0.0,
                }

        info["rows"] = list(dept_map.values())
        if info["grand_total"] == 0.0 and info["rows"]:
            info["grand_total"] = sum(r["Valoare_cu_TVA"] for r in info["rows"])
        return info

    return info


def merge_sales_reports(files, existing_bundle: dict | None = None) -> tuple[dict, list[str]]:
    bundle = empty_sales_bundle()
    if existing_bundle:
        bundle["interval"] = existing_bundle.get("interval", "")
        bundle["location"] = existing_bundle.get("location", "")
        bundle["grand_total"] = float(existing_bundle.get("grand_total", 0.0))
        bundle["vat_total"] = float(existing_bundle.get("vat_total", 0.0))
        bundle["payments"] = list(existing_bundle.get("payments", []))
        bundle["rev_centers"] = list(existing_bundle.get("rev_centers", []))
        bundle["departments"] = list(existing_bundle.get("departments", []))
        bundle["sources"] = list(existing_bundle.get("sources", []))

    warnings = []
    for f in files or []:
        parsed = parse_sales_report_bytes(f.getvalue(), f.name)
        kind = parsed["kind"]
        if kind == "unknown":
            warnings.append(f"Nu am recunoscut structura raportului '{f.name}'.")
            continue

        if parsed["interval"]:
            bundle["interval"] = parsed["interval"]
        if parsed["location"]:
            bundle["location"] = parsed["location"]
        if f.name not in bundle["sources"]:
            bundle["sources"].append(f.name)

        if kind == "payments":
            bundle["payments"] = parsed["rows"]
            if parsed["grand_total"] > 0:
                bundle["grand_total"] = parsed["grand_total"]
            if parsed["vat_total"] > 0:
                bundle["vat_total"] = parsed["vat_total"]
        elif kind == "rev_centers":
            bundle["rev_centers"] = parsed["rows"]
            if bundle["grand_total"] == 0.0 and parsed["grand_total"] > 0:
                bundle["grand_total"] = parsed["grand_total"]
            if parsed["vat_total"] > 0:
                bundle["vat_total"] = parsed["vat_total"]
        elif kind == "departments":
            bundle["departments"] = parsed["rows"]
            if bundle["grand_total"] == 0.0 and parsed["grand_total"] > 0:
                bundle["grand_total"] = parsed["grand_total"]

    return bundle, warnings


def local_tag(tag: str) -> str:
    return tag.split("}")[-1] if "}" in tag else tag


def safe_float(val: str, default: float = 0.0) -> float:
    try:
        cleaned = val.replace(" ", "").replace(",", ".").strip()
        return float(cleaned)
    except Exception:
        return default


@st.cache_data(show_spinner=False)
def parse_single_xml_bytes(raw_bytes: bytes, file_name: str) -> tuple[list[dict], dict, str]:
    company_info = {"nume": "", "cui": "", "adresa": ""}
    try:
        root = ET.fromstring(raw_bytes)
    except Exception as err:
        return [], company_info, f"{file_name}: {err}"

    issue_date = ""
    supplier = file_name
    cust_name = ""
    cust_cui = ""
    cust_addr_parts = []

    for el in root.iter():
        t = local_tag(el.tag)
        txt = (el.text or "").strip()
        if t == "IssueDate" and txt and not issue_date:
            issue_date = txt
        elif t == "AccountingSupplierParty":
            for ch in el.iter():
                ct = local_tag(ch.tag)
                cval = (ch.text or "").strip()
                if ct in ("RegistrationName", "Name") and cval and supplier == file_name:
                    supplier = cval
        elif t == "AccountingCustomerParty":
            for ch in el.iter():
                ct = local_tag(ch.tag)
                cval = (ch.text or "").strip()
                if ct in ("RegistrationName", "Name") and cval and not cust_name:
                    cust_name = cval
                elif ct == "CompanyID" and cval and not cust_cui:
                    cust_cui = cval
                elif ct in ("StreetName", "CityName", "CountrySubentity") and cval and cval not in cust_addr_parts:
                    cust_addr_parts.append(cval)

    company_info["nume"] = cust_name
    company_info["cui"] = cust_cui
    company_info["adresa"] = ", ".join(cust_addr_parts)

    records = []
    found_lines = False
    for el in root.iter():
        if local_tag(el.tag) == "InvoiceLine":
            found_lines = True
            prod, qty, price, total = "", 1.0, 0.0, 0.0
            for ch in el.iter():
                ct = local_tag(ch.tag)
                val = (ch.text or "").strip()
                if not val:
                    continue
                if ct == "Name" and not prod:
                    prod = val
                elif ct == "InvoicedQuantity":
                    qty = safe_float(val, qty)
                elif ct == "PriceAmount":
                    price = safe_float(val, price)
                elif ct == "LineExtensionAmount":
                    total = safe_float(val, total)

            if price == 0.0 and qty > 0 and total > 0:
                price = total / qty
            if total == 0.0 and qty > 0 and price > 0:
                total = qty * price

            records.append(
                {
                    "Fisier_XML": file_name,
                    "Data": issue_date,
                    "Furnizor": supplier,
                    "Cumparator": cust_name,
                    "CUI_Cumparator": cust_cui,
                    "Produs": prod or "Produs fără denumire",
                    "Cantitate": qty,
                    "Pret_unitar": price,
                    "Valoare": total,
                }
            )

    if not found_lines:
        records.append(
            {
                "Fisier_XML": file_name,
                "Data": issue_date,
                "Furnizor": supplier,
                "Cumparator": cust_name,
                "CUI_Cumparator": cust_cui,
                "Produs": "XML fără InvoiceLine standard",
                "Cantitate": 0.0,
                "Pret_unitar": 0.0,
                "Valoare": 0.0,
            }
        )

    return records, company_info, ""


def parse_xml_files_with_progress(files) -> tuple[pd.DataFrame, dict, list[str]]:
    records = []
    errors = []
    company_info = {"nume": "", "cui": "", "adresa": ""}
    total_files = len(files or [])
    progress = st.progress(0) if total_files > 0 else None

    for idx, f in enumerate(files or []):
        if progress is not None:
            progress.progress(int(((idx + 1) / total_files) * 100))
        recs, c_info, err = parse_single_xml_bytes(f.getvalue(), f.name)
        if err:
            errors.append(err)
            continue
        records.extend(recs)
        if c_info.get("nume") and not company_info["nume"]:
            company_info["nume"] = c_info["nume"]
        if c_info.get("cui") and not company_info["cui"]:
            company_info["cui"] = c_info["cui"]
        if c_info.get("adresa") and not company_info["adresa"]:
            company_info["adresa"] = c_info["adresa"]

    if progress is not None:
        progress.empty()
    return pd.DataFrame(records), company_info, errors


def detect_header_idx(raw: pd.DataFrame) -> int:
    for i in range(min(40, len(raw))):
        joined = " ".join(norm(x) for x in raw.iloc[i].tolist() if pd.notna(x))
        if any(k in joined for k in ("data", "date", "zi", "ospatar", "chelner", "nume", "bacsis", "tips")) and any(
            k in joined for k in ("plat", "incas", "debit", "credit", "suma", "valoare", "monetar", "explicat", "descrier", "detali", "bacsis", "tips")
        ):
            return i
    return 0


def normalize_df_columns(raw: pd.DataFrame) -> pd.DataFrame:
    if raw.empty:
        return raw
    h = detect_header_idx(raw)
    names, seen = [], {}
    for j, v in enumerate(raw.iloc[h].tolist()):
        n = str(v).strip() if pd.notna(v) and str(v).strip() else f"col_{j}"
        n = re.sub(r"\s+", " ", n)
        if n in seen:
            seen[n] += 1
            n = f"{n}_{seen[n]}"
        else:
            seen[n] = 0
        names.append(n)
    df = raw.iloc[h + 1:].copy()
    df.columns = names
    return df.dropna(how="all").reset_index(drop=True)


@st.cache_data(show_spinner=False)
def load_table_bytes(raw_bytes: bytes, file_name: str, selected_sheet: str | None = None) -> pd.DataFrame:
    if not raw_bytes:
        return pd.DataFrame()
    if file_name.lower().endswith(".csv"):
        for enc in ("utf-8-sig", "cp1250", "latin-1"):
            try:
                raw = pd.read_csv(io.BytesIO(raw_bytes), header=None, sep=None, engine="python", encoding=enc)
                return normalize_df_columns(raw)
            except Exception:
                continue
        return pd.read_csv(io.BytesIO(raw_bytes))
    xls = pd.ExcelFile(io.BytesIO(raw_bytes))
    sheet = selected_sheet if selected_sheet in xls.sheet_names else xls.sheet_names[0]
    for eng in (None, "openpyxl", "calamine", "xlrd"):
        try:
            if eng is None:
                raw = pd.read_excel(xls, sheet_name=sheet, header=None)
            else:
                raw = pd.read_excel(io.BytesIO(raw_bytes), sheet_name=sheet, header=None, engine=eng)
            return normalize_df_columns(raw)
        except Exception:
            continue
    return pd.DataFrame()


def load_table(file, label_prefix: str, selected_sheet: str | None = None) -> pd.DataFrame:
    if not file:
        return pd.DataFrame()
    df = load_table_bytes(file.getvalue(), file.name, selected_sheet)
    if df.empty:
        st.warning(f"Nu am putut citi fișierul '{file.name}'.")
    return df


@st.cache_data(show_spinner=False)
def get_excel_sheet_names(raw_bytes: bytes) -> list[str]:
    try:
        return pd.ExcelFile(io.BytesIO(raw_bytes)).sheet_names
    except Exception:
        return []


def choose_sheet_if_excel(file, label_prefix: str) -> str | None:
    if not file or file.name.lower().endswith(".csv"):
        return None
    sheets = get_excel_sheet_names(file.getvalue())
    if len(sheets) <= 1:
        return sheets[0] if sheets else None
    return st.selectbox(
        f"{label_prefix} — alege foaia din '{file.name}'",
        sheets,
        key=f"sheet_{label_prefix}_{file.name}",
    )


RO_MONTHS = {
    "ianuarie": 1, "februarie": 2, "martie": 3, "aprilie": 4, "mai": 5, "iunie": 6,
    "iulie": 7, "august": 8, "septembrie": 9, "octombrie": 10, "noiembrie": 11, "decembrie": 12,
}


def parse_sheet_date_label(sheet_name: str, date_label, default_year: int) -> pd.Timestamp:
    m_sheet = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", str(sheet_name or "").strip())
    if m_sheet:
        d, m = int(m_sheet.group(1)), int(m_sheet.group(2))
        return pd.Timestamp(year=default_year, month=m, day=d)
    txt = norm(date_label or "")
    m_ro = re.search(r"(\d{1,2})\s+(ianuarie|februarie|martie|aprilie|mai|iunie|iulie|august|septembrie|octombrie|noiembrie|decembrie)(?:\s+(\d{4}))?", txt)
    if m_ro:
        d = int(m_ro.group(1))
        m = RO_MONTHS[m_ro.group(2)]
        y = int(m_ro.group(3)) if m_ro.group(3) else default_year
        return pd.Timestamp(year=y, month=m, day=d)
    return pd.NaT


@st.cache_data(show_spinner=False)
def load_cash_register_bytes(
    raw_bytes: bytes,
    file_name: str,
    start_iso: str,
    end_iso: str,
    ignore_filter: bool,
    default_year: int,
) -> tuple[pd.DataFrame, float, float]:
    if not raw_bytes:
        return pd.DataFrame(), 0.0, 0.0
    if not file_name.lower().endswith((".xlsx", ".xls")):
        return load_table_bytes(raw_bytes, file_name), 0.0, 0.0

    try:
        xls = pd.ExcelFile(io.BytesIO(raw_bytes))
    except Exception:
        return pd.DataFrame(), 0.0, 0.0

    ts_start = pd.Timestamp(start_iso) if start_iso else None
    ts_end = (pd.Timestamp(end_iso) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)) if end_iso else None

    all_rows = []
    sold_start_found = 0.0
    sold_end_found = 0.0
    has_start = False

    daily_sheets = [s for s in xls.sheet_names if re.fullmatch(r"\d{1,2}\.\d{1,2}", s.strip())]
    sheets_to_read = daily_sheets if daily_sheets else xls.sheet_names

    if daily_sheets:
        for s in daily_sheets:
            try:
                raw_ws = pd.read_excel(xls, sheet_name=s, header=None)
            except Exception:
                continue
            if raw_ws.shape[0] < 6 or raw_ws.shape[1] < 6:
                continue

            date_label = raw_ws.iloc[2, 0] if raw_ws.shape[0] > 2 else None
            dt_val = parse_sheet_date_label(s, date_label, default_year)

            if not ignore_filter and pd.notna(dt_val) and ts_start is not None and ts_end is not None:
                if not (ts_start <= dt_val <= ts_end):
                    continue

            sold_prev_cell = parse_amount(raw_ws.iloc[4, 4]) if raw_ws.shape[0] > 4 else 0.0
            sold_final_cell = parse_amount(raw_ws.iloc[31, 4]) if raw_ws.shape[0] > 31 else 0.0

            if not has_start and sold_prev_cell != 0.0:
                sold_start_found = sold_prev_cell
                has_start = True
            if sold_final_cell != 0.0:
                sold_end_found = sold_final_cell

            max_r = min(30, raw_ws.shape[0])
            for r in range(5, max_r):
                nrc = raw_ws.iloc[r, 0]
                act = raw_ws.iloc[r, 1]
                anexa = raw_ws.iloc[r, 2]
                expl = raw_ws.iloc[r, 3]
                inc = parse_amount(raw_ws.iloc[r, 4])
                pla = abs(parse_amount(raw_ws.iloc[r, 5]))

                act_s = "" if pd.isna(act) else str(act).strip()
                anexa_s = "" if pd.isna(anexa) else str(anexa).strip()
                expl_s = "" if pd.isna(expl) else str(expl).strip()

                if act_s or anexa_s or expl_s or inc != 0.0 or pla != 0.0:
                    all_rows.append(
                        {
                            "Foaie": s,
                            "Data": dt_val,
                            "Nr_crt": "" if pd.isna(nrc) else nrc,
                            "Nr_act_casa": act_s,
                            "Anexa": anexa_s,
                            "Explicatii": expl_s,
                            "Incasari": inc,
                            "Plati": pla,
                        }
                    )
    else:
        for s in sheets_to_read:
            df_t = load_table_bytes(raw_bytes, file_name, s)
            if not df_t.empty:
                df_t.insert(0, "Foaie", s)
                all_rows.extend(df_t.to_dict(orient="records"))

    return pd.DataFrame(all_rows), sold_start_found, sold_end_found


@st.cache_data(show_spinner=False)
def analyze_cash_register(
    df_reg: pd.DataFrame,
    nonv_kws_txt: str,
    dif_mon_kws_txt: str,
    tips_dp_kws_txt: str,
    manual_exp_cat_map: dict,
    exp_rules: dict,
    exclude_tips_dp: bool = False,
) -> dict:
    res = {
        "randuri": 0,
        "incasari_reg": 0.0,
        "plati_reg": 0.0,
        "monetar_reg": 0.0,
        "nonvanzare_reg": 0.0,
        "diferente_monetar_reg": 0.0,
        "tips_platit_reg": 0.0,
        "avans_lichidare_reg": 0.0,
        "taxe_bugete_reg": 0.0,
        "cheltuieli_pe_categorie": {k: 0.0 for k in CATEGORII_CHELTUIELI},
        "tabel_clasificat": pd.DataFrame(),
        "tabel_plati": pd.DataFrame(),
        "tabel_tips_dp": pd.DataFrame(),
    }
    if df_reg.empty:
        return res

    work = df_reg.copy()
    nonv_kws = kw_list(nonv_kws_txt)
    dif_kws = kw_list(dif_mon_kws_txt)
    tips_kws = kw_list(tips_dp_kws_txt)
    g_rules_kw = {k: kw_list(v) for k, v in exp_rules.items()}

    if {"Incasari", "Plati"}.issubset(work.columns):
        detalii_row = (
            work.get("Anexa", pd.Series("", index=work.index)).fillna("").astype(str)
            + " | "
            + work.get("Explicatii", pd.Series("", index=work.index)).fillna("").astype(str)
            + " | "
            + work.get("Nr_act_casa", pd.Series("", index=work.index)).fillna("").astype(str)
        ).str.strip(" |")
        inc_clean = work["Incasari"].map(parse_amount)
        pla_clean = work["Plati"].map(parse_amount).abs()
    else:
        cols = list(work.columns)
        nc = {c: norm(c) for c in cols}
        text_cols = [c for c in cols if not any(k in nc[c] for k in ("data", "date", "zi", "sold", "debit", "credit", "incas", "plat", "suma", "valoare"))]
        detalii_row = work[text_cols].fillna("").astype(str).agg(" ".join, axis=1) if text_cols else pd.Series("", index=work.index)
        inc_col = next((c for c in cols if any(k in nc[c] for k in ("incas", "credit"))), None)
        pla_col = next((c for c in cols if any(k in nc[c] for k in ("plat", "debit"))), None)
        inc_clean = work[inc_col].map(parse_amount) if inc_col else pd.Series(0.0, index=work.index)
        pla_clean = work[pla_col].map(parse_amount).abs() if pla_col else pd.Series(0.0, index=work.index)

    work["_Detalii_reg"] = detalii_row
    work["_Incasare_reg"] = inc_clean
    work["_Plata_reg"] = pla_clean

    monetar_total = 0.0
    nonv_total = 0.0
    dif_mon_total = 0.0
    tips_dp_total = 0.0
    avans_lich_total = 0.0
    taxe_bugete_total = 0.0

    tip_rand = []
    cat_chelt_list = []
    cheie_reg_list = []
    is_tips_dp_list = []

    for idx, txt_raw in enumerate(work["_Detalii_reg"]):
        t = norm(txt_raw)
        i_v = float(work["_Incasare_reg"].iloc[idx])
        p_v = float(work["_Plata_reg"].iloc[idx])
        foaie_s = str(work.get("Foaie", pd.Series("", index=work.index)).iloc[idx])
        key_r = f"{foaie_s} | {p_v:.2f} | {i_v:.2f} | {txt_raw[:85]}"
        cheie_reg_list.append(key_r)

        is_dif_mon = has_kw(t, dif_kws)
        is_nonv = (i_v > 0) and (not is_dif_mon) and has_kw(t, nonv_kws)
        is_mon = (i_v > 0) and not is_nonv
        is_tip_dp = (p_v > 0) and has_kw(t, tips_kws)
        is_tips_dp_list.append(is_tip_dp)

        if is_tip_dp:
            tips_dp_total += p_v

        if i_v > 0 and is_dif_mon:
            dif_mon_total += i_v
            tip_rand.append("Diferență / Eroare Monetar (+)")
        elif i_v > 0 and is_nonv:
            nonv_total += i_v
            tip_rand.append("Încasare non-vânzare (exclusă)")
        elif i_v > 0 and is_mon:
            monetar_total += i_v
            tip_rand.append("Monetar / Încasare (+)")
        elif p_v > 0:
            if is_dif_mon:
                dif_mon_total -= p_v
                tip_rand.append("Diferență / Eroare Monetar (-)")
            elif is_tip_dp:
                tip_rand.append("Dispoziție de plată — Bacșiș")
            else:
                tip_rand.append("Plată")
        elif i_v > 0:
            tip_rand.append("Încasare")
        else:
            tip_rand.append("Alt / Info")

        if p_v > 0:
            chosen_c = manual_exp_cat_map.get(key_r)
            if chosen_c not in CATEGORII_CHELTUIELI:
                chosen_c = classify_expense_text(txt_raw, g_rules_kw)
            if is_tip_dp and exclude_tips_dp:
                chosen_c = "Bacșiș (DP) — exclus din cheltuieli"
            cat_chelt_list.append(chosen_c)

            if any(k in t for k in ("avans", "lichidare")):
                avans_lich_total += p_v
            if chosen_c == "Taxe & Bugete":
                taxe_bugete_total += p_v
        else:
            cat_chelt_list.append("-")

    work["_Cheie_Reg"] = cheie_reg_list
    work["_Tip_Registru"] = tip_rand
    work["_Categorie_Cheltuiala"] = cat_chelt_list
    work["_Is_Tips_DP"] = is_tips_dp_list

    chelt_pe_cat = {k: 0.0 for k in CATEGORII_CHELTUIELI}
    for idx, p_v in enumerate(work["_Plata_reg"]):
        if float(p_v) > 0:
            cc = cat_chelt_list[idx]
            if cc in chelt_pe_cat:
                chelt_pe_cat[cc] += float(p_v)

    df_plati = work[work["_Plata_reg"] > 0].copy()
    df_tips_dp = work[work["_Is_Tips_DP"]].copy()

    res["randuri"] = len(work)
    res["incasari_reg"] = float(work["_Incasare_reg"].sum())
    res["plati_reg"] = float(work["_Plata_reg"].sum())
    res["monetar_reg"] = float(monetar_total)
    res["nonvanzare_reg"] = float(nonv_total)
    res["diferente_monetar_reg"] = float(dif_mon_total)
    res["tips_platit_reg"] = float(tips_dp_total)
    res["avans_lichidare_reg"] = float(avans_lich_total)
    res["taxe_bugete_reg"] = float(taxe_bugete_total)
    res["cheltuieli_pe_categorie"] = chelt_pe_cat
    res["tabel_clasificat"] = work
    res["tabel_plati"] = df_plati
    res["tabel_tips_dp"] = df_tips_dp
    return res


@st.cache_data(show_spinner=False)
def parse_tips_report_bytes(raw_bytes: bytes, file_name: str, selected_sheet: str | None = None) -> pd.DataFrame:
    cols_out = ["Ospatar", "Bacsis_Marcat", "Impozit_10pct", "Bacsis_Net_Ospatar"]
    if not raw_bytes:
        return pd.DataFrame(columns=cols_out)

    if file_name.lower().endswith(".csv"):
        df_csv = load_table_bytes(raw_bytes, file_name, selected_sheet)
        if df_csv.empty:
            return pd.DataFrame(columns=cols_out)
        cols = list(df_csv.columns)
        nc = {c: norm(c) for c in cols}
        waiter_col = next((c for c in cols if any(k in nc[c] for k in ("ospatar", "chelner", "server", "angajat", "nume", "operator", "user"))), cols[0])
        tip_col = next((c for c in cols if any(k in nc[c] for k in ("bacsis", "tips", "value", "suma", "valoare", "total"))), cols[-1])
        agg = df_csv.groupby(waiter_col, as_index=False)[tip_col].apply(lambda s: sum(parse_amount(x) for x in s))
        agg.columns = ["Ospatar", "Bacsis_Marcat"]
        agg = agg[agg["Bacsis_Marcat"] > 0]
        if agg.empty:
            return pd.DataFrame(columns=cols_out)
        agg["Impozit_10pct"] = (agg["Bacsis_Marcat"] * TIPS_TAX_RATE).round(2)
        agg["Bacsis_Net_Ospatar"] = (agg["Bacsis_Marcat"] - agg["Impozit_10pct"]).round(2)
        return agg.sort_values("Bacsis_Marcat", ascending=False).reset_index(drop=True)

    xls = pd.ExcelFile(io.BytesIO(raw_bytes))
    sheet = selected_sheet if selected_sheet in xls.sheet_names else xls.sheet_names[0]
    df_raw = pd.read_excel(xls, sheet_name=sheet, header=None)
    if df_raw.empty:
        return pd.DataFrame(columns=cols_out)

    header_idx = None
    value_col = 3
    for i in range(min(25, len(df_raw))):
        row_vals = [norm(x) for x in df_raw.iloc[i].tolist() if pd.notna(x) and str(x).strip() != ""]
        if "user name" in row_vals and "value" in row_vals:
            header_idx = i
            for c_idx, cell_v in enumerate(df_raw.iloc[i].tolist()):
                if norm(cell_v) == "value":
                    value_col = c_idx
            break

    if header_idx is not None:
        skip_exact = {
            "user name", "#", "value", "card", "cash", "numerar", "virament",
            "voucher", "bonuri", "protocol", "total:", "total", "grand total",
            "subtotal", "end of report", "webreports", "powered by", "service charge",
        }
        op_totals = {}
        current_op = None
        current_sub = 0.0

        for r_idx in range(header_idx + 1, len(df_raw)):
            row = df_raw.iloc[r_idx]
            c0_raw = row.iloc[0] if len(row) > 0 else None
            c1_raw = row.iloc[1] if len(row) > 1 else None
            c_val_raw = row.iloc[value_col] if len(row) > value_col else None

            c0 = str(c0_raw).strip() if pd.notna(c0_raw) and str(c0_raw).strip() != "" else ""
            n0 = norm(c0)
            v_col = parse_amount(c_val_raw)
            v_c1 = parse_amount(c1_raw)

            if not c0:
                continue
            if n0 in skip_exact or n0.startswith("total") or n0.startswith("z:") or "powered by" in n0 or "the report centralizes" in n0:
                if n0.startswith("total") and current_op and current_op not in op_totals and current_sub > 0:
                    op_totals[current_op] = current_sub
                continue

            if n0 in ("card", "virament", "cash", "numerar"):
                if current_op:
                    current_sub += v_c1
                continue

            op_total_val = v_col
            if op_total_val == 0.0 and len(row) > 2:
                v_c2 = parse_amount(row.iloc[2])
                if v_c2 != 0.0:
                    op_total_val = v_c2

            if current_op is not None and current_op not in op_totals and current_sub > 0:
                op_totals[current_op] = current_sub

            current_op = c0
            current_sub = 0.0
            if op_total_val > 0:
                op_totals[current_op] = float(op_total_val)

        if current_op is not None and current_op not in op_totals and current_sub > 0:
            op_totals[current_op] = current_sub

        rows_out = []
        for op, brut in op_totals.items():
            if brut > 0:
                imp = round(brut * TIPS_TAX_RATE, 2)
                net = round(brut - imp, 2)
                rows_out.append({
                    "Ospatar": op,
                    "Bacsis_Marcat": round(brut, 2),
                    "Impozit_10pct": imp,
                    "Bacsis_Net_Ospatar": net,
                })
        res_df = pd.DataFrame(rows_out, columns=cols_out)
        if not res_df.empty:
            return res_df.sort_values("Bacsis_Marcat", ascending=False).reset_index(drop=True)
        return pd.DataFrame(columns=cols_out)

    df_t = load_table_bytes(raw_bytes, file_name, selected_sheet)
    if df_t.empty:
        return pd.DataFrame(columns=cols_out)
    cols = list(df_t.columns)
    nc = {c: norm(c) for c in cols}
    waiter_col = next((c for c in cols if any(k in nc[c] for k in ("ospatar", "chelner", "server", "angajat", "nume", "operator", "user"))), cols[0])
    tip_col = next((c for c in cols if any(k in nc[c] for k in ("bacsis", "tips", "suma", "valoare", "total", "net", "brut"))), cols[-1])
    rows = []
    for _, r in df_t.iterrows():
        w_name = str(r.get(waiter_col, "")).strip()
        val = parse_amount(r.get(tip_col, 0.0))
        if w_name and norm(w_name) not in ("total", "grand total", "subtotal") and val != 0.0:
            rows.append({"Ospatar": w_name, "Bacsis_Marcat": float(val)})
    if not rows:
        return pd.DataFrame(columns=cols_out)
    agg = pd.DataFrame(rows).groupby("Ospatar", as_index=False)["Bacsis_Marcat"].sum()
    agg["Impozit_10pct"] = (agg["Bacsis_Marcat"] * TIPS_TAX_RATE).round(2)
    agg["Bacsis_Net_Ospatar"] = (agg["Bacsis_Marcat"] - agg["Impozit_10pct"]).round(2)
    return agg.sort_values("Bacsis_Marcat", ascending=False).reset_index(drop=True)


def has_word(tok: str, text: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(tok) + r"(?![a-z0-9])", text) is not None


def match_tips_paid_per_waiter(df_tips: pd.DataFrame, df_tips_dp: pd.DataFrame) -> pd.DataFrame:
    if df_tips.empty:
        return pd.DataFrame(
            columns=[
                "Ospatar",
                "Bacsis_Marcat",
                "Impozit_10pct_Stat",
                "Bacsis_Net_Cuvenit",
                "Platit_Registru_DP",
                "Diferenta_Net_vs_Platit",
            ]
        )

    out = df_tips.copy()
    paid_map = {w: 0.0 for w in out["Ospatar"]}
    unmatched_paid = 0.0

    if not df_tips_dp.empty:
        for _, r in df_tips_dp.iterrows():
            det = norm(r.get("_Detalii_reg", ""))
            amt = float(r.get("_Plata_reg", 0.0))
            matched_w = None
            partial = []
            for w in out["Ospatar"]:
                w_tokens = [tok for tok in norm(w).split() if len(tok) >= 3]
                if not w_tokens:
                    continue
                if all(has_word(tok, det) for tok in w_tokens):
                    matched_w = w
                    break
                if any(has_word(tok, det) for tok in w_tokens):
                    partial.append(w)
            if matched_w is None and len(partial) == 1:
                matched_w = partial[0]
            if matched_w is not None:
                paid_map[matched_w] = paid_map.get(matched_w, 0.0) + amt
            else:
                unmatched_paid += amt

    out["Platit_Registru_DP"] = out["Ospatar"].map(lambda w: paid_map.get(w, 0.0))
    out["Diferenta_Net_vs_Platit"] = out["Bacsis_Net_Ospatar"] - out["Platit_Registru_DP"]

    if unmatched_paid > 0:
        out = pd.concat(
            [
                out,
                pd.DataFrame(
                    [
                        {
                            "Ospatar": "DP Bacșiș (nealocat nominal)",
                            "Bacsis_Marcat": 0.0,
                            "Impozit_10pct": 0.0,
                            "Bacsis_Net_Ospatar": 0.0,
                            "Platit_Registru_DP": unmatched_paid,
                            "Diferenta_Net_vs_Platit": -unmatched_paid,
                        }
                    ]
                ),
            ],
            ignore_index=True,
        )

    return out.rename(
        columns={
            "Impozit_10pct": "Impozit_10pct_Stat",
            "Bacsis_Net_Ospatar": "Bacsis_Net_Cuvenit",
        }
    )


def find_header_row(raw: pd.DataFrame) -> int:
    for i in range(min(40, len(raw))):
        row = " ".join(norm(x) for x in raw.iloc[i].tolist() if pd.notna(x))
        if "data" in row and any(k in row for k in ("debit", "credit", "suma", "valoare", "amount")):
            return i
    return 0


def raw_to_table(raw: pd.DataFrame) -> pd.DataFrame:
    if raw.empty:
        return raw
    h = find_header_row(raw)
    names, seen = [], {}
    for j, v in enumerate(raw.iloc[h].tolist()):
        n = str(v).strip() if pd.notna(v) and str(v).strip() else f"col_{j}"
        n = re.sub(r"\s+", " ", n)
        if n in seen:
            seen[n] += 1
            n = f"{n}_{seen[n]}"
        else:
            seen[n] = 0
        names.append(n)
    df = raw.iloc[h + 1:].copy()
    df.columns = names
    return df.dropna(how="all").reset_index(drop=True)


@st.cache_data(show_spinner=False)
def read_and_prepare_bank_bytes(
    raw_bytes: bytes, file_name: str, only_current_month: bool, year: int, month: int
) -> tuple[pd.DataFrame, str]:
    name = file_name.lower()
    if name.endswith(".pdf"):
        try:
            import pdfplumber
        except ImportError:
            return pd.DataFrame(), f"{file_name}: pentru PDF instalează pdfplumber (sau exportă în Excel/CSV)."
        rows = []
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for page in pdf.pages:
                for tb in page.extract_tables():
                    rows.extend(tb)
        raw = pd.DataFrame(rows)
    elif name.endswith(".csv"):
        raw = pd.DataFrame()
        for enc in ("utf-8-sig", "cp1250", "latin-1"):
            try:
                raw = pd.read_csv(io.BytesIO(raw_bytes), sep=None, engine="python", header=None, dtype=str, encoding=enc)
                break
            except Exception:
                continue
    else:
        raw = pd.read_excel(io.BytesIO(raw_bytes), header=None, sheet_name=0)

    df = raw_to_table(raw)
    if df.empty:
        return pd.DataFrame(), f"{file_name}: fișier gol sau necitit."
    cols = list(df.columns)
    nc = {c: norm(c) for c in cols}
    date_col = next((c for c in cols if "data" in nc[c]), None)
    deb = next((c for c in cols if any(k in nc[c] for k in ("debit", "retras", "plati"))), None)
    cre = next((c for c in cols if any(k in nc[c] for k in ("credit", "depus", "incasari"))), None)
    amt = None
    if not (deb and cre):
        amt = next((c for c in cols if any(k in nc[c] for k in ("suma", "valoare", "amount"))), None)
    if not ((deb and cre) or amt):
        return pd.DataFrame(), f"{file_name}: nu am găsit coloanele Debit/Credit sau Sumă."

    if deb and cre:
        credit = df[cre].map(parse_amount).abs()
        debit = df[deb].map(parse_amount).abs()
    else:
        v = df[amt].map(parse_amount)
        credit, debit = v.clip(lower=0), (-v).clip(lower=0)

    skip = {date_col, deb, cre, amt}
    text_cols = [c for c in cols if c not in skip and not any(k in nc[c] for k in ("sold", "balanta", "balance"))]
    detalii = df[text_cols].fillna("").astype(str).agg(" ".join, axis=1).str.replace(r"\s+", " ", regex=True).str.strip()

    out = pd.DataFrame({"Data": pd.NaT, "Detalii": detalii, "Credit": credit, "Debit": debit, "Sursa": file_name})
    if date_col:
        out["Data"] = pd.to_datetime(df[date_col], errors="coerce", dayfirst=True)
        if out["Data"].notna().any():
            out = out[out["Data"].notna()]
            if only_current_month:
                out = out[(out["Data"].dt.year == year) & (out["Data"].dt.month == month)]
    out = out[(out["Credit"] > 0) | (out["Debit"] > 0)]
    return out.reset_index(drop=True), ""


def dedupe_bank_rows(bank: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Elimină tranzacțiile apărute în mai multe extrase suprapuse; păstrează repetările reale din același fișier."""
    if bank.empty:
        return bank, 0
    key = ["Data", "Detalii", "Credit", "Debit"]
    tmp = bank.copy()
    tmp["_n"] = tmp.groupby(key + ["Sursa"], dropna=False).cumcount()
    out = tmp.drop_duplicates(subset=key + ["_n"]).drop(columns="_n").reset_index(drop=True)
    return out, len(bank) - len(out)


@st.cache_data(show_spinner=False)
def classify_bank(bank: pd.DataFrame, rules: dict, ibans_tuple: tuple[str, ...]) -> pd.DataFrame:
    if bank.empty:
        return bank.assign(Categorie=pd.Series(dtype=str))
    kw = {k: kw_list(v) for k, v in rules.items()}
    ibans = [re.sub(r"\s+", "", i).upper() for i in ibans_tuple if i.strip()]

    def cat(row) -> str:
        t = norm(row["Detalii"])
        t_iban = re.sub(r"\s+", "", t).upper()
        if any(i in t_iban for i in ibans) or has_kw(t, kw.get("Transfer intern", [])):
            return "Transfer intern"
        if row["Credit"] > 0:
            if has_kw(t, kw.get("Diferente monetar", [])):
                return "Diferente monetar"
            for k in ("Bolt", "Wolt", "Glovo", "Returo", "Card"):
                if has_kw(t, kw.get(k, [])):
                    return k
            return "Alte încasări"
        return "Plăți"

    out = bank.copy()
    out["Categorie"] = out.apply(cat, axis=1)
    return out


@st.cache_data(show_spinner=False)
def classify_bank_expenses(
    bank: pd.DataFrame, exp_rules: dict, manual_exp_map: dict
) -> pd.DataFrame:
    if bank.empty:
        return pd.DataFrame(columns=["Cheie_Cheltuiala", "Data", "Sursa", "Detalii", "Suma_lei", "Categorie_Cheltuiala", "Tip_Buget_Taxa"])

    rules_kw = {k: kw_list(v) for k, v in exp_rules.items()}
    exp_df = bank[(bank["Debit"] > 0) & (bank["Categorie"] != "Transfer intern")].copy()
    if exp_df.empty:
        return pd.DataFrame(columns=["Cheie_Cheltuiala", "Data", "Sursa", "Detalii", "Suma_lei", "Categorie_Cheltuiala", "Tip_Buget_Taxa"])

    cats, keys, tax_types = [], [], []
    for _, row in exp_df.iterrows():
        dt_s = str(pd.to_datetime(row["Data"], errors="coerce"))[:10]
        det_s = str(row.get("Detalii", ""))
        deb_v = float(row.get("Debit", 0.0))
        key_c = f"{dt_s} | {deb_v:.2f} | {det_s[:90]}"
        keys.append(key_c)

        if key_c in manual_exp_map and manual_exp_map[key_c] in CATEGORII_CHELTUIELI:
            c_chosen = manual_exp_map[key_c]
        else:
            c_chosen = classify_expense_text(det_s, rules_kw)
        cats.append(c_chosen)
        tax_types.append(classify_tax_detail(det_s) if c_chosen == "Taxe & Bugete" else "-")

    exp_df["Cheie_Cheltuiala"] = keys
    exp_df["Suma_lei"] = exp_df["Debit"].map(parse_amount).abs()
    exp_df["Categorie_Cheltuiala"] = cats
    exp_df["Tip_Buget_Taxa"] = tax_types
    return exp_df[["Cheie_Cheltuiala", "Data", "Sursa", "Detalii", "Suma_lei", "Categorie_Cheltuiala", "Tip_Buget_Taxa"]]


def summarize_bank(bank: pd.DataFrame) -> dict:
    s = {k: 0.0 for k in CATEGORII_INCASARI_BANCARE}
    s.update({"intern_in": 0.0, "intern_out": 0.0, "plati": 0.0})
    if bank.empty:
        return s
    for k in CATEGORII_INCASARI_BANCARE:
        s[k] = float(bank.loc[bank["Categorie"] == k, "Credit"].sum())
    s["intern_in"] = float(bank.loc[bank["Categorie"] == "Transfer intern", "Credit"].sum())
    s["intern_out"] = float(bank.loc[bank["Categorie"] == "Transfer intern", "Debit"].sum())
    s["plati"] = float(bank.loc[bank["Categorie"] == "Plăți", "Debit"].sum())
    return s


def style_sheet(ws, bold_rows: set | None = None) -> None:
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    thin = Side(style="thin", color="BFBFBF")
    fill = PatternFill("solid", fgColor="1F4E78")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = fill
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.border = Border(top=thin, bottom=thin, left=thin, right=thin)
            if isinstance(c.value, float):
                c.number_format = "#,##0.00"
            elif hasattr(c.value, "year"):
                c.number_format = "DD.MM.YYYY"
        if bold_rows and row[0].value in bold_rows:
            for c in row:
                c.font = Font(bold=True)
                c.fill = PatternFill("solid", fgColor="DDEBF7")
    for i, col in enumerate(ws.columns, start=1):
        width = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 12), 70)
    ws.freeze_panes = "A2"
    if ws.max_row > 1 and ws.max_column > 1:
        ws.auto_filter.ref = ws.dimensions


@st.cache_data(show_spinner=False)
def build_excel_cached(
    summary_rows: list,
    df_comp_inc: pd.DataFrame,
    df_chelt_cat: pd.DataFrame,
    df_tips_comp: pd.DataFrame,
    df_tax_breakdown: pd.DataFrame,
    df_xml_global: pd.DataFrame,
    bank: pd.DataFrame,
    df_bank_exp: pd.DataFrame,
    df_reg: pd.DataFrame,
    df_history: pd.DataFrame,
) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame(summary_rows, columns=["Indicator", "Valoare (lei)", "% din Vânzare"]).to_excel(xw, sheet_name="Panou Global", index=False)

        def sheet(name, d):
            d = d.copy()
            if "Data" in d.columns:
                d["Data"] = pd.to_datetime(d["Data"], errors="coerce").dt.date
            d.to_excel(xw, sheet_name=name[:31], index=False)

        if not df_comp_inc.empty:
            sheet("Vanzari vs Incasari", df_comp_inc)
        if not df_chelt_cat.empty:
            sheet("Cheltuieli Categorii", df_chelt_cat)
        if not df_tips_comp.empty:
            sheet("Tips Ospatari", df_tips_comp)
        if not df_tax_breakdown.empty:
            sheet("Taxe si Bugete", df_tax_breakdown)
        if not df_xml_global.empty:
            sheet("XML Global & Preturi", df_xml_global)
        if not df_bank_exp.empty:
            sheet("Cheltuieli Extras", df_bank_exp.drop(columns=["Cheie_Cheltuiala"], errors="ignore"))
        if not bank.empty:
            sheet("Extras Bancar", bank)
        if not df_reg.empty:
            sheet("Registru Casa", df_reg.drop(columns=["_Cheie_Reg"], errors="ignore"))
        if not df_history.empty:
            sheet("Globalizare Luni", df_history)

        bold = {r[0] for r in summary_rows if str(r[0]).isupper()}
        for ws in xw.book.worksheets:
            style_sheet(ws, bold if ws.title == "Panou Global" else None)
    return buf.getvalue()


if "saved_state" not in st.session_state:
    st.session_state.saved_state = load_saved_state()
if "active_section" not in st.session_state:
    st.session_state.active_section = "Panou Global"
if "sales_bundle" not in st.session_state:
    st.session_state.sales_bundle = load_saved_sales_bundle()
if "df_xml_persisted" not in st.session_state:
    st.session_state.df_xml_persisted = load_saved_xml()
if "xml_ref_prices" not in st.session_state:
    st.session_state.xml_ref_prices = load_xml_ref()
if "bank_exp_manual_map" not in st.session_state:
    st.session_state.bank_exp_manual_map = load_map_csv(BANK_EXP_CAT_CSV, "Cheie_Cheltuiala", "Categorie_Cheltuiala")
if "reg_exp_cat_manual_map" not in st.session_state:
    st.session_state.reg_exp_cat_manual_map = load_map_csv(REG_EXP_CAT_CSV, "Cheie_Reg", "Categorie_Cheltuiala")
if "history_luni" not in st.session_state:
    st.session_state.history_luni = load_history()

st_data = st.session_state.saved_state


def go_to_section(sec_name: str) -> None:
    st.session_state.active_section = sec_name


with st.sidebar:
    admin_pw = _secret("ADMIN_PASSWORD")
    if "admin_ok" not in st.session_state:
        st.session_state.admin_ok = admin_pw is None and _is_local()
    admin_ok = st.session_state.admin_ok

    with st.expander("🔒 Administrator (ștergere date)"):
        if admin_ok:
            st.success("Mod administrator activ.")
            reset_key = f"reset_confirm_{st.session_state.get('reset_n', 0)}"
            reset_confirm = st.checkbox("Confirm că vreau să șterg TOATE datele salvate", key=reset_key)
            if st.button("🧹 Golește tot (Reset complet)", width="stretch", disabled=not reset_confirm):
                reset_all_to_empty()
                st.session_state.reset_n = st.session_state.get("reset_n", 0) + 1
                st.rerun()
            if admin_pw is not None and st.button("Ieși din modul administrator", width="stretch"):
                st.session_state.admin_ok = False
                st.rerun()
        elif admin_pw is None:
            st.caption("ADMIN_PASSWORD nu este setată în Secrets — ștergerea datelor este dezactivată.")
        else:
            adm_try = st.text_input("Parola de administrator", type="password", key="adm_pw_input")
            if st.button("Autentificare administrator", width="stretch"):
                if hmac.compare_digest(adm_try.encode(), admin_pw.encode()):
                    st.session_state.admin_ok = True
                    st.rerun()
                else:
                    st.error("Parolă greșită.")

    st.header("Navigare")
    sec_choice = st.radio(
        "Secțiune activă",
        SECTIONS,
        index=SECTIONS.index(st.session_state.active_section) if st.session_state.active_section in SECTIONS else 0,
    )
    if sec_choice != st.session_state.active_section:
        st.session_state.active_section = sec_choice

    st.divider()
    st.header("Date Companie & Perioadă")
    companie_nume = st.text_input("Nume companie", value=str(st_data.get("companie_nume", "PAPAYA FOOD SRL")))
    companie_cui = st.text_input("CUI", value=str(st_data.get("companie_cui", "")))
    companie_locatie = st.text_input("Locație / Punct de lucru", value=str(st_data.get("companie_locatie", "Nuova Plate — ParkLake (Unit F139)")))
    companie_detalii = st.text_input("Alte detalii importante (IBAN / Contract / Note)", value=str(st_data.get("companie_detalii", "")))
    _years = list(range(DATE_INFO["year"] - 2, DATE_INFO["year"] + 1))
    an_analiza = st.selectbox(
        "Anul analizat", _years, index=_years.index(_DEF_Y) if _DEF_Y in _years else len(_years) - 1, key="an_analiza"
    )
    luna_analiza = st.selectbox(
        "Luna analizată",
        list(range(1, 13)),
        index=_DEF_M - 1,
        format_func=lambda m: f"{m:02d} — {RO_MONTHS_TITLE[m]}",
        key="luna_analiza",
    )
    luna_curenta = f"{an_analiza}-{luna_analiza:02d} ({RO_MONTHS_TITLE[luna_analiza]})"
    luna_first_day = datetime.date(an_analiza, luna_analiza, 1)
    _next_month = datetime.date(an_analiza + (luna_analiza == 12), luna_analiza % 12 + 1, 1)
    luna_last_day = _next_month - datetime.timedelta(days=1)
    reg_default_end = luna_last_day if luna_last_day < DATE_INFO["today"] else DATE_INFO["today"]

    st.divider()
    st.header("1. Rapoarte Vânzări ExpressSoft")
    sales_files = st.file_uploader(
        "Rapoarte Vânzări (.xls .xlsx)",
        type=["xls", "xlsx"],
        accept_multiple_files=True,
        key="sales_reports_uploader",
    )
    sc1, sc2 = st.columns(2)
    if sc1.button("Încarcă rapoartele", type="primary", width="stretch"):
        if sales_files:
            updated_b, warns = merge_sales_reports(sales_files, st.session_state.sales_bundle)
            for w in warns:
                st.warning(w)
            st.session_state.sales_bundle = updated_b
            save_sales_bundle_to_disk(updated_b)
            st.success(f"Vânzări actualizate: {updated_b['grand_total']:,.2f} lei")
        else:
            st.info("Selectează fișierele de vânzări.")

    if sc2.button("Resetează vânzări", width="stretch", disabled=not admin_ok):
        st.session_state.sales_bundle = empty_sales_bundle()
        if SALES_SAVED_JSON.exists():
            SALES_SAVED_JSON.unlink()
        st.info("Rapoartele de vânzări au fost resetate.")

    foloseste_vanzare_rapoarte = st.checkbox(
        "Preia vânzarea din rapoartele ExpressSoft",
        value=bool(st_data.get("foloseste_vanzare_rapoarte", True)),
    )

    st.header("2. Facturi XML (Referință & Prețuri)")
    xml_files = st.file_uploader(
        "Alege fișiere XML (.xml)",
        type=["xml"],
        accept_multiple_files=True,
        key="xml_uploader_batch",
    )
    col_b1, col_b2 = st.columns(2)
    if col_b1.button("Adaugă XML-urile", type="primary", width="stretch"):
        if xml_files:
            parsed_new, xml_comp_info, errs = parse_xml_files_with_progress(xml_files)
            for e in errs:
                st.warning(f"Sărit fișier cu eroare: {e}")
            if not parsed_new.empty:
                current_xml = st.session_state.df_xml_persisted
                if not current_xml.empty:
                    existing_names = set(current_xml["Fisier_XML"].astype(str))
                    parsed_new = parsed_new[~parsed_new["Fisier_XML"].astype(str).isin(existing_names)]
                    combined_xml = pd.concat([current_xml, parsed_new], ignore_index=True)
                else:
                    combined_xml = parsed_new
                st.session_state.df_xml_persisted = combined_xml
                save_xml_to_disk(combined_xml)

                updated_state = dict(st.session_state.saved_state)
                if xml_comp_info.get("nume"):
                    updated_state["companie_nume"] = xml_comp_info["nume"]
                if xml_comp_info.get("cui"):
                    updated_state["companie_cui"] = xml_comp_info["cui"]
                if xml_comp_info.get("adresa") and not str(updated_state.get("companie_detalii", "")).strip():
                    updated_state["companie_detalii"] = xml_comp_info["adresa"]
                st.session_state.saved_state = updated_state
                save_state_to_disk(updated_state)
                st.success(f"XML-uri încărcate: {combined_xml['Fisier_XML'].nunique()}")
                st.rerun()
        else:
            st.info("Selectează fișiere XML.")

    if col_b2.button("Șterge XML-urile", width="stretch", disabled=not admin_ok):
        st.session_state.df_xml_persisted = pd.DataFrame()
        if XML_SAVED_CSV.exists():
            XML_SAVED_CSV.unlink()
        st.info("XML-urile curente au fost șterse.")

    st.header("3. Registru de Casă")
    reg_file = st.file_uploader("Registru de casă (Excel / CSV)", type=["xlsx", "xls", "csv"])
    reg_start_date = st.date_input("Registru — de la data", value=luna_first_day, key=f"reg_from_{an_analiza}_{luna_analiza}")
    reg_end_date = st.date_input("Registru — până la data", value=reg_default_end, key=f"reg_to_{an_analiza}_{luna_analiza}")
    reg_ignore_filter = st.checkbox(
        "Afișează toate foile/rândurile din registru (fără filtru dată)",
        value=bool(st_data.get("reg_ignore_date_filter", False)),
    )
    foloseste_cheltuieli_registru_in_pnl = st.checkbox(
        "Include cheltuielile din Registru în calcul",
        value=bool(st_data.get("foloseste_cheltuieli_registru_in_pnl", True)),
    )
    reg_kw_nonvanzare = st.text_input(
        "Încasări din registru care NU sunt vânzare (retrageri, aport, împrumut)",
        value=str(st_data.get("reg_kw_nonvanzare", DEFAULT_STATE["reg_kw_nonvanzare"])),
        help="Rândurile cu aceste cuvinte nu intră în „monetar” și nu se compară cu vânzarea.",
    )
    reg_kw_diferente_monetar = st.text_input(
        "Cuvinte-cheie diferențe monetar",
        value=str(st_data.get("reg_kw_diferente_monetar", DEFAULT_STATE["reg_kw_diferente_monetar"])),
    )
    reg_kw_tips_dp = st.text_input(
        "Cuvinte-cheie dispoziții plată / bacșiș în registru",
        value=str(st_data.get("reg_kw_tips_dp", DEFAULT_STATE["reg_kw_tips_dp"])),
    )

    st.header("4. Raport Tips / Bacșiș Lunar (per Ospătar)")
    tips_file = st.file_uploader("Raport bacșiș ospătari (Excel / CSV)", type=["xlsx", "xls", "csv"], key="tips_uploader")
    tips_sheet = choose_sheet_if_excel(tips_file, "Tips")

    st.header("5. Extras Bancar")
    bank_files = st.file_uploader(
        "Extras(e) de cont (Excel / CSV / PDF)",
        type=["xlsx", "xls", "csv", "pdf"],
        accept_multiple_files=True,
        key="bank_uploader",
    )
    only_current_month = st.checkbox(f"Filtrează tranzacțiile din {luna_curenta}", value=True)
    foloseste_cheltuieli_extras_in_pnl = st.checkbox(
        "Include cheltuielile din Extras în calcul",
        value=bool(st_data.get("foloseste_cheltuieli_extras_in_pnl", True)),
    )
    own_ibans_txt = st.text_area("IBAN-uri conturi proprii (unul pe linie)", "")
    include_alte_in_incasat = st.checkbox(
        "Include „Alte încasări” bancare în încasat din vânzări",
        value=bool(st_data.get("include_alte_in_incasat", False)),
        help="Debifat: apar separat, ca intrări care nu sunt vânzare. Returo nu se include niciodată.",
    )
    tips_exclus_din_profit = st.checkbox(
        "Bacșișul (DP + impozit 10%) NU este în vânzări → exclude-l din cheltuieli/taxe",
        value=bool(st_data.get("tips_exclus_din_profit", False)),
    )

    st.divider()
    st.header("6. Ajustări, Salarii & Taxe")
    vanzare_totala_baza = st.number_input("Vânzare manuală / rezervă (lei)", min_value=0.0, value=float(st_data["vanzare_totala_baza"]), step=100.0)
    procent_lei = st.number_input("Ajustare procent vânzare (lei)", min_value=0.0, value=float(st_data["procent_lei"]), step=10.0)
    protocol_lei = st.number_input("Protocol (lei)", min_value=0.0, value=float(st_data["protocol_lei"]), step=10.0)
    aport_asociat_lei = st.number_input("Aport asociat (lei) — NU intră în vânzare/profit", min_value=0.0, value=float(st_data["aport_asociat_lei"]), step=100.0)

    salarii_extra_lei = st.number_input("Salarii / Avans / Lichidare suplimentar (lei)", min_value=0.0, value=float(st_data.get("salarii_extra_lei", 0.0)), step=100.0)
    suplimente_ture_lei = st.number_input("Suplimente ture (lei)", min_value=0.0, value=float(st_data.get("suplimente_ture_lei", 0.0)), step=50.0)
    plic_angajati_lei = st.number_input("Plic angajați (lei)", min_value=0.0, value=float(st_data.get("plic_angajati_lei", 0.0)), step=50.0)
    prime_angajati_lei = st.number_input("Prime angajați (lei)", min_value=0.0, value=float(st_data.get("prime_angajati_lei", 0.0)), step=50.0)

    chirie_extra_lei = st.number_input("Chirie suplimentară (lei)", min_value=0.0, value=float(st_data.get("chirie_extra_lei", 0.0)), step=100.0)
    chelt_extra_lei = st.number_input("Alte cheltuieli suplimentare (lei)", min_value=0.0, value=float(st_data.get("chelt_extra_lei", 0.0)), step=100.0)

    buget_local_manual_lei = st.number_input("Buget local / Taxe locale (lei)", min_value=0.0, value=float(st_data.get("buget_local_manual_lei", 0.0)), step=50.0)
    tva_manual_lei = st.number_input("TVA de plată / bugete (lei)", min_value=0.0, value=float(st_data.get("tva_manual_lei", 0.0)), step=50.0)
    cam_manual_lei = st.number_input("CAM (lei)", min_value=0.0, value=float(st_data.get("cam_manual_lei", 0.0)), step=50.0)
    alte_bugete_manual_lei = st.number_input("Alte bugete / taxe (lei)", min_value=0.0, value=float(st_data.get("alte_bugete_manual_lei", 0.0)), step=50.0)

    sold_start_casa = st.number_input("Sold inițial casă (lei)", value=float(st_data.get("sold_start_casa", 0.0)), step=10.0)
    curs_sursa_val = str(st_data.get("curs_sursa", f"Curs piață ({DATE_INFO['ro_short']})"))
    curs_valutar = st.number_input(
        f"Curs valutar EUR/RON ({curs_sursa_val})",
        min_value=0.1,
        value=float(st_data.get("curs_valutar", CURS_DEFAULT)),
        step=0.01,
        format="%.4f",
    )
    if st.button("🔄 Actualizează curs online", width="stretch"):
        rate_live, src_live = fetch_online_eur_ron(curs_valutar)
        updated_state = dict(st.session_state.saved_state)
        updated_state["curs_valutar"] = rate_live
        updated_state["curs_sursa"] = src_live
        st.session_state.saved_state = updated_state
        save_state_to_disk(updated_state)
        st.rerun()

    saved_bank_rules = {**DEFAULT_RULES, **(st_data.get("bank_rules") or {})}
    saved_exp_rules = {**DEFAULT_EXP_RULES, **(st_data.get("exp_rules") or {})}

    with st.expander("Reguli recunoaștere bancară"):
        rules = {k: st.text_area(k, v, key=f"rule_{k}") for k, v in saved_bank_rules.items()}
    with st.expander("Reguli încadrare cheltuieli (Registru & Extras)"):
        exp_rules = {k: st.text_area(f"Cuvinte-cheie {k}", v, key=f"exp_rule_{k}") for k, v in saved_exp_rules.items()}

    st.divider()
    bifa_salvare = st.checkbox("Salvează automat pe disc", value=True)
    if st.button("Salvează modificările", type="primary", width="stretch"):
        new_state = {
            "companie_nume": companie_nume,
            "companie_cui": companie_cui,
            "companie_locatie": companie_locatie,
            "companie_detalii": companie_detalii,
            "luna_curenta": luna_curenta,
            "foloseste_vanzare_rapoarte": foloseste_vanzare_rapoarte,
            "vanzare_totala_baza": vanzare_totala_baza,
            "procent_lei": procent_lei,
            "protocol_lei": protocol_lei,
            "aport_asociat_lei": aport_asociat_lei,
            "salarii_extra_lei": salarii_extra_lei,
            "suplimente_ture_lei": suplimente_ture_lei,
            "plic_angajati_lei": plic_angajati_lei,
            "prime_angajati_lei": prime_angajati_lei,
            "chirie_extra_lei": chirie_extra_lei,
            "chelt_extra_lei": chelt_extra_lei,
            "buget_local_manual_lei": buget_local_manual_lei,
            "tva_manual_lei": tva_manual_lei,
            "cam_manual_lei": cam_manual_lei,
            "alte_bugete_manual_lei": alte_bugete_manual_lei,
            "sold_start_casa": sold_start_casa,
            "curs_valutar": curs_valutar,
            "curs_sursa": curs_sursa_val,
            "foloseste_cheltuieli_extras_in_pnl": foloseste_cheltuieli_extras_in_pnl,
            "foloseste_cheltuieli_registru_in_pnl": foloseste_cheltuieli_registru_in_pnl,
            "reg_kw_nonvanzare": reg_kw_nonvanzare,
            "tips_exclus_din_profit": tips_exclus_din_profit,
            "include_alte_in_incasat": include_alte_in_incasat,
            "reg_kw_diferente_monetar": reg_kw_diferente_monetar,
            "reg_kw_tips_dp": reg_kw_tips_dp,
            "reg_ignore_date_filter": reg_ignore_filter,
            "bank_rules": rules,
            "exp_rules": exp_rules,
        }
        st.session_state.saved_state = new_state
        if bifa_salvare:
            save_state_to_disk(new_state)
            save_sales_bundle_to_disk(st.session_state.sales_bundle)
            if not st.session_state.df_xml_persisted.empty:
                save_xml_to_disk(st.session_state.df_xml_persisted)
            save_xml_ref(st.session_state.xml_ref_prices)
            save_map_csv(BANK_EXP_CAT_CSV, "Cheie_Cheltuiala", "Categorie_Cheltuiala", st.session_state.bank_exp_manual_map)
            save_map_csv(REG_EXP_CAT_CSV, "Cheie_Reg", "Categorie_Cheltuiala", st.session_state.reg_exp_cat_manual_map)
            save_history_to_disk(st.session_state.history_luni)
            st.success("Modificările au fost salvate.")


sb = st.session_state.sales_bundle
df_pay_sales = pd.DataFrame(sb.get("payments", []))
df_rev_sales = pd.DataFrame(sb.get("rev_centers", []))
df_dept_sales = pd.DataFrame(sb.get("departments", []))

df_xml = st.session_state.df_xml_persisted.copy()

if reg_file is not None:
    reg_loaded_df, reg_sold_start, reg_sold_end = load_cash_register_bytes(
        reg_file.getvalue(),
        reg_file.name,
        reg_start_date.isoformat(),
        reg_end_date.isoformat(),
        reg_ignore_filter,
        an_analiza,
    )
else:
    reg_loaded_df, reg_sold_start, reg_sold_end = pd.DataFrame(), 0.0, 0.0

if not reg_loaded_df.empty:
    if bifa_salvare:
        reg_loaded_df.to_csv(REG_SAVED_CSV, index=False)
    df_reg = reg_loaded_df
elif bifa_salvare and REG_SAVED_CSV.exists():
    df_reg = pd.read_csv(REG_SAVED_CSV)
else:
    df_reg = pd.DataFrame()

bank_parts, bank_errors = [], []
bank_dupes_removed = 0
for bf in bank_files or []:
    try:
        part, err = read_and_prepare_bank_bytes(
            bf.getvalue(), bf.name, only_current_month, an_analiza, luna_analiza
        )
    except Exception as ex:
        part, err = pd.DataFrame(), f"{bf.name}: {ex}"
    if err:
        bank_errors.append(err)
    if not part.empty:
        bank_parts.append(part)

if bank_parts:
    df_bank_all, bank_dupes_removed = dedupe_bank_rows(pd.concat(bank_parts, ignore_index=True))
    df_bank = classify_bank(df_bank_all, rules, tuple(own_ibans_txt.splitlines()))
    if bifa_salvare:
        df_bank.to_csv(BANK_SAVED_CSV, index=False)
elif bifa_salvare and BANK_SAVED_CSV.exists() and not bank_files:
    df_bank_raw = pd.read_csv(BANK_SAVED_CSV, parse_dates=["Data"])
    df_bank = classify_bank(df_bank_raw, rules, tuple(own_ibans_txt.splitlines()))
    df_bank.to_csv(BANK_SAVED_CSV, index=False)
else:
    df_bank = pd.DataFrame(columns=["Data", "Detalii", "Credit", "Debit", "Sursa", "Categorie"])

df_bank_exp = classify_bank_expenses(df_bank, exp_rules, st.session_state.bank_exp_manual_map)
rs = analyze_cash_register(
    df_reg,
    reg_kw_nonvanzare,
    reg_kw_diferente_monetar,
    reg_kw_tips_dp,
    st.session_state.reg_exp_cat_manual_map,
    exp_rules,
    tips_exclus_din_profit,
)

df_tips_new = parse_tips_report_bytes(tips_file.getvalue(), tips_file.name, tips_sheet) if tips_file is not None else pd.DataFrame()
if not df_tips_new.empty:
    if bifa_salvare:
        df_tips_new.to_csv(TIPS_SAVED_CSV, index=False)
    df_tips = df_tips_new
elif bifa_salvare and TIPS_SAVED_CSV.exists():
    df_tips = pd.read_csv(TIPS_SAVED_CSV)
else:
    df_tips = pd.DataFrame(columns=["Ospatar", "Bacsis_Marcat", "Impozit_10pct", "Bacsis_Net_Ospatar"])

df_tips_comp = match_tips_paid_per_waiter(df_tips, rs.get("tabel_tips_dp", pd.DataFrame()))
tot_tips_marcat = float(df_tips_comp["Bacsis_Marcat"].sum()) if not df_tips_comp.empty else 0.0
tot_tips_impozit_10 = float(df_tips_comp["Impozit_10pct_Stat"].sum()) if not df_tips_comp.empty else 0.0
tot_tips_net_cuvenit = float(df_tips_comp["Bacsis_Net_Cuvenit"].sum()) if not df_tips_comp.empty else 0.0
tot_tips_platit_dp = float(df_tips_comp["Platit_Registru_DP"].sum()) if not df_tips_comp.empty else float(rs.get("tips_platit_reg", 0.0))
dif_tips_net_vs_dp = tot_tips_net_cuvenit - tot_tips_platit_dp


def sum_bank_cat(cat_name: str) -> float:
    if df_bank_exp.empty or not foloseste_cheltuieli_extras_in_pnl:
        return 0.0
    return float(df_bank_exp.loc[df_bank_exp["Categorie_Cheltuiala"] == cat_name, "Suma_lei"].sum())


def sum_reg_cat(cat_name: str) -> float:
    if not foloseste_cheltuieli_registru_in_pnl:
        return 0.0
    return float(rs.get("cheltuieli_pe_categorie", {}).get(cat_name, 0.0))


tax_rows_detail = []
if not df_bank_exp.empty and foloseste_cheltuieli_extras_in_pnl:
    b_taxes = df_bank_exp[df_bank_exp["Categorie_Cheltuiala"] == "Taxe & Bugete"]
    for _, r in b_taxes.iterrows():
        tax_rows_detail.append({
            "Sursa": f"Extras ({r['Sursa']})",
            "Detalii": r["Detalii"],
            "Tip_Buget_Taxa": r["Tip_Buget_Taxa"],
            "Suma_lei": float(r["Suma_lei"]),
        })

if not rs["tabel_plati"].empty and foloseste_cheltuieli_registru_in_pnl:
    r_taxes = rs["tabel_plati"][rs["tabel_plati"]["_Categorie_Cheltuiala"] == "Taxe & Bugete"]
    for _, r in r_taxes.iterrows():
        tax_rows_detail.append({
            "Sursa": f"Registru ({r.get('Foaie', '')})",
            "Detalii": r.get("_Detalii_reg", ""),
            "Tip_Buget_Taxa": classify_tax_detail(r.get("_Detalii_reg", "")),
            "Suma_lei": float(r.get("_Plata_reg", 0.0)),
        })

if buget_local_manual_lei > 0:
    tax_rows_detail.append({"Sursa": "Input", "Detalii": "Buget local / Taxe locale", "Tip_Buget_Taxa": "Buget local", "Suma_lei": float(buget_local_manual_lei)})
if tva_manual_lei > 0:
    tax_rows_detail.append({"Sursa": "Input", "Detalii": "TVA", "Tip_Buget_Taxa": "TVA", "Suma_lei": float(tva_manual_lei)})
if tot_tips_impozit_10 > 0 and not tips_exclus_din_profit:
    tax_rows_detail.append({"Sursa": "Raport Tips (10%)", "Detalii": "Impozit bacșiș 10% virat la stat", "Tip_Buget_Taxa": "Impozit tips (10%)", "Suma_lei": float(tot_tips_impozit_10)})
if cam_manual_lei > 0:
    tax_rows_detail.append({"Sursa": "Input", "Detalii": "CAM", "Tip_Buget_Taxa": "CAM", "Suma_lei": float(cam_manual_lei)})
if alte_bugete_manual_lei > 0:
    tax_rows_detail.append({"Sursa": "Input", "Detalii": "Alte bugete / taxe", "Tip_Buget_Taxa": "Alte bugete / taxe", "Suma_lei": float(alte_bugete_manual_lei)})

df_tax_detail = pd.DataFrame(tax_rows_detail)


def sum_tax_type(t_name: str) -> float:
    if df_tax_detail.empty:
        return 0.0
    return float(df_tax_detail.loc[df_tax_detail["Tip_Buget_Taxa"] == t_name, "Suma_lei"].sum())


tax_buget_local = sum_tax_type("Buget local")
tax_tva = sum_tax_type("TVA")
tax_tips_10 = sum_tax_type("Impozit tips (10%)")
tax_cam = sum_tax_type("CAM")
tax_alte_bugete = sum_tax_type("Alte bugete / taxe")
total_taxe_bugete = float(df_tax_detail["Suma_lei"].sum()) if not df_tax_detail.empty else 0.0

avans_lichidare_total = float(rs.get("avans_lichidare_reg", 0.0))
ang_cat_reg_extras = sum_reg_cat("Angajați (Avans/Lichidare/Salarii)") + sum_bank_cat("Angajați (Avans/Lichidare/Salarii)")
total_cost_salarii = (
    max(avans_lichidare_total, ang_cat_reg_extras)
    + salarii_extra_lei
    + suplimente_ture_lei
    + plic_angajati_lei
    + prime_angajati_lei
)

chelt_op_rows = []
for c_name in CATEGORII_CHELTUIELI:
    if c_name in ("Angajați (Avans/Lichidare/Salarii)", "Taxe & Bugete"):
        continue
    v_reg = sum_reg_cat(c_name)
    v_bank = sum_bank_cat(c_name)
    v_man = chirie_extra_lei if c_name == "Chirie" else (chelt_extra_lei if c_name == "Alte cheltuieli" else 0.0)
    tot_c = v_reg + v_bank + v_man
    chelt_op_rows.append({
        "Categorie": c_name,
        "Registru (lei)": v_reg,
        "Extras (lei)": v_bank,
        "Manual (lei)": v_man,
        "Total (lei)": tot_c,
    })

df_chelt_cat = pd.DataFrame(chelt_op_rows)
total_chelt_operationale = float(df_chelt_cat["Total (lei)"].sum()) if not df_chelt_cat.empty else 0.0

raport_vanzari_total = float(sb.get("grand_total", 0.0))
vanzare_baza_activa = raport_vanzari_total if (foloseste_vanzare_rapoarte and raport_vanzari_total > 0) else vanzare_totala_baza
sursa_vanzare_txt = "Rapoarte ExpressSoft" if (foloseste_vanzare_rapoarte and raport_vanzari_total > 0) else "Input manual"
vanzare_finala = vanzare_baza_activa + procent_lei + protocol_lei

bs = summarize_bank(df_bank)
inc_pos_bank = float(bs.get("Card", 0.0))
inc_bolt_bank = float(bs.get("Bolt", 0.0))
inc_glovo_bank = float(bs.get("Glovo", 0.0))
inc_wolt_bank = float(bs.get("Wolt", 0.0))
inc_returo_bank = float(bs.get("Returo", 0.0))
inc_alte_bank = float(bs.get("Alte încasări", 0.0))
inc_dif_mon_bank = float(bs.get("Diferente monetar", 0.0))
inc_monetar_reg = float(rs.get("monetar_reg", 0.0))
inc_dif_mon_reg = float(rs.get("diferente_monetar_reg", 0.0))
inc_dif_mon_total = inc_dif_mon_bank + inc_dif_mon_reg

inc_nonvanzare_reg = float(rs.get("nonvanzare_reg", 0.0))
total_incasat_efectiv = (
    inc_pos_bank
    + inc_bolt_bank
    + inc_glovo_bank
    + inc_wolt_bank
    + inc_monetar_reg
    + inc_dif_mon_total
    + (inc_alte_bank if include_alte_in_incasat else 0.0)
)
intrari_non_vanzare = inc_returo_bank + (0.0 if include_alte_in_incasat else inc_alte_bank) + inc_nonvanzare_reg
diferenta_incasat_vs_exp = total_incasat_efectiv - vanzare_finala
tva_colectat = float(sb.get("vat_total", 0.0)) if (foloseste_vanzare_rapoarte and raport_vanzari_total > 0) else 0.0
xml_total_fara_tva = float(df_xml["Valoare"].sum()) if (not df_xml.empty and "Valoare" in df_xml.columns) else 0.0

profit_calculat = vanzare_finala - total_chelt_operationale - total_cost_salarii - total_taxe_bugete


def match_sales_label(df_s: pd.DataFrame, col_name: str, kws: list[str]) -> float:
    if df_s.empty or col_name not in df_s.columns:
        return 0.0
    total = 0.0
    for _, r in df_s.iterrows():
        lbl = norm(r.get(col_name, ""))
        if any(k in lbl for k in kws):
            total += parse_amount(r.get("Venit_cu_TVA", 0.0))
    return total


rap_pos = match_sales_label(df_pay_sales, "Forma_Plata", ["card", "pos"])
rap_numerar = match_sales_label(df_pay_sales, "Forma_Plata", ["cash", "numerar", "monetar"])
rap_bolt = match_sales_label(df_rev_sales, "Centru_Venit", ["bolt"]) + match_sales_label(df_pay_sales, "Forma_Plata", ["bolt"])
rap_glovo = match_sales_label(df_rev_sales, "Centru_Venit", ["glovo"]) + match_sales_label(df_pay_sales, "Forma_Plata", ["glovo"])
rap_wolt = match_sales_label(df_rev_sales, "Centru_Venit", ["wolt"]) + match_sales_label(df_pay_sales, "Forma_Plata", ["wolt"])

_comp_rows = [
    ["POS / Card", inc_pos_bank, rap_pos, inc_pos_bank - rap_pos, pct_of_sales(inc_pos_bank, vanzare_finala)],
    ["Monetar / Numerar (Registru)", inc_monetar_reg, rap_numerar, inc_monetar_reg - rap_numerar, pct_of_sales(inc_monetar_reg, vanzare_finala)],
    ["Bolt", inc_bolt_bank, rap_bolt, inc_bolt_bank - rap_bolt, pct_of_sales(inc_bolt_bank, vanzare_finala)],
    ["Glovo", inc_glovo_bank, rap_glovo, inc_glovo_bank - rap_glovo, pct_of_sales(inc_glovo_bank, vanzare_finala)],
    ["Wolt", inc_wolt_bank, rap_wolt, inc_wolt_bank - rap_wolt, pct_of_sales(inc_wolt_bank, vanzare_finala)],
    ["Diferențe / Greșeli monetar", inc_dif_mon_total, 0.0, inc_dif_mon_total, pct_of_sales(inc_dif_mon_total, vanzare_finala)],
]
if include_alte_in_incasat:
    _comp_rows.append(["Alte încasări bancare", inc_alte_bank, 0.0, inc_alte_bank, pct_of_sales(inc_alte_bank, vanzare_finala)])
_comp_rows.append(["TOTAL ÎNCASAT DIN VÂNZĂRI", total_incasat_efectiv, vanzare_finala, diferenta_incasat_vs_exp, pct_of_sales(total_incasat_efectiv, vanzare_finala)])
_comp_rows.append(["(informativ) Returo / SGR — nu e vânzare", inc_returo_bank, 0.0, 0.0, pct_of_sales(inc_returo_bank, vanzare_finala)])
if not include_alte_in_incasat:
    _comp_rows.append(["(informativ) Alte încasări bancare — nu sunt incluse în total", inc_alte_bank, 0.0, 0.0, pct_of_sales(inc_alte_bank, vanzare_finala)])
_comp_rows.append(["(informativ) Încasări registru non-vânzare (retrageri/aport)", inc_nonvanzare_reg, 0.0, 0.0, pct_of_sales(inc_nonvanzare_reg, vanzare_finala)])
df_comp_inc = pd.DataFrame(
    _comp_rows,
    columns=["Canal / Formă Încasare", "Încasat Efectiv (lei)", "ExpressSoft (lei)", "Diferență (lei)", "% din Vânzare"],
)

sold_casa_calculat = (reg_sold_start if reg_sold_start > 0 else sold_start_casa) + rs["incasari_reg"] - rs["plati_reg"]

if not df_xml.empty:
    df_xml_global = (
        df_xml.groupby(["Furnizor", "Produs"], as_index=False)
        .agg(
            Nr_facturi=("Fisier_XML", "nunique"),
            Cantitate_totala=("Cantitate", "sum"),
            Pret_mediu=("Pret_unitar", "mean"),
            Pret_ultim=("Pret_unitar", "last"),
            Pret_min=("Pret_unitar", "min"),
            Pret_max=("Pret_unitar", "max"),
            Valoare_totala=("Valoare", "sum"),
        )
        .sort_values(["Furnizor", "Valoare_totala"], ascending=[True, False])
    )
    ref_map = st.session_state.xml_ref_prices
    df_xml_global["Pret_Referinta_Salvat"] = df_xml_global.apply(
        lambda r: float(ref_map.get(f"{r['Furnizor']} || {r['Produs']}", 0.0)), axis=1
    )
    df_xml_global["Dif_vs_Referinta_lei"] = df_xml_global.apply(
        lambda r: (float(r["Pret_ultim"]) - float(r["Pret_Referinta_Salvat"])) if float(r["Pret_Referinta_Salvat"]) > 0 else 0.0,
        axis=1,
    )
    df_xml_global["Dif_vs_Referinta_pct"] = df_xml_global.apply(
        lambda r: ((float(r["Pret_ultim"]) - float(r["Pret_Referinta_Salvat"])) / float(r["Pret_Referinta_Salvat"]) * 100.0)
        if float(r["Pret_Referinta_Salvat"]) > 0
        else 0.0,
        axis=1,
    )
else:
    df_xml_global = pd.DataFrame()

df_history = pd.DataFrame(st.session_state.history_luni)

summary_rows = [
    ["Companie", f"{companie_nume} (CUI: {companie_cui or '-'})", 0.0],
    ["Data curentă", DATE_INFO["ro_short"], 0.0],
    ["Luna", luna_curenta, 0.0],
    ["VÂNZĂRI EXPRESSOFT (BAZĂ CALCUL)", vanzare_finala, pct_of_sales(vanzare_finala, vanzare_finala)],
    ["TOTAL ÎNCASAT DIN VÂNZĂRI (MONETAR + EXTRAS)", total_incasat_efectiv, pct_of_sales(total_incasat_efectiv, vanzare_finala)],
    ["DIFERENȚĂ ÎNCASAT EFECTIV VS EXPRESSOFT", diferenta_incasat_vs_exp, pct_of_sales(diferenta_incasat_vs_exp, vanzare_finala)],
    ["TOTAL CHELTUIELI (REGISTRU + EXTRAS)", total_chelt_operationale, pct_of_sales(total_chelt_operationale, vanzare_finala)],
    ["TOTAL SALARII (AVANS + LICHIDARE)", total_cost_salarii, pct_of_sales(total_cost_salarii, vanzare_finala)],
    ["TOTAL TAXE & BUGETE (INCL. BUGET LOCAL)", total_taxe_bugete, pct_of_sales(total_taxe_bugete, vanzare_finala)],
    ["PROFIT CALCULAT", profit_calculat, pct_of_sales(profit_calculat, vanzare_finala)],
    ["TVA colectat inclus în vânzări (informativ)", tva_colectat, pct_of_sales(tva_colectat, vanzare_finala)],
    ["Intrări care nu sunt vânzare: Returo / alte (informativ)", intrari_non_vanzare, pct_of_sales(intrari_non_vanzare, vanzare_finala)],
    ["Aport asociat — nu e venit (informativ)", aport_asociat_lei, pct_of_sales(aport_asociat_lei, vanzare_finala)],
    ["Facturi XML fără TVA (informativ)", xml_total_fara_tva, pct_of_sales(xml_total_fara_tva, vanzare_finala)],
]

_e_nume = html.escape(companie_nume)
_e_loc = html.escape(companie_locatie)
_e_luna = html.escape(luna_curenta)
_e_curs = html.escape(curs_sursa_val)
cui_chip = f"<span class='meta-chip'>CUI: <b>{html.escape(companie_cui)}</b></span>" if companie_cui.strip() else "<span class='meta-chip'>CUI: <i>necompletat</i></span>"
det_chip = f"<span class='meta-chip'><b>{html.escape(companie_detalii)}</b></span>" if companie_detalii.strip() else ""

st.markdown(
    f"""
    <div class="company-banner">
        <div class="company-title">{_e_nume}</div>
        <div class="company-meta">
            {cui_chip}
            <span class="meta-chip">Locație: <b>{_e_loc}</b></span>
            <span class="meta-chip">Data curentă: <b>{DATE_INFO["ro_short"]}</b></span>
            <span class="meta-chip">Perioadă: <b>{_e_luna}</b></span>
            <span class="meta-chip">Curs EUR: <b>{curs_valutar:.4f}</b> ({_e_curs})</span>
            <span class="meta-chip">Sold casă: <b>{sold_casa_calculat:,.2f} lei</b></span>
            {det_chip}
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

st.markdown('<div class="nav-label">Rapoarte pe categorii</div>', unsafe_allow_html=True)
nav_1 = st.columns(5)
nav_2 = st.columns(5)
nav_buttons = [
    (nav_1[0], "Panou Global", "🏠 Panou Global"),
    (nav_1[1], "Vânzări & Încasări", "📈 Vânzări & Încasări"),
    (nav_1[2], "Cheltuieli (Reg & Extras)", "🧾 Cheltuieli"),
    (nav_1[3], "Angajați & Salarii", "👥 Salarii (Avans/Lich.)"),
    (nav_1[4], "Tips / Bacșiș", "💵 Tips / Bacșiș"),
    (nav_2[0], "Taxe & Bugete", "🏛️ Taxe & Bugete"),
    (nav_2[1], "Facturi XML & Prețuri", "📄 XML & Prețuri"),
    (nav_2[2], "Extras Bancar", "🏦 Extras Bancar"),
    (nav_2[3], "Registru Casă", "📒 Registru Casă"),
    (nav_2[4], "Globalizare Luni", "🗓️ Globalizare Luni"),
]
for col_btn, sec_target, label_btn in nav_buttons:
    with col_btn:
        if st.button(
            label_btn,
            width="stretch",
            type="primary" if st.session_state.active_section == sec_target else "secondary",
        ):
            go_to_section(sec_target)

st.divider()

sec = st.session_state.active_section

if sec == "Panou Global":
    st.subheader(f"Situație Globală — {luna_curenta} ({sursa_vanzare_txt})")

    r1 = st.columns(4)
    r1[0].metric("Vânzări ExpressSoft", f"{vanzare_finala:,.2f} lei", delta="100.00% din vânzare")
    r1[1].metric("Încasat din vânzări", f"{total_incasat_efectiv:,.2f} lei", delta=f"{pct_of_sales(total_incasat_efectiv, vanzare_finala):.2f}% din vânzare")
    r1[2].metric("Diferență vs. ExpressSoft", f"{diferenta_incasat_vs_exp:,.2f} lei", delta=f"{pct_of_sales(diferenta_incasat_vs_exp, vanzare_finala):.2f}% din vânzare")
    r1[3].metric("Profit Calculat", f"{profit_calculat:,.2f} lei", delta=f"{pct_of_sales(profit_calculat, vanzare_finala):.2f}% | {profit_calculat / curs_valutar:,.2f} EUR")

    r2 = st.columns(4)
    r2[0].metric("Cheltuieli (Reg + Extras)", f"{total_chelt_operationale:,.2f} lei", delta=f"{pct_of_sales(total_chelt_operationale, vanzare_finala):.2f}% din vânzare")
    r2[1].metric("Salarii (Avans + Lichidare)", f"{total_cost_salarii:,.2f} lei", delta=f"{pct_of_sales(total_cost_salarii, vanzare_finala):.2f}% din vânzare")
    r2[2].metric("Taxe & Bugete (incl. Local)", f"{total_taxe_bugete:,.2f} lei", delta=f"{pct_of_sales(total_taxe_bugete, vanzare_finala):.2f}% din vânzare")
    r2[3].metric("Bacșiș Net vs DP Registru", f"{tot_tips_net_cuvenit:,.2f} / {tot_tips_platit_dp:,.2f} lei", delta=f"Dif: {dif_tips_net_vs_dp:,.2f} lei")

    panou_global_df = pd.DataFrame(
        [
            ["Vânzări ExpressSoft (bază profit)", vanzare_finala, vanzare_finala / curs_valutar, 100.0],
            ["Total încasat efectiv (Monetar + Extras)", total_incasat_efectiv, total_incasat_efectiv / curs_valutar, pct_of_sales(total_incasat_efectiv, vanzare_finala)],
            ["Diferență încasat efectiv vs. ExpressSoft", diferenta_incasat_vs_exp, diferenta_incasat_vs_exp / curs_valutar, pct_of_sales(diferenta_incasat_vs_exp, vanzare_finala)],
            ["Total cheltuieli (Registru + Extras)", total_chelt_operationale, total_chelt_operationale / curs_valutar, pct_of_sales(total_chelt_operationale, vanzare_finala)],
            ["Total salarii (Avans + Lichidare + supl.)", total_cost_salarii, total_cost_salarii / curs_valutar, pct_of_sales(total_cost_salarii, vanzare_finala)],
            ["Total taxe & bugete (Buget local / TVA / Tips 10% / CAM)", total_taxe_bugete, total_taxe_bugete / curs_valutar, pct_of_sales(total_taxe_bugete, vanzare_finala)],
            ["Profit Calculat", profit_calculat, profit_calculat / curs_valutar, pct_of_sales(profit_calculat, vanzare_finala)],
        ],
        columns=["Indicator Global", "Valoare (lei)", "Valoare (EUR)", "% din Vânzare"],
    )
    st.dataframe(panou_global_df, width="stretch", hide_index=True)

    if tva_colectat > 0 and tax_tva == 0:
        st.warning(
            f"Vânzarea include TVA colectat de {tva_colectat:,.2f} lei, dar nu ai introdus TVA de plată "
            "(secțiunea 6 sau plată în extras). Profitul este supraestimat până adaugi TVA-ul de plată."
        )
    if intrari_non_vanzare > 0:
        st.caption(f"Intrări care nu sunt vânzare (Returo, alte încasări, retrageri/aport): {intrari_non_vanzare:,.2f} lei — nu sunt incluse în „Încasat din vânzări”.")
    if aport_asociat_lei > 0:
        st.caption(f"Aport asociat: {aport_asociat_lei:,.2f} lei — nu este venit și nu intră în vânzare/profit.")
    if xml_total_fara_tva > 0:
        st.caption(f"Facturi XML încărcate (fără TVA): {xml_total_fara_tva:,.2f} lei — informativ; profitul se bazează pe ce apare plătit în registru/extras.")

    st.download_button(
        "Descarcă raportul Excel complet",
        data=build_excel_cached(
            summary_rows,
            df_comp_inc,
            df_chelt_cat,
            df_tips_comp,
            df_tax_detail,
            df_xml_global,
            df_bank,
            df_bank_exp,
            df_reg,
            df_history,
        ),
        file_name="raport_global_pnl.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
    )

elif sec == "Vânzări & Încasări":
    st.subheader("Vânzări ExpressSoft & Comparație cu Încasările Efective")
    i1, i2, i3 = st.columns(3)
    i1.metric("Vânzări ExpressSoft", f"{vanzare_finala:,.2f} lei")
    i2.metric("Total Încasat Efectiv", f"{total_incasat_efectiv:,.2f} lei", delta=f"{pct_of_sales(total_incasat_efectiv, vanzare_finala):.2f}%")
    i3.metric("Diferență (Efectiv - ExpressSoft)", f"{diferenta_incasat_vs_exp:,.2f} lei", delta=f"{pct_of_sales(diferenta_incasat_vs_exp, vanzare_finala):.2f}%")

    st.dataframe(df_comp_inc, width="stretch", hide_index=True)

    _tot_pay = float(df_pay_sales["Venit_cu_TVA"].sum()) if not df_pay_sales.empty else 0.0
    _tot_rev = float(df_rev_sales["Venit_cu_TVA"].sum()) if not df_rev_sales.empty else 0.0
    _tot_dep = float(df_dept_sales["Valoare_cu_TVA"].sum()) if not df_dept_sales.empty else 0.0
    _tots = {k: v for k, v in (("Forme de plată", _tot_pay), ("Centre de venit", _tot_rev), ("Departamente", _tot_dep)) if v > 0}
    if len(_tots) >= 2 and (max(_tots.values()) - min(_tots.values())) > 1.0:
        st.warning(
            "Totalurile din rapoartele ExpressSoft nu se potrivesc: "
            + " | ".join(f"{k}: {v:,.2f} lei" for k, v in _tots.items())
            + ". Verifică dacă lipsește un raport sau are alt interval."
        )

elif sec == "Cheltuieli (Reg & Extras)":
    st.subheader("Cheltuieli din Registru de Casă & Extras Bancar")
    if not df_chelt_cat.empty:
        view_c = df_chelt_cat.copy()
        view_c["% din Vânzare"] = view_c["Total (lei)"].map(lambda x: pct_of_sales(x, vanzare_finala))
        st.dataframe(view_c, width="stretch", hide_index=True)
        st.bar_chart(view_c.set_index("Categorie")["Total (lei)"])
        if xml_total_fara_tva > 0:
            _mp_paid = float(view_c.loc[view_c["Categorie"] == "Materii prime / Furnizori", "Total (lei)"].sum())
            st.caption(
                f"Facturi XML (fără TVA): {xml_total_fara_tva:,.2f} lei vs. materii prime/furnizori plătiți (cu TVA): {_mp_paid:,.2f} lei."
            )
    else:
        st.info("Încarcă Registrul de casă și/sau Extrasul bancar pentru a extrage cheltuielile.")

elif sec == "Angajați & Salarii":
    st.subheader("Salarii (Avans + Lichidare + Suplimente)")
    s1, s2, s3, s4 = st.columns(4)
    s1.metric("Avans & Lichidare (Registru/Cat.)", f"{max(avans_lichidare_total, ang_cat_reg_extras):,.2f} lei", delta=f"{pct_of_sales(max(avans_lichidare_total, ang_cat_reg_extras), vanzare_finala):.2f}%")
    s2.metric("Salarii suplimentare", f"{salarii_extra_lei:,.2f} lei", delta=f"{pct_of_sales(salarii_extra_lei, vanzare_finala):.2f}%")
    s3.metric("Suplimente / Plic / Prime", f"{(suplimente_ture_lei + plic_angajati_lei + prime_angajati_lei):,.2f} lei")
    s4.metric("TOTAL COST SALARII", f"{total_cost_salarii:,.2f} lei", delta=f"{pct_of_sales(total_cost_salarii, vanzare_finala):.2f}%")

elif sec == "Tips / Bacșiș":
    st.subheader("Tips / Bacșiș — Raport Lunar Ospătari vs. Dispoziții de Plată Registru")
    t1, t2, t3, t4, t5 = st.columns(5)
    t1.metric("Bacșiș Marcat", f"{tot_tips_marcat:,.2f} lei")
    t2.metric("Impozit Stat (10%)", f"{tot_tips_impozit_10:,.2f} lei", delta="Virat la bugete")
    t3.metric("Bacșiș Net Cuvenit (90%)", f"{tot_tips_net_cuvenit:,.2f} lei")
    t4.metric("Plătit Registru (DP)", f"{tot_tips_platit_dp:,.2f} lei")
    t5.metric("Diferență Net vs. DP", f"{dif_tips_net_vs_dp:,.2f} lei")

    if not df_tips_comp.empty:
        st.dataframe(df_tips_comp, width="stretch", hide_index=True)
    else:
        st.info("Încarcă raportul lunar de bacșiș per ospătar din bara laterală (secțiunea 4).")

    if not rs.get("tabel_tips_dp", pd.DataFrame()).empty:
        st.markdown("#### Plăți identificate în Registru ca Dispoziții de Plată / Bacșiș")
        st.dataframe(rs["tabel_tips_dp"][[c for c in ("Foaie", "Nr_act_casa", "Anexa", "Explicatii", "_Plata_reg") if c in rs["tabel_tips_dp"].columns]], width="stretch", hide_index=True)

elif sec == "Taxe & Bugete":
    st.subheader("Taxe & Bugete (Buget Local, TVA, Impozit Tips 10%, CAM, Alte Bugete)")
    b1, b2, b3, b4, b5 = st.columns(5)
    b1.metric("Buget local", f"{tax_buget_local:,.2f} lei", delta=f"{pct_of_sales(tax_buget_local, vanzare_finala):.2f}%")
    b2.metric("TVA", f"{tax_tva:,.2f} lei", delta=f"{pct_of_sales(tax_tva, vanzare_finala):.2f}%")
    b3.metric("Impozit tips (10%)", f"{tax_tips_10:,.2f} lei", delta=f"{pct_of_sales(tax_tips_10, vanzare_finala):.2f}%")
    b4.metric("CAM", f"{tax_cam:,.2f} lei", delta=f"{pct_of_sales(tax_cam, vanzare_finala):.2f}%")
    b5.metric("Alte bugete / taxe", f"{tax_alte_bugete:,.2f} lei", delta=f"{pct_of_sales(tax_alte_bugete, vanzare_finala):.2f}%")

    if not df_tax_detail.empty:
        st.dataframe(df_tax_detail, width="stretch", hide_index=True)
    else:
        st.info("Nu există înregistrări de taxe sau bugete încărcate/completate.")

elif sec == "Facturi XML & Prețuri":
    st.subheader("Globalizare Facturi XML, Comparație Prețuri & Referință Lunile Viitoare")
    if df_xml_global.empty:
        st.info("Încarcă fișiere XML din bara laterală (secțiunea 2).")
    else:
        st.dataframe(df_xml_global, width="stretch", hide_index=True)
        if st.button("Salvează prețurile curente ca Referință pentru lunile viitoare", type="primary"):
            new_ref = dict(st.session_state.xml_ref_prices)
            for _, r in df_xml_global.iterrows():
                k_pf = f"{r['Furnizor']} || {r['Produs']}"
                new_ref[k_pf] = float(r["Pret_ultim"])
            st.session_state.xml_ref_prices = new_ref
            if bifa_salvare:
                save_xml_ref(new_ref)
            st.success(f"Au fost salvate {len(new_ref)} repere de preț ca referință pentru lunile viitoare.")
            st.rerun()

elif sec == "Extras Bancar":
    st.subheader("Extras Bancar")
    for e in bank_errors:
        st.warning(e)
    if df_bank.empty:
        st.info("Încarcă extrasul bancar din bara laterală.")
    else:
        if bank_dupes_removed > 0:
            st.info(f"Am eliminat {bank_dupes_removed} tranzacții duplicate (extrase suprapuse).")
        _sum_bank = (
            df_bank.groupby("Categorie")
            .agg(Nr_tranzactii=("Detalii", "count"), Incasari=("Credit", "sum"), Plati=("Debit", "sum"))
            .reset_index()
        )
        st.dataframe(_sum_bank, width="stretch", hide_index=True)
        if (df_bank["Categorie"] == "Transfer intern").mean() > 0.8:
            st.warning("Peste 80% din rânduri sunt „Transfer intern”. Verifică lista de IBAN-uri proprii.")
        st.dataframe(df_bank, width="stretch", hide_index=True)

elif sec == "Registru Casă":
    st.subheader("Registru de Casă")
    if df_reg.empty:
        st.info("Încarcă registrul de casă din bara laterală.")
    else:
        rc1, rc2, rc3, rc4 = st.columns(4)
        rc1.metric("Monetar Registru", f"{rs['monetar_reg']:,.2f} lei")
        rc2.metric("Diferențe Monetar", f"{rs['diferente_monetar_reg']:,.2f} lei")
        rc3.metric("Plăți Registru", f"{rs['plati_reg']:,.2f} lei")
        rc4.metric("Sold Casă", f"{sold_casa_calculat:,.2f} lei")
        st.caption(f"Încasări registru non-vânzare excluse din „monetar”: {rs.get('nonvanzare_reg', 0.0):,.2f} lei.")
        st.dataframe(rs["tabel_clasificat"].drop(columns=["_Cheie_Reg"], errors="ignore"), width="stretch", hide_index=True)

elif sec == "Globalizare Luni":
    st.subheader("Globalizare pe Luni")
    if st.button(f"Salvează / Actualizează luna '{luna_curenta}'", type="primary"):
        row_hist = {
            "Luna": luna_curenta,
            "Data_Salvare": DATE_INFO["ro_short"],
            "Vanzari_ExpressSoft": round(float(vanzare_finala), 2),
            "Incasat_Efectiv": round(float(total_incasat_efectiv), 2),
            "Cheltuieli_Reg_Extras": round(float(total_chelt_operationale), 2),
            "Salarii_Avans_Lichidare": round(float(total_cost_salarii), 2),
            "Taxe_Bugete": round(float(total_taxe_bugete), 2),
            "Tips_Net_Ospatari": round(float(tot_tips_net_cuvenit), 2),
            "Profit_Calculat": round(float(profit_calculat), 2),
        }
        hist_list = [x for x in st.session_state.history_luni if str(x.get("Luna")) != luna_curenta]
        hist_list.append(row_hist)
        hist_list.sort(key=lambda x: str(x.get("Luna")))
        st.session_state.history_luni = hist_list
        if bifa_salvare:
            save_history_to_disk(hist_list)
        st.success(f"Luna '{luna_curenta}' a fost salvată.")
        st.rerun()

    if not df_history.empty:
        st.dataframe(df_history, width="stretch", hide_index=True)
        _cols_h = [c for c in ("Vanzari_ExpressSoft", "Cheltuieli_Reg_Extras", "Profit_Calculat") if c in df_history.columns]
        if _cols_h and len(df_history) > 1:
            st.bar_chart(df_history.set_index("Luna")[_cols_h])
    else:
        st.info("Nu există încă luni salvate în istoric.")