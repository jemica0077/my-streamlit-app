"""
ImportDoc Masker - chars 레벨 텍스트 좌표 기반 정밀 마스킹
PDF 크기/해상도 무관하게 정확히 동작
"""

import os, io, json, zipfile
from urllib.parse import quote

from flask import Flask, request, jsonify, Response
from PIL import Image, ImageDraw
import pdfplumber

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

POPPLER_PATH = r"C:\Users\jhyeo\Documents\파이썬\poppler-25.12.0\Library\bin"

MASK_FIELDS = {
    "수입신고필증": [
        {"id": "사업자번호",    "label": "납세의무자 사업자번호", "reason": "개인정보",    "default": True},
        {"id": "수입자상세코드","label": "수입자 상세코드",       "reason": "내부관리코드","default": True},
        {"id": "대표자성명",    "label": "대표자 성명",           "reason": "개인정보",    "default": True},
        {"id": "과세가격USD",   "label": "과세가격 (USD)",        "reason": "영업기밀",    "default": True},
        {"id": "과세가격KRW",   "label": "과세가격 (KRW)",        "reason": "영업기밀",    "default": True},
        {"id": "결제금액",      "label": "결제금액",              "reason": "영업기밀",    "default": True},
        {"id": "환율",          "label": "환율",                  "reason": "영업기밀",    "default": True},
        {"id": "총과세가격USD", "label": "총과세가격 (USD)",       "reason": "영업기밀",    "default": True},
        {"id": "총과세가격KRW", "label": "총과세가격 (KRW)",       "reason": "영업기밀",    "default": True},
        {"id": "운임",          "label": "운임",                  "reason": "영업기밀",    "default": True},
        {"id": "보험료",        "label": "보험료",                "reason": "영업기밀",    "default": True},
        {"id": "납부번호",      "label": "납부번호",              "reason": "내부관리번호","default": True},
        {"id": "세액부가세",    "label": "세액 (부가가치세)",     "reason": "영업기밀",    "default": True},
        {"id": "부가가치세",    "label": "부가가치세 금액",       "reason": "영업기밀",    "default": True},
        {"id": "총세액합계",    "label": "총세액합계",            "reason": "영업기밀",    "default": True},
    ],
    "수입신고확인증": [
        {"id": "대표자성명",   "label": "대표자 성명",        "reason": "개인정보", "default": True},
        {"id": "과세가격USD",  "label": "과세가격 (USD)",     "reason": "영업기밀", "default": True},
        {"id": "총수량",       "label": "총수량",             "reason": "영업기밀", "default": True},
        {"id": "순중량",       "label": "순중량",             "reason": "영업기밀", "default": True},
        {"id": "명세수량",     "label": "제품명세 - 수량",    "reason": "영업기밀", "default": True},
        {"id": "명세순중량",   "label": "제품명세 - 순중량",  "reason": "영업기밀", "default": True},
        {"id": "명세과세가격", "label": "제품명세 - 과세가격","reason": "영업기밀", "default": True},
    ],
}


# ── PDF 파싱 ──────────────────────────────────────────────────
def parse_pdf(file_data):
    if zipfile.is_zipfile(io.BytesIO(file_data)):
        return _parse_zip_pdf(file_data)
    if file_data[:4] == b'%PDF':
        return _parse_normal_pdf(file_data)
    raise ValueError("지원하지 않는 파일 형식입니다.")

