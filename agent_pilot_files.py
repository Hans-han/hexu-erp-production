"""Bounded, local attachment parsing for the isolated ERP assistant."""
import base64
import io
import os
import re
import unicodedata
import zipfile
from decimal import Decimal
from threading import BoundedSemaphore
from xml.etree.ElementTree import ParseError

from invoice_import import _xlsx_rows, _FORMULA, _BAD_CELL

API="/api/agent/file"
MAX_RAW=2*1024*1024
XLSX_BAD=re.compile(r"vba|xl/(?:externalLinks|embeddings|activeX|macrosheets|connections|queryTables)/?",re.I)
ROLES_SAFE={
 "货号","sku","商品","商品名","商品名称","货品名称","品名","规格","数量","件数","订单状态",
 "发货状态","状态","单位","日期","订单号","订单编号","型号","客户","品牌","平台","发货时间",
}
MAX_DISPLAY=40
SLOTS=BoundedSemaphore(2)


def norm(text):
    return re.sub(r"\s+", "",unicodedata.normalize("NFKC",text)).casefold()


def workbook(raw,role):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        files=z.infolist()
        if (len(files)>150 or len({f.filename for f in files})!=len(files)
                or sum(f.file_size for f in files)>8*1024*1024 or any(
                    XLSX_BAD.search(f.filename) or f.flag_bits&1 or f.filename.startswith(("/","\\"))
                    or ".." in f.filename.split("/") or (f.file_size>1_000_000 and f.file_size>200*max(f.compress_size,1)) for f in files)):
            raise ValueError("表格超限或含宏、外部链接、加密内容，请另存为普通 .xlsx")
    headers=None
    visible=[]
    output=[]
    count=0
    formulas=0
    total=Decimal(0)
    qty_errors=0
    qty_seen=0
    qty_slot=None
    for row_no,cells in _xlsx_rows(raw,preview_numbers=True):
        if not cells:
            continue
        if row_no>5001 or max(cells)>=64:
            raise ValueError("仅支持前 5,000 行数据及最多 64 列，请分批处理")
        if headers is None:
            headers={i:str(value)[:80].strip() for i,value in cells.items() if isinstance(value,str) and value.strip()}
            keys=[norm(v) for v in headers.values()]
            if len(set(keys))!=len(keys):
                raise ValueError("第一行有重复表头，请整理后重试")
            visible=[i for i in sorted(headers) if role=="admin" or norm(headers[i]) in ROLES_SAFE]
            if not visible:
                raise ValueError("没有当前岗位可预览的列。第一行请放表头，例如货号、商品、数量")
            qty_indexes=[j for j,i in enumerate(visible) if norm(headers[i]) in ("数量","件数")]
            qty_slot=qty_indexes[0] if len(qty_indexes)==1 else None
            continue
        projected=[]
        for i in visible:
            v=cells.get(i,"")
            if v is _FORMULA or v is _BAD_CELL:
                formulas+=1
                projected.append(None)
            else:
                projected.append(str(v)[:240] if v!="" else None)
        if not any(v is not None for v in projected):
            continue
        count+=1
        if len(output)<MAX_DISPLAY:
            output.append(projected)
        if qty_slot is not None:
            value=projected[qty_slot]
            if value is not None and re.fullmatch(r"[+-]?\d{1,12}(?:\.\d{1,6})?",value):
                qty_seen+=1
                total+=Decimal(value)
            else:
                qty_errors+=1
    if headers is None:
        raise ValueError("未找到可见的工作表数据")
    metrics=[["可读数据行",count],["预览行",len(output)]]
    if qty_slot is not None and qty_seen:
        metrics.append(["数量合计" if not qty_errors else "数量合计（仅有效行）",format(total,'f')])
    if qty_errors:
        metrics.append(["数量缺失或无效",qty_errors])
    if formulas:
        metrics.append(["未读取公式或无效单元格",formulas])
    blocked=len(headers)-len(visible)
    if blocked:
        metrics.append(["未展示列",blocked])
    return dict(answer="已在本机读取首个可见工作表。表格不执行公式，也不回写 ERP。",
                card=dict(title="Excel 预览与汇总",source="员工上传 · 本机处理",kind="attachment",
                          columns=[headers[i] for i in visible],rows=output,metrics=metrics))


