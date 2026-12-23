"""Private payment bridge for WM Design. Disabled without explicit configuration."""
import base64
import hmac
import io
import logging
import re
from urllib.parse import quote

import requests
from flask import send_file, request, jsonify

log = logging.getLogger(__name__)
REF = re.compile(r'^[A-Za-z0-9_-]{6,120}$')
TOKEN = re.compile(r'^[a-f0-9]{64}$')


class PaymentError(Exception):
    pass


class PaymentFlow:
    def __init__(self, url='', secret='', gemini_key='', admin_id='', line_token='', public_url='',
                 http=requests):
        self.url, self.secret = url.strip(), secret.strip()
        self.gemini_key, self.admin_id = gemini_key, admin_id
        self.line_token, self.public_url = line_token, public_url.rstrip('/')
        self.http = http

    @property
    def enabled(self):
        return bool(self.url.startswith('https://script.google.com/') and
                    len(self.secret) >= 32 and self.admin_id and self.line_token)

    def api(self, action, **params):
        if not self.enabled:
            raise PaymentError('ระบบยังไม่ได้เปิดใช้งาน')
        try:
            response = self.http.post(self.url, json={'action': action, 'secret': self.secret, **params},
                                      timeout=(10, 50))
            response.raise_for_status()
            envelope = response.json()
            if not envelope.get('ok'):
                raise PaymentError(str(envelope.get('error') or 'ตรวจรายการไม่สำเร็จ'))
            return envelope.get('data', envelope)
        except PaymentError:
            raise
        except (requests.RequestException, ValueError, TypeError):
            # Never log request bodies, receipt tokens or image data.
            raise PaymentError('ติดต่อระบบบัญชีไม่ได้ กรุณาตรวจอีกครั้ง') from None

    def push(self, user, message, retry_key=None):
        if not user or not self.line_token:
            return False
        try:
            headers = {'Authorization': f'Bearer {self.line_token}', 'Content-Type': 'application/json'}
            if retry_key:
                headers['X-Line-Retry-Key'] = retry_key
            response = self.http.post('https://api.line.me/v2/bot/message/push', headers=headers,
                                      json={'to': user, 'messages': [{'type':'text','text':message[:4900]}]},
                                      timeout=15)
            if retry_key and response.status_code == 409 and response.headers.get('X-Line-Accepted-Request-Id'):
                return True
            response.raise_for_status()
            return True
        except requests.RequestException:
            log.warning('Payment notification failed; may be retried via admin command')
            return False

    def ocr(self, image):
        if not self.gemini_key:
            return None
        prompt = (
            'Classify this image. Only if it is an actual Thai bank transfer slip addressed to WM Design / '
            'เวิร์คดีไซน์ or วัลภา เพ็ชรไทย (or an account clearly ending 13702-2), return '
            'JSON {is_slip:true,recipient_matches:true,ref:string,amount:number,date:string,sender:string}. '
            'If it is a transfer slip to another or uncertain recipient, return {is_slip:true,recipient_matches:false}. '
            'If not a transfer slip return {is_slip:false}. Never guess missing values. This checks image only, not settlement.'
        )
        try:
            response = self.http.post(
                'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent',
                headers={'x-goog-api-key':self.gemini_key},
                json={'contents':[{'parts':[{'text':prompt},{'inline_data':{'mime_type':'image/jpeg','data':image}}]}],
                      'generationConfig':{'temperature':0,'responseMimeType':'application/json'}}, timeout=(10,35))
            response.raise_for_status()
            import json
            result = json.loads(response.json()['candidates'][0]['content']['parts'][0]['text'])
            return result if isinstance(result,dict) else None
        except (requests.RequestException, KeyError, IndexError, ValueError, TypeError):
            log.warning('Payment image classification unavailable')
            return None

    def link(self, data):
        ref, token = str(data.get('ref','')), str(data.get('downloadToken',''))
        if REF.fullmatch(ref) and TOKEN.fullmatch(token):
            return f'{self.public_url}/receipt/{quote(ref,safe="")}/{token}'
        return ''

    def receipt_message(self,data):
        result=f"🟢 ยืนยันการรับชำระแล้วค่ะ\nยอดรับ {data['amount']:,.2f} บาท\nใบเสร็จ {data.get('receipt','')}"
        if 'remaining' in data:
            result+=f"\nยอดคงเหลือ {data['remaining']:,.2f} บาท"
        url=self.link(data)
        return result+ (f'\nดาวน์โหลดใบเสร็จ PDF: {url}' if url else '')

    def report_text(self):
        d=self.api('report',admin=True)
        lines=[f"📋 งานค้าง WM Design\nทั้งหมด {d['open']} งาน | รอ {d['waiting']} | กำลังทำ {d['working']}\nยอดค้างรวม {d['due']:,.2f} บาท"]
        for row in d.get('rows',[])[:20]:
            lines.append(f"{row['customer'][:80]} | {row['status']} | ค้าง {row['remaining']:,.2f} บาท | {row['key']}")
        if d['open']>20:
            lines.append('ดูรายการทั้งหมดในชีตงาน')
        return '\n'.join(lines)

    def candidates_text(self,data):
        lines=[f"REF {data['ref']} | {data['amount']:,.2f} บาท",f"ชื่อ: {data.get('customer') or '-'}",f"งาน: {data.get('detail') or '-'}",f"สถานะ: {data['state']}"]
        for m in data.get('matches',[])[:10]:
            lines.append(f"งาน {m['key']} | {m['customer'][:70]} | ค้าง {m['due']/100:,.2f} บาท")
        if not data.get('matches'):
            lines.append('ยังไม่พบงานชื่อและยอดตรงกัน; ให้เช็กชีต/ระบุชื่องานก่อน')
        lines.append('เมื่อตรวจเงินเข้าจริงแล้ว: ยืนยันสลิป REF | รหัสงาน | ชื่อลูกค้า | รายละเอียดงาน')
        return '\n'.join(lines)

    def command(self,user,text):
        if not self.enabled:
            return None
        admin=hmac.compare_digest(str(user),str(self.admin_id))
        msg=(text or '').strip()
        if not admin and (msg.startswith(('รับสลิป ','ตรวจสลิป ','ยืนยันสลิป ','ส่งใบเสร็จซ้ำ ')) or msg in ('งานค้างทั้งหมด','สรุปงานค้าง','เงินค้าง','สลิปรอตรวจ')):
            return 'คำสั่งนี้สำหรับแอดมินของ WM Design เท่านั้นค่ะ'
        if admin and msg in ('งานค้างทั้งหมด','สรุปงานค้าง','เงินค้าง'):
            return self.report_text()
        if admin and msg == 'สลิปรอตรวจ':
            d=self.api('pending',admin=True)
            return '🧾 สลิปรอตรวจ\n'+ ('\n'.join(f"{r['ref']} | {r['amount']:,.2f} บาท | {r.get('customer','')}" for r in d) or 'ไม่มีรายการ')
        if msg.startswith('ข้อมูลสลิป '):
            parts=[p.strip() for p in msg[len('ข้อมูลสลิป '):].split('|')]
            if len(parts)!=3 or not REF.fullmatch(parts[0]) or not all(parts):
                return 'พิมพ์ ข้อมูลสลิป REF | ชื่อลูกค้า | รายละเอียดงาน ค่ะ'
            d=self.api('details',ref=parts[0],owner=user,admin=admin,customer=parts[1],detail=parts[2])
            if not admin:
                self.push(self.admin_id,f"🧾 ลูกค้าแจ้งข้อมูลรับเงินแล้ว REF {d['ref']}\nตรวจสลิป {d['ref']}")
            return 'รับข้อมูลแล้วค่ะ รอตรวจยอดเงินจริงก่อนออกใบเสร็จ'
        if admin and msg.startswith('รับสลิป '):
            ref=msg[len('รับสลิป '):].strip()
            if not REF.fullmatch(ref): return 'พิมพ์ รับสลิป REF'
            self.api('import',ref=ref,owner=user,admin=True)
            return self.candidates_text(self.api('get',ref=ref,owner=user,admin=True))
        if admin and msg.startswith('ตรวจสลิป '):
            ref=msg[len('ตรวจสลิป '):].strip()
            if not REF.fullmatch(ref): return 'พิมพ์ ตรวจสลิป REF'
            return self.candidates_text(self.api('get',ref=ref,owner=user,admin=True))
        if admin and msg.startswith(('ยืนยันสลิป ','ส่งใบเสร็จซ้ำ ')):
            retry=msg.startswith('ส่งใบเสร็จซ้ำ ')
            prefix='ส่งใบเสร็จซ้ำ ' if retry else 'ยืนยันสลิป '
            p=[x.strip() for x in msg[len(prefix):].split('|')]
            if not p or not REF.fullmatch(p[0]) or (not retry and len(p) not in (1,2,4)):
                return 'พิมพ์ ยืนยันสลิป REF | รหัสงาน | ชื่อลูกค้า | รายละเอียดงาน'
            if retry:
                d=self.api('get',ref=p[0],owner=user,admin=True)
                if d.get('state')!='ISSUED': return 'ยังไม่ออกใบเสร็จ กรุณาตรวจรายการก่อนค่ะ'
            else:
                d=self.api('approve',ref=p[0],owner=user,admin=True,
                           jobKey=p[1] if len(p)>1 else '', customer=p[2] if len(p)==4 else '',
                           detail=p[3] if len(p)==4 else '')
            receipt=self.receipt_message(d)
            if d.get('source')=='customer' and d.get('owner')!=user:
                delivered=self.push(d['owner'],receipt)
                receipt += '\n'+ ('ส่งใบเสร็จให้ลูกค้าแล้วค่ะ' if delivered else 'ยังส่งให้ลูกค้าไม่ได้ พิมพ์ ส่งใบเสร็จซ้ำ '+p[0])
            return receipt
        return None

    def handle(self,user,text,image=None):
        if not self.enabled:
            return None
        try:
            reply=self.command(user,text)
            if reply is not None or not image:
                return reply
            d=self.ocr(image)
            if not d or not d.get('is_slip'):
                return None
            if not d.get('recipient_matches') or not REF.fullmatch(str(d.get('ref',''))) or not d.get('amount') or not d.get('date'):
                return 'เห็นว่าเป็นสลิปค่ะ แต่ข้อมูลยังไม่ชัดเจน ขอรูปเต็มที่เห็นยอด วันเวลา เลขอ้างอิงและบัญชีผู้รับนะคะ'
            data=self.api('register',ref=d['ref'],amount=d['amount'],date=d['date'],sender=d.get('sender',''),
                          owner=user,image=image,admin=False)
            self.push(self.admin_id,f"🧾 รับสลิปรอตรวจ REF {data['ref']} | {data['amount']:,.2f} บาท\nตรวจสลิป {data['ref']}")
            return (f"ได้รับหลักฐานการโอน {data['amount']:,.2f} บาทแล้วค่ะ ยังไม่ใช่การยืนยันเงินเข้า\n"
                    f"REF {data['ref']}\nกรุณาพิมพ์ ข้อมูลสลิป {data['ref']} | ชื่อลูกค้า | รายละเอียดงาน")
        except PaymentError as exc:
            if str(user)==str(self.admin_id):
                return f'⚠️ {exc}'
            return 'รับเรื่องแล้วค่ะ ระบบยังไม่สามารถยืนยันการชำระได้ กรุณารอแอดมินตรวจสอบนะคะ'

    def register_routes(self,app):
        @app.get('/receipt/<ref>/<token>')
        def wm_receipt_download(ref,token):
            if not self.enabled or not REF.fullmatch(ref) or not TOKEN.fullmatch(token):
                return 'Not found',404
            try:
                data=self.api('pdf',ref=ref,downloadToken=token,admin=True)
                result=send_file(io.BytesIO(base64.b64decode(data['base64'],validate=True)),
                                 mimetype='application/pdf',download_name=data['filename'],
                                 as_attachment=True,conditional=False,max_age=0)
                result.headers['Cache-Control']='private, no-store'
                result.headers['Referrer-Policy']='no-referrer'
                return result
            except (PaymentError,ValueError,KeyError):
                return 'Not found',404

        @app.post('/wm-payment/daily')
        def wm_payment_daily():
            supplied=request.headers.get('X-WM-Payment-Secret','')
            if not self.enabled or not hmac.compare_digest(supplied,self.secret):
                return jsonify(ok=False),401
            try:
                message=self.report_text()
                retry=request.headers.get('X-WM-Retry-Key')
                return (jsonify(ok=True),200) if self.push(self.admin_id,message,retry) else (jsonify(ok=False),503)
            except PaymentError:
                return jsonify(ok=False),503
