import os
import re
import base64
from datetime import date
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from openai import OpenAI
from fpdf import FPDF

app = FastAPI(title="SparkyScan-API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_val(pattern: str, text: str) -> int:
    match = re.search(rf"{pattern}[:\s]+(\d+)", text, re.IGNORECASE)
    return int(match.group(1)) if match else 0


def pdf_safe(text: str) -> str:
    replacements = {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", errors="replace").decode("latin-1")


@app.get("/")
def health_check():
    return {"status": "Sparky Scan API is running"}


@app.post("/scan")
async def scan_blueprint(file: UploadFile = File(...)):
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="OPENAI_API_KEY is not set on the server")

    try:
        client = OpenAI(api_key=api_key)
        contents = await file.read()
        base64_img = base64.b64encode(contents).decode("utf-8")
        mime_type = file.content_type if file.content_type in {"image/jpeg", "image/png", "image/webp"} else "image/jpeg"

        response = client.chat.completions.create(
            model="gpt-4o",
            temperature=0.0,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a professional electrical estimator. Scan the blueprint for EVERY "
                        "electrical device including light fixtures (circles, rectangles, or emergency symbols). "
                        "Be highly sensitive—if it looks like a device, count it. Return the counts in this EXACT format: "
                        "OUTLETS: n, SWITCHES: n, THREEWAY: n, LIGHTS: n, SMOKES: n, STOVE: n, WH: n. "
                        "If a device is 0, still list it."
                    ),
                },
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime_type};base64,{base64_img}",
                                "detail": "high",
                            },
                        }
                    ],
                },
            ],
        )

        res_text = response.choices[0].message.content or ""

        counts = {
            "Outlets": get_val("OUTLETS", res_text),
            "Switches": get_val("SWITCHES", res_text),
            "3way": get_val("THREEWAY", res_text),
            "Lights": get_val("LIGHTS", res_text),
            "Smokes": get_val("SMOKES", res_text),
            "Stove": get_val("STOVE", res_text),
            "WaterHeater": get_val("WH", res_text),
        }

        non_zero_counts = {k: v for k, v in counts.items() if v > 0}

        return {
            "counts": counts,
            "non_zero_counts": non_zero_counts,
            "raw_response": res_text,
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Scan Error: {str(e)}")


class EstimateRequest(BaseModel):
    job_name: str = "New Estimate"
    project_notes: str = ""
    co_name: str = "Your Electric Co."
    co_contact: str = "123 Voltage Ave.\n(555) 000-0000"

    q_outlets: int = 0
    q_switches: int = 0
    q_3way: int = 0
    q_lights: int = 0
    q_smokes: int = 0
    q_stove: int = 0
    q_wh: int = 0

    num_workers: int = 1
    hourly_rate: float = 85.0
    min_per_device: float = 20.0

    p_panel: float = 2500.0
    p_permit: float = 250.0
    cost_14_2: float = 160.0
    cost_14_3: float = 210.0
    cost_12_2: float = 215.0
    cost_10_2: float = 195.0
    cost_8_3: float = 240.0
    cost_box: float = 2.50
    cost_octagon: float = 3.75
    cost_smoke: float = 55.00
    cost_outlet: float = 3.50
    cost_stove_plug: float = 25.00

    tax_rate: float = 5.0
    markup: float = 20.0
    deposit_pct: float = 50.0


@app.post("/generate-pdfs")
def generate_pdfs(req: EstimateRequest):
    total_devices = (
        req.q_outlets + req.q_switches + req.q_3way + req.q_lights
        + req.q_smokes + req.q_stove + req.q_wh
    )
    octagon_count = req.q_lights + req.q_smokes
    gang_box_count = req.q_outlets + req.q_switches + req.q_3way

    w_142 = (req.q_outlets * 0.7 + req.q_switches + req.q_lights + req.q_smokes) * 22
    w_122 = (req.q_outlets * 0.3) * 22
    w_143 = (req.q_3way * 35) + (req.q_smokes * 15)
    w_102 = req.q_wh * 40
    w_83 = req.q_stove * 50

    material_total = (
        (w_142 * (req.cost_14_2 / 250))
        + (w_122 * (req.cost_12_2 / 250))
        + (w_143 * (req.cost_14_3 / 250))
        + (w_102 * (req.cost_10_2 / 125))
        + (w_83 * (req.cost_8_3 / 50))
        + (octagon_count * req.cost_octagon)
        + (gang_box_count * req.cost_box)
        + (req.q_smokes * req.cost_smoke)
        + (req.q_outlets * req.cost_outlet)
        + (req.q_stove * req.cost_stove_plug)
    )

    labor_hours = (total_devices * req.min_per_device) / 60
    billable_hours = labor_hours * req.num_workers
    labor_total = billable_hours * req.hourly_rate

    base_subtotal = material_total + labor_total + req.p_panel + req.p_permit
    tax_amount = base_subtotal * (req.tax_rate / 100)
    margin_val = (base_subtotal + tax_amount) * (req.markup / 100)
    final_bid = base_subtotal + tax_amount + margin_val
    deposit_amt = material_total * (req.deposit_pct / 100)

    contract = FPDF()
    contract.add_page()
    contract.set_font("Arial", "B", 16)
    contract.cell(0, 10, pdf_safe(req.co_name), ln=True)
    contract.set_font("Arial", "", 10)
    contract.multi_cell(0, 5, pdf_safe(req.co_contact))
    contract.line(10, 30, 200, 30)
    contract.ln(10)
    contract.set_font("Arial", "B", 14)
    contract.cell(0, 10, pdf_safe(f"ELECTRICAL SERVICE AGREEMENT: {req.job_name.upper()}"), ln=True)
    contract.ln(5)
    contract.set_font("Arial", "B", 11)
    contract.cell(0, 10, "INVESTMENT SUMMARY:", ln=True)
    contract.set_font("Arial", "", 11)
    contract.cell(0, 8, f"- Professional Labor & Installation: ${labor_total:,.2f}", ln=True)
    contract.cell(0, 8, f"- Materials & Supplies: ${material_total:,.2f}", ln=True)
    contract.cell(0, 8, f"- Permits, Panel & Sales Tax: ${req.p_panel + req.p_permit + tax_amount:,.2f}", ln=True)
    contract.ln(10)
    contract.set_font("Arial", "B", 12)
    contract.cell(0, 10, f"TOTAL CONTRACT AMOUNT: ${final_bid:,.2f}", ln=True)
    contract.ln(10)
    contract.set_fill_color(245, 245, 220)
    contract.set_font("Arial", "B", 10)
    contract.cell(0, 10, "TERMS & CONDITIONS:", ln=True, fill=True)
    contract.set_font("Arial", "", 8)
    terms = (
        f"1. DEPOSIT: A deposit of ${deposit_amt:,.2f} is required to initiate work.\n"
        "2. SCOPE: Work is limited to the device quantities scanned.\n"
        "3. PAYMENT: Balance is due upon completion or passed inspection.\n"
        "4. WARRANTY: 1-year warranty on labor. Materials subject to manufacturer warranty.\n"
        "5. ACCESS: Customer must provide unobstructed access to panels and work areas.\n"
        "6. HIDDEN CONDITIONS: Contractor is not liable for pre-existing structural issues or unforeseen obstructions."
    )
    contract.multi_cell(0, 5, pdf_safe(terms))
    contract.ln(15)
    contract.cell(95, 10, "Sign: ___________________________", ln=0)
    contract.cell(95, 10, pdf_safe(f"Sign: ___________________________ ({req.co_name})"), ln=1)
    contract_bytes = contract.output(dest="S").encode("latin-1")

    shop = FPDF()
    shop.add_page()
    shop.set_font("Arial", "B", 16)
    shop.cell(0, 10, pdf_safe(f"INTERNAL SHOPPING LIST: {req.job_name.upper()}"), ln=True)
    shop.set_font("Arial", "", 10)
    shop.cell(0, 10, f"Date generated: {date.today()}", ln=True)
    shop.line(10, 25, 200, 25)
    shop.ln(5)
    if req.project_notes:
        shop.set_font("Arial", "I", 10)
        shop.multi_cell(0, 5, pdf_safe(f"NOTES: {req.project_notes}"))
        shop.ln(5)

    device_items = [
        ("Outlets & Plates", req.q_outlets),
        ("Switches & Plates", req.q_switches),
        ("3-Way Switches & Plates", req.q_3way),
        ("Light Fixtures / Octagons", req.q_lights),
        ("Smoke/CO Detectors", req.q_smokes),
        ("Stove Plug/Receptacle", req.q_stove),
        ("Water Heater Connection", req.q_wh),
    ]
    device_items = [(label, qty) for label, qty in device_items if qty > 0]

    wire_items = [
        ("14/2 Romex", f"{w_142:,.0f} ft"),
        ("12/2 Romex", f"{w_122:,.0f} ft"),
        ("14/3 Romex", f"{w_143:,.0f} ft"),
        ("10/2 Romex", f"{w_102:,.0f} ft"),
        ("8/3 Romex", f"{w_83:,.0f} ft"),
    ]

    for title, items in [("DEVICES", device_items), ("WIRE (Estimated)", wire_items)]:
        if not items:
            continue
        shop.set_font("Arial", "B", 12)
        shop.cell(0, 10, title, ln=True)
        shop.set_font("Arial", "", 11)
        for label, qty in items:
            shop.cell(150, 8, label, border=0)
            shop.cell(40, 8, f"QTY: {qty}", border=0, ln=True)
    shop_bytes = shop.output(dest="S").encode("latin-1")

    return {
        "summary": {
            "total_devices": total_devices,
            "billable_hours": round(billable_hours, 1),
            "material_total": round(material_total, 2),
            "labor_total": round(labor_total, 2),
            "tax_amount": round(tax_amount, 2),
            "final_bid": round(final_bid, 2),
            "deposit_amt": round(deposit_amt, 2),
        },
        "contract_pdf_base64": base64.b64encode(contract_bytes).decode("utf-8"),
        "shopping_list_pdf_base64": base64.b64encode(shop_bytes).decode("utf-8"),
    }
