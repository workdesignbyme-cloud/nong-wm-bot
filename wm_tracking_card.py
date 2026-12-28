"""Pure LINE Flex Message construction. No API calls, tokens or source records."""
import re
from wm_tracking import ALLOWED_STATUS, HANDOFF, FALLBACK_PROMPT, PROMPT, _safe_name

ESPRESSO="#2E2117"
CREAM="#FCF8F0"
MUTED="#6D5848"
GOLD="#B28856"
LIGHT="#E5DACA"
WHITE="#FFFFFF"

def _text(value, color=ESPRESSO, size="sm", weight="regular"):
    return {"type":"text","text":value,"color":color,"size":size,
            "weight":weight,"wrap":True}

def _row(label, active):
    return {"type":"box","layout":"horizontal","spacing":"sm","contents":[
        dict(_text("●" if active else "○", GOLD if active else MUTED, "sm"),flex=0),
        dict(_text(label, ESPRESSO if active else MUTED,"sm","bold" if active else "regular"),flex=1)
    ]}

def _card(heading, components):
    return {"type":"flex","altText":"WM Design | ติดตามงาน",
            "contents":{"type":"bubble","size":"mega",
                "header":{"type":"box","layout":"vertical","backgroundColor":ESPRESSO,
                          "paddingAll":"16px","contents":[
                    _text("WM DESIGN",WHITE,"lg","bold"),
                    _text(heading,"#F2E3D0","xs")
                ]},
                "body":{"type":"box","layout":"vertical","backgroundColor":CREAM,
                        "paddingAll":"18px","spacing":"md","contents":components}}}

def _verification(reply, pending=False, secure=False):
    # The non-revealing fallback never claims a production stage, name or status.
    contents=[
        _text("รอแอดมินตรวจสอบ" if pending else "รอข้อมูลสำหรับตรวจสอบ",ESPRESSO,"lg","bold"),
        _text("ยังไม่ได้ยืนยันสถานะงานจริง" if pending else
              "ระบุเบอร์โทรที่เคยแจ้ง หรือชื่อพร้อมเบอร์ใหม่",MUTED,"sm"),
        {"type":"separator","color":LIGHT},
        _row("1. ส่งเบอร์โทร หรือชื่อและเบอร์ใหม่",not pending),
        _row("2. แอดมินตรวจเจ้าของงาน",pending),
        _row("3. รับแจ้งสถานะงาน",False),
        {"type":"separator","color":LIGHT},
        _text(HANDOFF if pending else (PROMPT if secure else FALLBACK_PROMPT),MUTED,"xs"),
    ]
    if secure and pending:
        match=re.search(r"รหัสให้แอดมินตรวจสอบ: (T-[A-Z2-7]{16})$",reply.text)
        if match: contents.append(_text("รหัสให้แอดมินตรวจสอบ: "+match.group(1),ESPRESSO,"sm","bold"))
    return _card("ตรวจสอบสถานะงาน",contents)

def _stage_rows(status):
    # Stages are an illustrative sequence. Do not assert completed historical
    # steps. Replace the active stage label with the exact approved status,
    # and avoid suggesting installation when fulfillment is pickup/shipping.
    steps=["รอออกแบบ","รอตรวจแบบ","กำลังผลิต","นัดติดตั้ง","เสร็จแล้ว"]
    if status=="รอแอดมินตรวจสอบ":
        steps.insert(0,status); active=0
    elif status in {"รอออกแบบ","กำลังออกแบบ"}: active=0
    elif status=="รออนุมัติแบบ": active=1
    elif status in {"รอผลิต","กำลังผลิต"}: active=2
    elif status in {"รอติดตั้ง","กำลังติดตั้ง"}: active=3
    elif status in {"พร้อมรับงาน","จัดส่งแล้ว"}:
        steps[3]=status; active=3
    else: active=4
    steps[active]=status
    # Every non-current step remains neutral: there are no "completed" ticks.
    return [_row(s,i==active) for i,s in enumerate(steps)]

def make_line_message(reply, *, allow_status=False):
    kind=getattr(reply,"card_kind","")
    if kind=="verification":
        return _verification(reply,secure=allow_status)
    if kind=="admin_pending":
        return _verification(reply,pending=True,secure=allow_status)
    if kind=="authorized_status":
        name=getattr(reply,"display_name","")
        statuses=getattr(reply,"statuses",())
        if (not allow_status or not _safe_name(name) or not statuses or len(statuses)>10
            or any(s not in ALLOWED_STATUS for s in statuses)):
            # Even accidental authorized payload in fallback cannot reveal it.
            return {"type":"text","text":HANDOFF}
        components=[_text("ชื่อลูกค้า",MUTED,"xs"),_text(name,ESPRESSO,"lg","bold"),
                    _text("สถานะงานปัจจุบัน",MUTED,"xs")]
        if len(statuses)==1:
            status=statuses[0]
            components += [_text(status,ESPRESSO,"lg","bold"),{"type":"separator","color":LIGHT},
                _text("ขั้นตอนตัวอย่าง (ขึ้นกับประเภทงาน)",MUTED,"xs")]
            components += _stage_rows(status)
            components.append(_text("● คือสถานะที่ยืนยันล่าสุด ขั้นอื่นไม่ใช่การยืนยันว่าผ่านแล้ว",MUTED,"xs"))
        else:
            components.extend(_row(s,True) for s in statuses)
        return _card("สถานะงานของคุณ",components)
    return {"type":"text","text":reply.text}