def _parse_zip_pdf(file_data):
    with zipfile.ZipFile(io.BytesIO(file_data)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        result = []
        for pi in manifest["pages"]:
            img = Image.open(io.BytesIO(zf.read(pi["image"]["path"]))).copy()
            txt = zf.read(pi["text"]["path"]).decode("utf-8", errors="ignore")
            result.append({"image": img, "text": txt, "page": pi["page_number"]})
        return result

def _parse_normal_pdf(file_data):
    from pdf2image import convert_from_bytes
    images = convert_from_bytes(file_data, dpi=150, poppler_path=POPPLER_PATH)
    texts = []
    try:
        with pdfplumber.open(io.BytesIO(file_data)) as pdf:
            for pg in pdf.pages:
                texts.append(pg.extract_text() or "")
    except Exception:
        texts = [""] * len(images)
    while len(texts) < len(images):
        texts.append("")
    return [{"image": img.copy(), "text": texts[i], "page": i+1}
            for i, img in enumerate(images)]

def detect_doc_type(text):
    if "수 입 신 고 필 증" in text or "갑 지" in text or "수입신고필증" in text:
        return "수입신고필증"
    if "수입신고확인증" in text or "수입식품안전관리" in text:
        return "수입신고확인증"
    return "unknown"


# ── chars 좌표 헬퍼 ──────────────────────────────────────────
def _ci(chars, x0, y0, x1, y1):
    return [c for c in chars
            if c['x0'] >= x0-0.5 and c['x1'] <= x1+1.0
            and c['top'] >= y0-0.5 and c['bottom'] <= y1+0.5]

def _box(chs, pad=2):
    if not chs:
        return None
    return (min(c['x0'] for c in chs)-pad, min(c['top'] for c in chs)-pad,
            max(c['x1'] for c in chs)+pad, max(c['bottom'] for c in chs)+pad)

def _fw(words, kw):
    for w in words:
        if kw in w['text']:
            return w
    return None

def _row(chars, lw, xf, xt, pw):
    x0 = xf if xf is not None else lw['x1']
    x1 = xt if xt is not None else pw
    return _ci(chars, x0, lw['top']-2, x1, lw['bottom']+2)

def _chars_text(chs):
    return ''.join(c['text'] for c in sorted(chs, key=lambda c: c['x0']))


# ── 수입신고필증: 핵심 y좌표 추출 ───────────────────────────
# 이 PDF는 두 줄이 겹쳐 렌더링됨:
#   위 행(y_top): 39과세가격 기준 -8pt 위 = 55총과세가격 기준 -8pt 위 행
#   아래 행(y_bot): 55총과세가격 라벨과 같은 y = 아래 값 행
# 페이지 비율에 맞게 동적으로 y를 계산

def _boxes_필증(chars, words, pw, ph, enabled):
    boxes = []

    def add(fid, chs):
        if fid in enabled:
            b = _box(chs)
            if b:
                boxes.append((fid,)+b)

    # ── 1. 납세의무자 사업자번호 ────────────────────────────
    # "납세의무자" 라벨과 같은 행 우측 (x > 라벨끝, x < 460)
    lw = _fw(words, '납세의무자')
    if lw:
        add('사업자번호', _row(chars, lw, lw['x1'], 460, pw))

    # ── 2. 수입자 상세코드 ──────────────────────────────────
    # "수 입 자" 는 분리된 글자 → chars로 직접 탐색
    # y=148~162 범위에서 x=115~286 (라벨인 68~115 이후 값 부분)
    imja_chars = [c for c in chars if 148 <= c['top'] <= 162 and c['x0'] >= 115 and c['x0'] <= 286]
    add('수입자상세코드', imja_chars)

    # ── 3. 대표자 성명 ─────────────────────────────────────
    lw = _fw(words, '(성명)')
    if lw:
        add('대표자성명', _row(chars, lw, lw['x1'], 286, pw))

    # ── 4. 과세가격 USD ($1,612) ────────────────────────────
    # "39과세가격" 라벨 위 행에 $ 값 위치
    lw = _fw(words, '39과세가격')
    if lw:
        # 라벨 top보다 위에 있는 행 (약 7pt 위)
        y_usd_top = lw['top'] - 12
        y_usd_bot = lw['top'] + 2
        add('과세가격USD', _ci(chars, 118, y_usd_top, 192, y_usd_bot))

        # ── 5. 과세가격 KRW ─────────────────────────────────
        # 라벨 아래 행 (약 6pt 아래)
        y_krw_top = lw['bottom'] - 2
        y_krw_bot = lw['bottom'] + 12
        add('과세가격KRW', _ci(chars, 116, y_krw_top, 192, y_krw_bot))

    # ── 6. 결제금액 ─────────────────────────────────────────
    lw = _fw(words, '54결제금액')
    if lw:
        add('결제금액', _row(chars, lw, 292, 422, pw))

    # ── 7. 환율 ─────────────────────────────────────────────
    # "56" 단어는 x=417, y=550 → 환율값은 x=480~528, 같은 y행
    lw56 = _fw(words, '56')
    if lw56 and lw56['x0'] > 400:  # 89-2CE...256 가 아닌 진짜 56 찾기
        add('환율', _ci(chars, 480, lw56['top']-2, 528, lw56['bottom']+2))
    else:
        # 직접 "환" 글자 위치로 찾기
        hwan_chars = [c for c in chars if c['text'] == '환' and 545 <= c['top'] <= 558]
        if hwan_chars:
            hy = hwan_chars[0]['top']
            add('환율', _ci(chars, 480, hy-2, 528, hy+10))

    # ── 8~12. 55총과세가격 기준으로 위/아래 두 행 값 계산 ──
    lw55 = _fw(words, '55총과세가격')
    if lw55:
        # 55라벨의 y 구조:
        # 위 행(y_up): 55라벨 top - 12 ~ top + 2  → $23,955 / 57운임값(848,925) / 64납부번호
        # 아래 행(y_dn): 55라벨 bottom - 2 ~ bottom + 12 → ￦35,197,400 / 58보험료(26,593)
        y_up_top = lw55['top'] - 12
        y_up_bot = lw55['top'] + 2
        y_dn_top = lw55['bottom'] - 2
        y_dn_bot = lw55['bottom'] + 12

        # 8. 총과세가격 USD ($23,955): 위 행, x=118~192
        add('총과세가격USD', _ci(chars, 118, y_up_top, 192, y_up_bot))
        # 9. 총과세가격 KRW (￦35,197,400): 아래 행, x=116~192
        add('총과세가격KRW', _ci(chars, 116, y_dn_top, 192, y_dn_bot))
        # 10. 운임 (848,925): 위 행, x=260~295
        add('운임',    _ci(chars, 260, y_up_top, 295, y_up_bot))
        # 11. 보험료 (26,593): 아래 행, x=264~296
        add('보험료',  _ci(chars, 264, y_dn_top, 296, y_dn_bot))
        # 12. 납부번호 (012-11-25-00092551): 위 행, x=465~540
        add('납부번호', _ci(chars, 465, y_up_top, 540, y_up_bot))

    # ── 13. 세액 부가가치세 (236,896) ───────────────────────
    lw10 = _fw(words, '10.00')
    if lw10:
        add('세액부가세', _ci(chars, 278, lw10['top']-2, 316, lw10['bottom']+2))

    # ── 14. 부가가치세 금액 (3,519,740) ─────────────────────
    matches = [w for w in words if '부가가치세' in w['text'] and '과표' not in w['text']]
    if matches:
        lw2 = matches[0]
        add('부가가치세', _row(chars, lw2, lw2['x1'], 200, pw))

    # ── 15. 총세액합계 (3,519,740) ─────────────────────────
    lw = _fw(words, '63총세액합계')
    if lw:
        add('총세액합계', _ci(chars, lw['x1'], lw['top']-2, 192, lw['bottom']+2))

    return boxes


# ── 수입신고확인증 마스킹 박스 계산 ──────────────────────────
def _boxes_확인증(chars, words, pw, ph, enabled):
    boxes = []

    def add(fid, chs):
        if fid in enabled:
            b = _box(chs)
            if b:
                boxes.append((fid,)+b)

    for w in words:
        if '대표자' in w['text']:
            chs = _row(chars, w, w['x1'], pw, pw)
            if chs:
                add('대표자성명', chs)
                break

    for w in words:
        if '과세가격' in w['text'] and '과표' not in w['text']:
            chs = _row(chars, w, w['x1'], 500, pw)
            if chs:
                add('과세가격USD', chs)
                break

    lw = _fw(words, '총수량')
    if lw:
        add('총수량', _row(chars, lw, lw['x1'], 500, pw))

    lw = _fw(words, '순중량')
    if lw:
        add('순중량', _row(chars, lw, lw['x1'], pw, pw))

    tbl_header = _fw(words, '수량')
    if tbl_header:
        dy0 = tbl_header['bottom']
        for w in words:
            if w['top'] > dy0 and w['top'] < dy0 + 50:
                if 540 <= w['x0'] <= 625:
                    add('명세수량',     _ci(chars, 538, w['top']-2, 625, w['bottom']+2))
                if 625 <= w['x0'] <= 710:
                    add('명세순중량',   _ci(chars, 623, w['top']-2, 710, w['bottom']+2))
                if 710 <= w['x0'] <= 800:
                    add('명세과세가격', _ci(chars, 708, w['top']-2, 800, w['bottom']+2))

    return boxes


# ── 마스킹 박스 통합 ─────────────────────────────────────────
def find_mask_boxes(file_data, doc_type, enabled_fields):
    all_boxes = []
    with pdfplumber.open(io.BytesIO(file_data)) as pdf:
        for pidx, page in enumerate(pdf.pages):
            pw, ph = page.width, page.height
            chars = page.chars
            words = page.extract_words(keep_blank_chars=False, x_tolerance=5, y_tolerance=5)
            if doc_type == "수입신고필증":
                bs = _boxes_필증(chars, words, pw, ph, enabled_fields)
            elif doc_type == "수입신고확인증":
                bs = _boxes_확인증(chars, words, pw, ph, enabled_fields)
            else:
                bs = []
            for b in bs:
                all_boxes.append(b + (pidx,))
    return all_boxes


def apply_masks_smart(file_data, doc_type, enabled_fields):
    pages = parse_pdf(file_data)
    boxes = find_mask_boxes(file_data, doc_type, enabled_fields)
    with pdfplumber.open(io.BytesIO(file_data)) as pdf:
        pdf_pages = pdf.pages
        result = []
        for page_info in pages:
            img = page_info["image"].copy().convert("RGB")
            pidx = page_info["page"] - 1
            pw = pdf_pages[pidx].width if pidx < len(pdf_pages) else 594.0
            ph = pdf_pages[pidx].height if pidx < len(pdf_pages) else 841.0
            iw, ih = img.size
            sx, sy = iw/pw, ih/ph
            draw = ImageDraw.Draw(img)
            for box in boxes:
                fid, bx0, by0, bx1, by1, pi = box
                if pi != pidx:
                    continue
                draw.rectangle(
                    [int(bx0*sx), int(by0*sy), int(bx1*sx), int(by1*sy)],
                    fill=(255,255,255))
            result.append(img)
    return result


def imgs_to_pdf(images):
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.lib.utils import ImageReader
    from pypdf import PdfWriter, PdfReader
    writer = PdfWriter()
    for img in images:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=95)
        buf.seek(0)
        pb = io.BytesIO()
        pw = 595.0
        ph = pw * img.height / img.width
        c = rl_canvas.Canvas(pb, pagesize=(pw, ph))
        c.drawImage(ImageReader(buf), 0, 0, width=pw, height=ph)
        c.save()
        for p in PdfReader(io.BytesIO(pb.getvalue())).pages:
            writer.add_page(p)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


