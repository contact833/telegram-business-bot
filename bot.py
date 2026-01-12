import re
import uuid
import requests
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from aiogram import Bot, Dispatcher, F
from aiogram.types import Message
from aiogram.filters import CommandStart

# =========================
# CONFIG – COMPLETEZI DOAR AICI
# =========================
BOT_TOKEN = "8465627334:AAH37pNjgVSJ2Bc_ppjGC3Tus9grPfJN8GM"

GAS_URL = "https://script.google.com/macros/s/AKfycbxf94ootdE4EY6jza38OUfHQhy9rzmbHnd6MQi8phz-RamK7BjsgQjV7ObBwLC0ui9l/exec"

DEFAULT_CURRENCY = "RON"
DEFAULT_VAT = Decimal("0.21")   # TVA 21%
PROFIT_TAX = Decimal("0.16")    # Impozit profit 16% (estimativ)

# =========================
# INITIALIZARE BOT
# =========================
bot = Bot(BOT_TOKEN)
dp = Dispatcher()

# =========================
# FUNCTII AJUTATOARE
# =========================
def d2(x: Decimal) -> str:
    return str(x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

def parse_type(text: str) -> str:
    if text.startswith("+"):
        return "IN"
    if text.startswith("-"):
        return "OUT"
    raise ValueError("Folosește + pentru intrări și - pentru ieșiri.")

def parse_amount(text: str) -> Decimal:
    m = re.search(r"([-+]?\d[\d\.,]*)", text)
    if not m:
        raise ValueError("Nu găsesc suma.")
    raw = m.group(1)
    if raw.count(",") == 1 and raw.count(".") >= 1:
        raw = raw.replace(".", "").replace(",", ".")
    else:
        raw = raw.replace(",", ".")
    return Decimal(raw).copy_abs()

def parse_currency(text: str) -> str:
    if "eur" in text.lower():
        return "EUR"
    if "usd" in text.lower():
        return "USD"
    return "RON"

def parse_vat_rate(text: str) -> Decimal:
    m = re.search(r"(tva|vat)\s*([0-9]{1,2})", text.lower())
    if m:
        return Decimal(m.group(2)) / Decimal(100)
    m2 = re.search(r"([0-9]{1,2})\s*%", text.lower())
    if m2:
        return Decimal(m2.group(1)) / Decimal(100)
    return DEFAULT_VAT

def smart_vat_rate(text: str) -> Decimal:
    t = text.lower()
    if any(k in t for k in ["salariu", "salarii", "impozit", "taxe", "anaf", "cas", "cass"]):
        return Decimal("0")
    return parse_vat_rate(text)

def parse_category(text: str) -> str:
    t = text.lower()
    t = re.sub(r"^[\+\-]\s*", "", t)
    t = re.sub(r"[-+]?\d[\d\.,]*", "", t, count=1)
    t = re.sub(r"(tva|vat)\s*\d{1,2}\s*%?", "", t)
    t = re.sub(r"\b(ron|lei|eur|usd)\b", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t if t else "necategorizat"

def compute_net_vat(gross: Decimal, vat: Decimal):
    if vat <= 0:
        return gross, Decimal("0.00")
    net = gross / (Decimal(1) + vat)
    vat_amt = gross - net
    return net, vat_amt

# =========================
# COMENZI BOT
# =========================
@dp.message(CommandStart())
async def start(m: Message):
    await m.answer(
        "✅ Business Tracker Bot pornit\n\n"
        "Exemple:\n"
        "+ 12100 vanzare tva21\n"
        "- 2420 materiale tva21\n"
        "- 28000 salarii ian\n"
    )
# --- TAXE SALARII (standard, fara scutiri/deduceri speciale) ---
CAS_RATE = Decimal("0.25")        # 25% angajat
CASS_RATE = Decimal("0.10")       # 10% angajat
INCOME_TAX_RATE = Decimal("0.10") # 10% impozit salariu
CAM_RATE = Decimal("0.0225")      # 2.25% angajator

def calc_payroll_from_gross(gross: Decimal):
    """
    Calcule standard:
    CAS = 25% * brut
    CASS = 10% * brut
    Baza impozabila = brut - CAS - CASS (fara deduceri)
    Impozit = 10% * baza
    NET = brut - CAS - CASS - impozit
    CAM = 2.25% * brut
    Total angajator = brut + CAM
    """
    cas = gross * CAS_RATE
    cass = gross * CASS_RATE
    taxable = gross - cas - cass
    income_tax = taxable * INCOME_TAX_RATE if taxable > 0 else Decimal("0")
    net = gross - cas - cass - income_tax

    cam = gross * CAM_RATE
    employer_total = gross + cam
    return cas, cass, income_tax, net, cam, employer_total
def calc_payroll_from_net(net: Decimal):
    """
    Standard (fara deduceri/scutiri):
    net = gross - CAS - CASS - impozit
    => gross = net / 0.585
    """
    effective = Decimal("1") - CAS_RATE - CASS_RATE - INCOME_TAX_RATE * (Decimal("1") - CAS_RATE - CASS_RATE)
    if effective <= 0:
        raise ValueError("Rate salarii invalide.")
    gross = net / effective
    cas, cass, income_tax, net2, cam, employer_total = calc_payroll_from_gross(gross)
    return gross, cas, cass, income_tax, net2, cam, employer_total

@dp.message(F.text)
async def handler(m: Message):
    text = (m.text or "").strip()
    lower = text.lower()
    # ---- SALARIU NET ----
    # Exemplu: "salariu net 4000 Ion Popescu"
    if lower.startswith("salariu net"):
        parts = text.split()
        if len(parts) < 3:
            await m.answer("Format: salariu net 4000 Nume Prenume")
            return

        net_input = Decimal(parts[2].replace(",", "."))
        employee = " ".join(parts[3:]) if len(parts) > 3 else "NECUNOSCUT"

        gross, cas, cass, income_tax, net_calc, cam, employer_total = calc_payroll_from_net(net_input)
        now = datetime.now()

        # 1) Payroll (tab Payroll)
        payload = {
            "kind": "payroll",
            "id": str(uuid.uuid4())[:8],
            "date": now.strftime("%Y-%m-%d %H:%M:%S"),
            "employee": employee,
            "input_type": "net",
            "input_amount": float(net_input),
            "gross": float(gross),
            "cas": float(cas),
            "cass": float(cass),
            "income_tax": float(income_tax),
            "net": float(net_calc),
            "cam": float(cam),
            "employer_total": float(employer_total),
            "month": now.strftime("%Y-%m"),
            "notes": text
        }
        r = requests.post(GAS_URL, json=payload, timeout=20)
        r.raise_for_status()

        # 2) Transactions (cost total firma)
        tx_payload = {
            "id": str(uuid.uuid4())[:8],
            "date": now.strftime("%Y-%m-%d %H:%M:%S"),
            "type": "OUT",
            "category": f"salarii {employee}".strip(),
            "amount_gross": float(employer_total),
            "currency": "RON",
            "vat_rate": 0.0,
            "vat_amount": 0.0,
            "amount_net": float(employer_total),
            "notes": f"PAYROLL AUTO | {text}",
            "month": now.strftime("%Y-%m"),
            "source": "telegram"
        }
        r2 = requests.post(GAS_URL, json=tx_payload, timeout=20)
        r2.raise_for_status()

        await m.answer(
            f"👷 Salariu: {employee}\n"
            f"NET cerut: {net_input:.2f} RON\n"
            f"BRUT calculat: {gross:.2f} RON\n"
            f"CAS: {cas:.2f} | CASS: {cass:.2f}\n"
            f"Impozit: {income_tax:.2f}\n"
            f"NET rezultat: {net_calc:.2f}\n"
            f"CAM: {cam:.2f}\n"
            f"TOTAL firmă: {employer_total:.2f}"
        )
        return

    # DEBUG (optional): vezi in PowerShell ce comenzi primește botul
    print("MSG:", text)

    if lower.startswith("raport"):
        try:
            month = datetime.now().strftime("%Y-%m")
            # daca scrii "raport 2026-01"
            import re
            mm = re.search(r"\b(\d{4}-\d{2})\b", lower)
            if mm:
                month = mm.group(1)

            r = requests.get(GAS_URL, params={"report": "summary", "month": month}, timeout=20)
            r.raise_for_status()
            s = r.json()

            await m.answer(
                f"📊 Raport {month}\n"
                f"Venituri NET: {s['revenues_net']:.2f} RON\n"
                f"Cheltuieli NET: {s['expenses_net']:.2f} RON\n"
                f"Profit NET: {s['profit_net']:.2f} RON\n"
                f"Impozit 16%: {s['tax_profit_16']:.2f} RON\n"
                f"Cash-flow BRUT: {s['cashflow_gross']:.2f} RON\n\n"
                f"TVA colectată: {s['vat_collected']:.2f} RON\n"
                f"TVA deductibilă: {s['vat_deductible']:.2f} RON\n"
                f"TVA de plată: {s['vat_payable']:.2f} RON"
            )
        except Exception as e:
            await m.answer(f"❌ Eroare raport: {e}")
        return

    if lower.startswith("tva"):
        try:
            month = datetime.now().strftime("%Y-%m")
            import re
            mm = re.search(r"\b(\d{4}-\d{2})\b", lower)
            if mm:
                month = mm.group(1)

            r = requests.get(GAS_URL, params={"report": "vat", "month": month}, timeout=20)
            r.raise_for_status()
            v = r.json()

            await m.answer(
                f"🧾 TVA {month}\n"
                f"TVA colectată: {v['vat_collected']:.2f} RON\n"
                f"TVA deductibilă: {v['vat_deductible']:.2f} RON\n"
                f"TVA nedeductibilă: {v['vat_nondeductible']:.2f} RON\n"
                f"TVA de plată: {v['vat_payable']:.2f} RON"
            )
        except Exception as e:
            await m.answer(f"❌ Eroare TVA: {e}")
        return

    lower = text.lower()

    # RAPORT COMPLET
    if lower.startswith("raport"):
        month = datetime.now().strftime("%Y-%m")
        r = requests.get(GAS_URL, params={"report": "summary", "month": month})
        s = r.json()

        await m.answer(
            f"📊 RAPORT {month}\n"
            f"Venituri NET: {s['revenues_net']:.2f} RON\n"
            f"Cheltuieli NET: {s['expenses_net']:.2f} RON\n"
            f"Profit NET: {s['profit_net']:.2f} RON\n"
            f"Impozit 10%: {s['tax_profit_10']:.2f} RON\n"
            f"Cash-flow: {s['cashflow_gross']:.2f} RON\n\n"
            f"TVA colectată: {s['vat_collected']:.2f} RON\n"
            f"TVA deductibilă: {s['vat_deductible']:.2f} RON\n"
            f"TVA de plată: {s['vat_payable']:.2f} RON"
        )
        return

    # RAPORT TVA
    if lower.startswith("tva"):
        month = datetime.now().strftime("%Y-%m")
        r = requests.get(GAS_URL, params={"report": "vat", "month": month})
        v = r.json()

        await m.answer(
            f"🧾 TVA {month}\n"
            f"TVA colectată: {v['vat_collected']:.2f} RON\n"
            f"TVA deductibilă: {v['vat_deductible']:.2f} RON\n"
            f"TVA nedeductibilă: {v['vat_nondeductible']:.2f} RON\n"
            f"TVA de plată: {v['vat_payable']:.2f} RON"
        )
        return
    lower = text.lower()

    # ---- SALARIU BRUT ----
    # Exemplu: "salariu brut 6000 Ion Popescu"
    if lower.startswith("salariu brut"):
        parts = text.split()
        if len(parts) < 3:
            await m.answer("Format: salariu brut 6000 Nume Prenume")
            return

        amount = Decimal(parts[2].replace(",", "."))
        employee = " ".join(parts[3:]) if len(parts) > 3 else "NECUNOSCUT"

        gross = amount
        cas, cass, income_tax, net, cam, employer_total = calc_payroll_from_gross(gross)

        now = datetime.now()
        payload = {
            "kind": "payroll",
            "id": str(uuid.uuid4())[:8],
            "date": now.strftime("%Y-%m-%d %H:%M:%S"),
            "employee": employee,
            "input_type": "gross",
            "input_amount": float(amount),
            "gross": float(gross),
            "cas": float(cas),
            "cass": float(cass),
            "income_tax": float(income_tax),
            "net": float(net),
            "cam": float(cam),
            "employer_total": float(employer_total),
            "month": now.strftime("%Y-%m"),
            "notes": text
        }

        r = requests.post(GAS_URL, json=payload, timeout=20)
        r.raise_for_status()
        # ---- ADAUGA AUTOMAT TRANZACTIE IN "Transactions" (cost total angajator) ----
        tx_payload = {
            "id": str(uuid.uuid4())[:8],
            "date": now.strftime("%Y-%m-%d %H:%M:%S"),
            "type": "OUT",
            "category": f"salarii {employee}".strip(),
            "amount_gross": float(employer_total),  # TOTAL firma = brut + CAM
            "currency": "RON",
            "vat_rate": 0.0,         # TVA 0 la salarii
            "vat_amount": 0.0,
            "amount_net": float(employer_total),    # net = brut (nu are TVA)
            "notes": f"PAYROLL AUTO | {text}",
            "month": now.strftime("%Y-%m"),
            "source": "telegram"
        }

        r2 = requests.post(GAS_URL, json=tx_payload, timeout=20)
        r2.raise_for_status()

        await m.answer(
            f"👷 Salariu: {employee}\n"
            f"BRUT: {d2(gross)} RON\n"
            f"CAS (25%): {d2(cas)} | CASS (10%): {d2(cass)}\n"
            f"Impozit (10%): {d2(income_tax)}\n"
            f"NET: {d2(net)}\n"
            f"CAM (2.25%): {d2(cam)}\n"
            f"TOTAL firmă: {d2(employer_total)}"
        )
        return

    try:
        typ = parse_type(text)
        gross = parse_amount(text)
        currency = parse_currency(text)
        vat = smart_vat_rate(text)
        category = parse_category(text)

        net, vat_amt = compute_net_vat(gross, vat)

        payload = {
            "id": str(uuid.uuid4())[:8],
            "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "type": typ,
            "category": category,
            "amount_gross": float(gross),
            "currency": currency,
            "vat_rate": float(vat),
            "vat_amount": float(vat_amt),
            "amount_net": float(net),
            "notes": text,
            "month": datetime.now().strftime("%Y-%m"),
            "source": "telegram"
        }

        r = requests.post(GAS_URL, json=payload, timeout=20)
        r.raise_for_status()

        await m.answer(
            f"✅ Salvat\n"
            f"{typ} | {category}\n"
            f"BRUT: {d2(gross)} {currency}\n"
            f"NET: {d2(net)} | TVA: {d2(vat_amt)}"
        )

    except Exception as e:
        await m.answer(
            "❌ Eroare la salvare.\n"
            "Exemple corecte:\n"
            "- 320 combustibil tva21\n"
            "+ 12100 vanzare tva21\n"
            "- 28000 salarii ian\n\n"
            f"Eroare: {e}"
        )

# =========================
# PORNIRE BOT
# =========================
if __name__ == "__main__":
    import asyncio
    asyncio.run(dp.start_polling(bot))
