"""Structured, opt-in customer brief intake for WM Design staging.

Only confirmed job briefs are written. Finance and sales-document ledgers are
intentionally not modified by customer intake.
"""
from datetime import datetime, timezone
import hashlib
import threading
import requests

INTAKE_PROMPT = (
    "รับบรีฟงาน WM Design ค่ะ 😊\n"
    "แจ้งประเภทงานที่ต้องการก่อนนะคะ เช่น ป้ายหน้าร้าน เมนู สติกเกอร์ โลโก้ หรืองานพิมพ์\n"
    "พิมพ์ ยกเลิก เพื่อหยุดการรับบรีฟได้ค่ะ"
)
FIELDS = [
    ("service", "ต้องการทำงานประเภทไหนคะ?"),
    ("dimensions", "ขนาดงาน (กว้าง × สูง พร้อมหน่วย) เท่าไรคะ? ถ้ายังไม่ทราบ พิมพ์ว่ายังไม่ทราบได้ค่ะ"),
    ("quantity", "ต้องการจำนวนกี่ชิ้น/ชุดคะ?"),
    ("location", "สถานที่จัดส่งหรือติดตั้งอยู่ที่ไหนคะ? ถ้าไม่มี พิมพ์ว่าไม่มีค่ะ"),
    ("reference", "มีภาพตัวอย่าง ไฟล์โลโก้ หรือข้อความที่ต้องการไหมคะ? ส่งไฟล์ได้เลย หรือพิมพ์ว่าไม่มีค่ะ"),
    ("needed_date", "ต้องการใช้งานภายในวันที่เท่าไรคะ?"),
    ("customer_name", "ขอชื่อผู้ติดต่อสำหรับอ้างอิงงานค่ะ"),
    ("phone", "ขอเบอร์โทรศัพท์สำหรับให้แอดมินติดต่อกลับค่ะ"),
    ("budget", "มีงบประมาณที่ตั้งไว้ไหมคะ? หากยังไม่กำหนด พิมพ์ว่ายังไม่กำหนดได้ค่ะ"),
]
_states = {}
_lock = threading.RLock()


def _url(spreadsheet_id, tab, a1):
    quoted = "'" + tab.replace("'", "''") + "'"
    encoded = requests.utils.quote(f"{quoted}!{a1}", safe="")
    return f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}/values/{encoded}"


def _ensure_tab(sheets_request, spreadsheet_id, tab, headers):
    base = "https://sheets.googleapis.com/v4/spreadsheets/" + spreadsheet_id
    meta = sheets_request("GET", base, params={"fields": "sheets.properties.title"}).json()
    titles = {s.get("properties", {}).get("title") for s in meta.get("sheets", [])}
    if tab not in titles:
        sheets_request("POST", base + ":batchUpdate", json={"requests": [{"addSheet": {"properties": {"title": tab}}}]})
    current = sheets_request("GET", _url(spreadsheet_id, tab, "A1:Z1")).json().get("values", [])
    if not current or not any(str(v).strip() for v in current[0]):
        end_col = chr(64 + len(headers))
        sheets_request("PUT", _url(spreadsheet_id, tab, "A1:" + end_col + "1"), params={"valueInputOption": "RAW"}, json={"values": [headers]})
    elif current[0] != headers:
        raise RuntimeError("Header schema mismatch for " + tab)


def _append(sheets_request, spreadsheet_id, tab, col_end, row):
    sheets_request(
        "POST", _url(spreadsheet_id, tab, f"A:{col_end}") + ":append",
        params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
        json={"majorDimension": "ROWS", "values": [row]},
    )


def _customer_key(salt, source_user_id):
    return hashlib.sha256(f"{salt}:{source_user_id}".encode("utf-8")).hexdigest()[:20]