def pixels(raw,extension):
    if extension==".png" and raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and len(raw)>=33:
        return "image/png",int.from_bytes(raw[16:20],"big"),int.from_bytes(raw[20:24],"big")
    if extension in (".jpg",".jpeg") and raw.startswith(b"\xff\xd8"):
        i=2
        while i+8<len(raw) and raw[i]==255:
            tag=raw[i+1]
            if tag==255:
                i+=1
                continue
            if tag in (0xc0,0xc1,0xc2):
                return "image/jpeg",int.from_bytes(raw[i+7:i+9],"big"),int.from_bytes(raw[i+5:i+7],"big")
            size=int.from_bytes(raw[i+2:i+4],"big")
            if size<2 or tag in (0xd9,0xda):
                break
            i+=2+size
    raise ValueError("图片内容与文件扩展名不符，或不是受支持的 PNG/JPEG")


def offline_text(raw):
    import shutil,subprocess
    from pathlib import Path
    script=Path(__file__).resolve().parent/'ui-preview'/'scripts'/'agent-ocr.cjs'
    node=shutil.which('node')
    if not node or os.getenv('ERP_LOCAL_CONTEXT')!='acceptance':
        return []
    try:
        response=subprocess.run([node,'--max-old-space-size=160',str(script)],input=raw,
            env={'PATH':'/usr/bin:/bin'},stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=15,check=True)
        return response.stdout.decode().strip().splitlines()
    except (OSError,subprocess.SubprocessError,UnicodeError):
        return []

def inspect(filename,encoded,role):
    if not isinstance(filename,str) or len(filename)>180 or not isinstance(encoded,str):
        raise ValueError("请选择受支持的本机文件")
    extension=os.path.splitext(filename)[1].lower()
    if not encoded or len(encoded)>((MAX_RAW+2)//3)*4:
        raise ValueError("单个附件不超过 2 MiB")
    try:
        raw=base64.b64decode(encoded,validate=True)
    except ValueError:
        raise ValueError("附件内容无效") from None
    if not 0<len(raw)<=MAX_RAW:
        raise ValueError("单个附件不超过 2 MiB")
    if extension==".xlsx":
        try:
            return workbook(raw,role)
        except (zipfile.BadZipFile,ParseError,KeyError,TypeError,IndexError,RuntimeError,UnicodeError):
            raise ValueError("无法读取这个 .xlsx，请用 Excel 另存为普通工作簿") from None
    if extension not in (".png",".jpg",".jpeg"):
        raise ValueError("支持 .xlsx、PNG 和 JPEG")
    mime,w,h=pixels(raw,extension)
    if not (0<w<=6000 and 0<h<=6000 and w*h<=12_000_000):
        raise ValueError("图片尺寸过大，请缩小后再试")
    result=dict(answer="已在本机预览图片，没有发给模型。",image=dict(mime=mime,base64=encoded,width=w,height=h))
    import wechat_intake
    source='本机 Apple Vision'
    try:
        lines=wechat_intake._ocr([f"data:{mime};base64,{encoded}"]).splitlines()
    except ValueError:
        lines=offline_text(raw)
        source='本机 Tesseract'
    if not lines:
        return {**result,"answer":"已本机预览，未识别到文字或本机 OCR 尚不可用。没有发给模型。"}
    result["answer"]="已在本机识别图片文字，请核对识别结果；未发送给模型。"
    result["card"]=dict(title="图片文字识别",source=source,kind="attachment",
                        columns=["行号","识别文字"],rows=[[i+1,s[:260]] for i,s in enumerate(lines[:25])])
    return result


def request(environ,method):
    import server
    import agent_pilot
    auth=agent_pilot.access(environ,method)
    data=server.parse_json(environ,max_size=3*1024*1024)
    if set(data)!={"filename","base64"}:
        raise server.ResponseError(400,"请单独上传一个附件")
    if not SLOTS.acquire(blocking=False):
        raise server.ResponseError(429,"本机附件正在处理，请稍后再试")
    try:
        result=inspect(data["filename"],data["base64"],auth[0]["role"])
    finally:
        SLOTS.release()
    agent_pilot.access(environ,method,auth)
    if environ.get('hexu.real_agent') and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance':
        from qa.assistant_history import history
        preview={k:result[k] for k in ('answer','card') if k in result}
        preview['answer']='历史解析结果，未保存附件原件。'
        history(auth,'save',entry=dict(text='附件：'+data['filename'],attachment=True,result=preview))
    return 200,server.json_bytes(result),"application/json",[("Cache-Control","private, no-store")]