# ── API ──────────────────────────────────────────────────────
@app.route("/api/analyze", methods=["POST"])
def analyze():
    if "file" not in request.files:
        return jsonify({"error": "파일이 없습니다."}), 400
    file_data = request.files["file"].read()
    try:
        pages = parse_pdf(file_data)
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    all_text = " ".join(p["text"] for p in pages)
    doc_type = detect_doc_type(all_text)
    if doc_type == "unknown":
        doc_type = detect_doc_type(pages[0]["text"])
    return jsonify({"doc_type": doc_type, "num_pages": len(pages),
                    "fields": MASK_FIELDS.get(doc_type, [])})

@app.route("/api/preview", methods=["POST"])
def preview():
    if "file" not in request.files:
        return jsonify({"error": "파일이 없습니다."}), 400
    file_data = request.files["file"].read()
    page_num = int(request.form.get("page", 1))
    try:
        enabled_fields = json.loads(request.form.get("enabled_fields", "[]"))
    except Exception:
        enabled_fields = []
    try:
        pages = parse_pdf(file_data)
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    all_text = " ".join(p["text"] for p in pages)
    doc_type = detect_doc_type(all_text)
    if doc_type == "unknown":
        doc_type = detect_doc_type(pages[0]["text"])
    if enabled_fields and file_data[:4] == b'%PDF':
        masked = apply_masks_smart(file_data, doc_type, enabled_fields)
        img = masked[page_num-1] if masked else pages[0]["image"]
    else:
        page_info = next((p for p in pages if p["page"] == page_num), pages[0])
        img = page_info["image"]
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=88)
    return Response(buf.getvalue(), mimetype="image/jpeg")

