"""Free-form brief intake for WM Design LINE OA."""
from datetime import datetime, timezone
import threading
import requests

_states = {}
_lock = threading.RLock()

START_REPLY = (
    "ขอบคุณที่ติดต่อ WM Design ค่ะ 😊\n"
    "ส่งรายละเอียดงาน ขนาด จำนวน สถานที่ รูปตัวอย่าง หรือไฟล์ที่เกี่ยวข้องมาได้เลยนะคะ "
    "ส่งได้หลายข้อความตามสะดวกค่ะ\n"
    "เมื่อส่งข้อมูลครบแล้ว พิมพ์คำว่า “ครบ” ได้เลยค่ะ ระหว่างนี้ระบบจะรอรับข้อมูลก่อนนะคะ"
)

_INTAKE_KEYWORDS = (
    "ขอราคา", "สอบถามราคา", "ประเมินราคา", "เท่าไหร่", "ราคา", "quotation", "quote",
    "สนใจทำ", "สนใจสั่ง", "สั่งทำ", "สั่งผลิต", "รับทำ", "ผลิต", "ออกแบบ",
    "ทำป้าย", "ป้าย", "เมนู", "สติกเกอร์", "สติ๊กเกอร์", "ไวนิล", "นามบัตร",
    "โลโก้", "ติดตั้ง", "พิมพ์", "กล่องไฟ", "ป้ายไฟ", "หน้าร้าน", "banner",
    "แบนเนอร์", "ฉลาก", "บรรจุภัณฑ์", "งานพิมพ์", "ทำร้าน", "รีโนเวท"
)
_NON_INTAKE_EXACT = {"สวัสดี", "สวัสดีค่ะ", "สวัสดีครับ", "หวัดดี", "ขอบคุณ", "ขอบคุณค่ะ", "ขอบคุณครับ"}

def is_intake_request(user_id, text, image_received=False, source="LINE Official Account"):
    key = (source, user_id)
    with _lock:
        if key in _states:
            return True
    normalized = " ".join((text or "").strip().casefold().split())
    if not normalized or normalized in _NON_INTAKE_EXACT:
        return False
    return any(term.casefold() in normalized for term in _INTAKE_KEYWORDS)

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
        sheets_request("PUT", _url(spreadsheet_id, tab, "A1:" + end_col + "1"),
                       params={"valueInputOption": "RAW"}, json={"values": [headers]})
    elif current[0] != headers:
        raise RuntimeError("Header schema mismatch for " + tab)

def _append(sheets_request, spreadsheet_id, tab, col_end, row):
    sheets_request("POST", _url(spreadsheet_id, tab, f"A:{col_end}") + ":append",
                   params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
                   json={"majorDimension": "ROWS", "values": [row]})

def _review(state):
    preview = "\n".join(f"• {item}" for item in state["items"])
    return ("น้อง WM ตรวจสอบและรวบรวมข้อมูลที่ได้รับแล้วค่ะ กรุณาตรวจสอบรายการด้านล่างอีกครั้งนะคะ\n\n"
            + preview
            + "\n\nหากข้อมูลถูกต้อง กรุณาพิมพ์คำว่า “ยืนยัน” ส่งกลับมาในแชตนี้ค่ะ "
              "ระบบจึงจะบันทึกรับบรีฟและส่งให้แอดมินตรวจสอบต่อค่ะ\n"
              "หากต้องการเพิ่มหรือแก้ไขข้อมูล พิมพ์ “แก้ไข” แล้วส่งรายละเอียดเพิ่มเติมได้เลยค่ะ")