def handle_intake(user_id, text, image_received, config, sheets_request):
    """Return reply text if intake command/state handled; otherwise None."""
    message = (text or "").strip()
    if not message and not image_received:
        return None
    key = (config.get("source", "LINE"), user_id)
    with _lock:
        state = _states.get(key)
        if message in {"เริ่มรับงาน", "ขอราคา", "สั่งทำ", "รับบรีฟ"} and state is None:
            _states[key] = {"index": 0, "data": {}, "confirmed": False}
            return INTAKE_PROMPT
        if state is None:
            return None
        if message.casefold() in {"ยกเลิก", "ยกเลิกรับบรีฟ"}:
            _states.pop(key, None)
            return "ยกเลิกการรับบรีฟแล้วค่ะ หากต้องการเริ่มใหม่ พิมพ์ “เริ่มรับงาน” ได้เลยค่ะ"
        if message in {"ยืนยันบรีฟ", "ยืนยันข้อมูล"}:
            data = state["data"]
            missing = [name for name, _ in FIELDS if name not in data]
            if missing:
                return "ยังมีข้อมูลที่ต้องกรอกค่ะ " + FIELDS[state["index"]][1]
            if state.get("confirmed"):
                return "บรีฟนี้ส่งให้ระบบแล้วค่ะ แอดมินจะตรวจสอบรายละเอียดและยืนยันราคาอีกครั้งนะคะ"
            try:
                jobs_id = config.get("jobs_sheet_id", "")
                crm_id = config.get("crm_sheet_id", "")
                jobs_tab = config.get("jobs_tab", "รายการงานและกำไร")
                crm_tab = config.get("crm_tab", "ประวัติรวม")
                if not jobs_id or not crm_id:
                    raise RuntimeError("Staging jobs/CRM sheet IDs are not configured")
                now = datetime.now(timezone.utc).astimezone().isoformat(timespec="minutes")
                detail = " | ".join(f"{label}: {data[field]}" for field, label in [
                    ("service", "ประเภทงาน"), ("dimensions", "ขนาด"), ("quantity", "จำนวน"),
                    ("location", "สถานที่"), ("reference", "ไฟล์/ตัวอย่าง"),
                    ("needed_date", "วันที่ต้องการ"), ("budget", "งบประมาณ"),
                    ("phone", "เบอร์ติดต่อ")
                ])
                customer = data["customer_name"]
                # The job tracker schema shown by the owner: status, date, customer,
                # work details, total, paid, withholding, balance, cost, net profit.
                jobs_headers = ["สถานะ", "วันที่", "ลูกค้า", "รายละเอียดงาน", "ยอดรวม", "ชำระแล้ว", "หัก 3%", "ยอดค้าง", "ต้นทุนรวม", "กำไรสุทธิ"]
                crm_headers = ["ลูกค้า / ข้อความอ้างอิง", "วันที่", "รายละเอียดงาน / รายการ", "ยอด (บาท)", "สถานะ / ประเภท", "ไฟล์และแท็บ", "แหล่งต้นทาง"]
                _ensure_tab(sheets_request, jobs_id, jobs_tab, jobs_headers)
                _ensure_tab(sheets_request, crm_id, crm_tab, crm_headers)
                _append(sheets_request, jobs_id, jobs_tab, "J", ["WAITING", now, customer, detail, "", "", "", "", "", ""])
                _append(sheets_request, crm_id, crm_tab, "G", [customer, now, detail, "", "รอตรวจสอบราคา", data.get("reference", ""), config.get("source", "LINE Official Account")])
                state["confirmed"] = True
                return (
                    "รับบรีฟเรียบร้อยแล้วค่ะ ✅\n"
                    f"ผู้ติดต่อ: {customer}\n"
                    f"ประเภทงาน: {data['service']}\n"
                    f"ขนาด: {data['dimensions']}\n"
                    f"จำนวน: {data['quantity']}\n"
                    "ส่งให้แอดมินตรวจสอบราคา วัสดุ และกำหนดส่งก่อนยืนยันนะคะ "
                    "ยังไม่มีการยืนยันราคา รับชำระเงิน หรือออกเอกสารค่ะ"
                )
            except Exception:
                return "บันทึกบรีฟไม่สำเร็จค่ะ ข้อมูลยังไม่ถูกยืนยันในระบบ แอดมินจะตรวจสอบให้นะคะ"
        if state["index"] < len(FIELDS):
            field, _ = FIELDS[state["index"]]
            answer = "[ลูกค้าส่งภาพ/ไฟล์อ้างอิง]" if image_received and not message else message
            state["data"][field] = answer[:1000]
            state["index"] += 1
        if state["index"] < len(FIELDS):
            return FIELDS[state["index"]][1]
        data = state["data"]
        return (
            "สรุปบรีฟงาน WM Design ค่ะ กรุณาตรวจสอบ\n"
            + "\n".join(f"• {label}: {data[field]}" for field, label in FIELDS)
            + "\n\nหากถูกต้อง พิมพ์ “ยืนยันบรีฟ” เพื่อส่งให้แอดมินตรวจสอบ "
            "หรือพิมพ์ “ยกเลิก” เพื่อหยุดค่ะ"
        )