@app.route("/api/mask", methods=["POST"])
def mask():
    if "file" not in request.files:
        return jsonify({"error": "파일이 없습니다."}), 400
    uploaded = request.files["file"]
    original_name = uploaded.filename or "document.pdf"
    file_data = uploaded.read()
    try:
        enabled_fields = json.loads(request.form.get("enabled_fields", "[]"))
    except Exception:
        enabled_fields = []
    try:
        pages = parse_pdf(file_data)
    except Exception as e:
        return jsonify({"error": str(e)}), 400
    all_text = " ".join(p["text"] for p in pages)
    doc_type = detect_doc_type(all_text)
    if doc_type == "unknown":
        doc_type = detect_doc_type(pages[0]["text"])
    if doc_type == "unknown":
        return jsonify({"error": "지원하지 않는 문서 유형입니다."}), 400
    if file_data[:4] == b'%PDF':
        masked_images = apply_masks_smart(file_data, doc_type, enabled_fields)
    else:
        masked_images = [p["image"].copy().convert("RGB") for p in pages]
    pdf_bytes = imgs_to_pdf(masked_images)
    base = original_name.rsplit(".", 1)[0]
    safe_name = quote(f"{base}_masked.pdf".encode("utf-8"))
    return Response(pdf_bytes, mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{safe_name}",
                 "Content-Length": str(len(pdf_bytes))})

@app.route("/")
def index():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    with open(path, encoding="utf-8") as f:
        return f.read()

if __name__ == "__main__":
    print("🚀 ImportDoc Masker 서버 시작!")
    print("   http://localhost:5000 에서 접속하세요")
    app.run(debug=True, port=5000)