def handle_intake(user_id, text, image_received, config, sheets_request):
    """Collect free-form messages; respond to completion marker, then save on confirmation."""
    message = (text or "").strip()
    if not message and not image_received:
        return None
    key = (config.get("source", "LINE"), user_id)
    parts = [p.strip() for p in message.splitlines() if p.strip()]
    if not parts and image_received:
        parts = ["[ลูกค้าส่งรูป/ไฟล์ประกอบงาน]"]
    with _lock:
        state = _states.get(key)
        if any(p.casefold() in {"ยกเลิก", "ยกเลิกรับบรีฟ"} for p in parts):
            _states.pop(key, None)
            return "ยกเลิกการรวบรวมรายละเอียดแล้วค่ะ หากต้องการส่งงานใหม่ สามารถพิมพ์รายละเอียดเข้ามาได้เลยค่ะ"
        new_state = state is None
        if new_state:
            state = {"items": [], "phase": "collecting", "saved": False}
            _states[key] = state
            if parts and parts[0].casefold() == "ครบ":
                return "ยังไม่ได้รับรายละเอียดค่ะ ส่งข้อมูลหรือรูปตัวอย่างก่อน แล้วพิมพ์ “ครบ” นะคะ"
        if state["phase"] == "collecting":
            completed = False
            for part in parts:
                if part.casefold() == "ครบ":
                    completed = True
                    break
                state["items"].append(part)
            if image_received and not any("[ลูกค้าส่งรูป/ไฟล์" in p for p in parts):
                state["items"].append("[ลูกค้าส่งรูป/ไฟล์ประกอบงาน]")
            if completed:
                if not state["items"]:
                    return "ยังไม่ได้รับรายละเอียดค่ะ ส่งข้อมูลหรือรูปตัวอย่างก่อน แล้วพิมพ์ “ครบ” นะคะ"
                state["phase"] = "review"
                return _review(state)
            return START_REPLY if new_state else None
        if state["phase"] == "review":
            command = (parts[-1] if parts else "").casefold()
            if command in {"แก้ไข", "เพิ่มข้อมูล"}:
                state["phase"] = "collecting"
                state["items"].extend(parts[:-1])
                return "ได้เลยค่ะ ส่งข้อมูลเพิ่มเติมได้เลย แล้วพิมพ์ “ครบ” อีกครั้งนะคะ"
            if command not in {"ยืนยัน", "ยืนยันบรีฟ", "ยืนยันข้อมูล"}:
                state["items"].extend(parts)
                return "ได้รับข้อมูลเพิ่มเติมแล้วค่ะ พิมพ์ “ครบ” อีกครั้งเพื่อดูสรุป หรือพิมพ์ “แก้ไข” เพื่อเพิ่มข้อมูลค่ะ"
            if state["saved"]:
                return "รับบรีฟนี้ไว้แล้วค่ะ แอดมินจะตรวจสอบรายละเอียดและติดต่อกลับนะคะ"
            jobs_id = config.get("jobs_sheet_id", "")
            crm_id = config.get("crm_sheet_id", "")
            if not jobs_id or not crm_id:
                raise RuntimeError("Jobs/CRM sheet IDs are not configured")
            now = datetime.now(timezone.utc).astimezone().isoformat(timespec="minutes")
            detail = "\n".join(state["items"])[:45000]
            customer = config.get("customer_name") or "ลูกค้า LINE (รอระบุชื่อ)"
            jobs_headers = ["สถานะ", "วันที่", "ลูกค้า", "รายละเอียดงาน", "ยอดรวม", "ชำระแล้ว", "หัก 3%", "ยอดค้าง", "ต้นทุนรวม", "กำไรสุทธิ"]
            crm_headers = ["ลูกค้า / ข้อความอ้างอิง", "วันที่", "รายละเอียดงาน / รายการ", "ยอด (บาท)", "สถานะ / ประเภท", "ไฟล์และแท็บ", "แหล่งต้นทาง"]
            # Keep legacy accounting/history tabs untouched; use dedicated bot tabs with a stable schema.
            jobs_tab = config.get("jobs_tab", "WM_BOT_INTAKE")
            crm_tab = config.get("crm_tab", "WM_BOT_CUSTOMERS")
            _ensure_tab(sheets_request, jobs_id, jobs_tab, jobs_headers)
            _ensure_tab(sheets_request, crm_id, crm_tab, crm_headers)
            _append(sheets_request, jobs_id, jobs_tab, "J",
                    ["WAITING", now, customer, detail, "", "", "", "", "", ""])
            _append(sheets_request, crm_id, crm_tab, "G",
                    [customer, now, detail, "", "รอตรวจสอบข้อมูล", "ไฟล์แนบใน LINE (โปรดตรวจสอบในแชต)", config.get("source", "LINE Official Account")])
            state["saved"] = True
            state["phase"] = "saved"
            return "รับรายละเอียดเรียบร้อยแล้วค่ะ ✅\nแอดมินจะตรวจสอบข้อมูลและติดต่อกลับเพื่อสอบถามส่วนที่จำเป็นและประเมินราคาค่ะ ยังไม่มีการยืนยันราคา รับชำระเงิน หรือออกเอกสารนะคะ"
        return None
