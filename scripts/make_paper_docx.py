"""Build paper/paper.docx (Word version of paper/main.tex) from the generated assets.

    python scripts/make_paper_docx.py

Reads paper/numbers.tex, paper/tables/*.tex and paper/figures/*.png (all produced by
scripts/make_paper_assets.py), so the Word and LaTeX versions share every number.
Requires python-docx. Author and affiliation are left as placeholders on purpose.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document

from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
PAPER = ROOT / "paper"


# ------------------------------------------------------------------ LaTeX -> text

def delatex(s: str) -> str:
    s = s.replace("\\,", "\u2009").replace("\\mu", "\u00b5")
    s = s.replace("{,}", ",").replace("$-$", "\u2212").replace("$+$", "+").replace("\\%", "%")
    s = s.replace("{\\_}", "_").replace("\\_", "_").replace("\\quad", "    ").replace("\\ ", " ")
    s = s.replace("vs.\\", "vs.").replace("--", "\u2013")
    s = s.replace("\\lceil", "\u2308").replace("\\rceil", "\u2309")
    s = re.sub(r"\$2\^\{(\d+)\}\$", r"2^\1", s)
    s = re.sub(r"2\^\{(\d+)\}", r"2^\1", s)
    s = s.replace("$", "")
    return s.strip()


def macros() -> dict[str, str]:
    out = {}
    for f in ("numbers.tex", "numbers_ext.tex", "numbers_rev.tex", "numbers_type.tex"):
        for m in re.finditer(r"\\newcommand\{\\(\w+)\}\{(.*)\}\s*$", (PAPER / f).read_text(encoding="utf-8"), re.M):
            out[m.group(1)] = delatex(m.group(2))
    return out


def tex_table(name: str) -> list[list[tuple[str, str]]]:
    """Rows of (text, style) cells; style in {'', 'b', 'i'}. \\midrule rows are dropped."""
    rows = []
    for line in (PAPER / "tables" / f"{name}.tex").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("\\midrule"):
            continue
        line = line.replace("\\midrule", "").rstrip("\\").strip()
        cells = []
        for c in re.split(r"\s*&\s*", line):
            style = ""
            m = re.fullmatch(r"\\textbf\{(.*)\}", c.strip())
            if m:
                c, style = m.group(1), "b"
            m = re.fullmatch(r"\\emph\{(.*)\}", c.strip())
            if m:
                c, style = m.group(1), "i"
            cells.append((delatex(c), style))
        rows.append(cells)
    return rows


# ------------------------------------------------------------------ design system
# Serif body (Cambria) for reading, sans (Calibri) for headings, captions and tables;
# one navy accent for structure, the figures' blue for our own result rows.

BODY, SANS = "Cambria", "Calibri"
NAVY, BLUE, INK, GREY = "1F3A5F", "2A78D6", "1A1A1A", "5F6368"
PANEL, HEADFILL, ZEBRA, HILITE = "F3F6FA", "E9EEF5", "F8F8F6", "E4EEFB"
TEXT_W = 6.27  # inches of text width on A4 with 1-inch margins


def rgb(h: str) -> RGBColor:
    return RGBColor.from_string(h)


def _style_fonts(style, name: str) -> None:
    rpr = style.element.get_or_add_rPr()
    rf = rpr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rpr.insert(0, rf)
    for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        rf.attrib.pop(qn(a), None)  # theme fonts would override ours
    for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        rf.set(qn(a), name)


def _border(parent, tag: str, sides: dict) -> None:
    """sides: {"top": (size in 1/8 pt, hex colour)}; size 0 = no line."""
    el = parent.find(qn(tag))
    if el is None:
        el = OxmlElement(tag)
        parent.append(el)
    for side, (sz, col) in sides.items():
        b = OxmlElement(f"w:{side}")
        b.set(qn("w:val"), "single" if sz else "nil")
        if sz:
            b.set(qn("w:sz"), str(sz))
            b.set(qn("w:space"), "1")
            b.set(qn("w:color"), col)
        el.append(b)


def _shade(cell, fill: str) -> None:
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    cell._tc.get_or_add_tcPr().append(shd)


def _cell_margins(cell, top=50, bottom=50, left=110, right=110) -> None:
    mar = OxmlElement("w:tcMar")
    for side, v in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        e = OxmlElement(f"w:{side}")
        e.set(qn("w:w"), str(v))
        e.set(qn("w:type"), "dxa")
        mar.append(e)
    cell._tc.get_or_add_tcPr().append(mar)


def _field(run, instr: str) -> None:
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    it = OxmlElement("w:instrText")
    it.set(qn("xml:space"), "preserve")
    it.text = instr
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for el in (begin, it, end):
        run._r.append(el)


def _letter_spacing(run, twentieths: int) -> None:
    sp = OxmlElement("w:spacing")
    sp.set(qn("w:val"), str(twentieths))
    run._r.get_or_add_rPr().append(sp)


doc = Document()
sec = doc.sections[0]
sec.page_width, sec.page_height = Inches(8.27), Inches(11.69)  # A4
for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
    setattr(sec, side, Inches(1))
sec.header_distance, sec.footer_distance = Inches(0.45), Inches(0.45)

normal = doc.styles["Normal"]
normal.font.name, normal.font.size, normal.font.color.rgb = BODY, Pt(10.5), rgb(INK)
_style_fonts(normal, BODY)
normal.paragraph_format.space_after = Pt(6)
normal.paragraph_format.line_spacing = 1.2
normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
for lvl, size, before in ((1, 13.5, 20), (2, 11, 12)):
    st = doc.styles[f"Heading {lvl}"]
    st.font.name, st.font.size, st.font.bold, st.font.italic = SANS, Pt(size), True, False
    st.font.color.rgb = rgb(NAVY)
    _style_fonts(st, SANS)
    pf = st.paragraph_format
    pf.space_before, pf.space_after, pf.keep_with_next = Pt(before), Pt(5 if lvl == 1 else 3), True
    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
    if lvl == 1:
        _border(st.element.get_or_add_pPr(), "w:pBdr", {"bottom": (6, NAVY)})
for name in ("List Bullet", "List Number"):
    st = doc.styles[name]
    st.font.name, st.font.size = BODY, Pt(10.5)
    _style_fonts(st, BODY)
    st.paragraph_format.space_after = Pt(3)

# running header (not on the title page) and page numbers on every page
sec.different_first_page_header_footer = True
hp = sec.header.paragraphs[0]
hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
hr = hp.add_run("Reuse-shaped hash-based signatures for blockchains  ·  preprint")
hr.font.name, hr.font.size, hr.font.color.rgb = SANS, Pt(8.5), rgb(GREY)
_border(hp._p.get_or_add_pPr(), "w:pBdr", {"bottom": (4, "BFC5CC")})
for footer in (sec.footer, sec.first_page_footer):
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fr = fp.add_run()
    fr.font.name, fr.font.size, fr.font.color.rgb = SANS, Pt(9), rgb(GREY)
    _field(fr, "PAGE")

INLINE = re.compile(r"(\*\*.+?\*\*|\*.+?\*)")
# exponent after a number or letter; subscript on a single-letter variable (or \u03a3)
MATH = re.compile(r"(?<=[0-9A-Za-z])\^(\{[^}]+\}|[\u2212-]?[A-Za-z0-9]+(?:_[A-Za-z0-9])?)"
                  r"|(?<![A-Za-z0-9])([A-Za-z\u03a3])_(\{[^}]+\}|\u03c0\(q\)|[A-Za-z0-9]{1,2}(?![A-Za-z0-9]))")


def emit(p, text: str, bold=None, italic=None, size=None, font=None, color=None):
    """Add runs for text, rendering ^exponents as superscript and _indices as subscript."""
    pieces = []  # (text, kind, scale)
    pos = 0
    for m in MATH.finditer(text):
        pieces.append((text[pos:m.start()], None, 1.0))
        sup, base, sub = m.group(1), m.group(2), m.group(3)
        if sup:
            sup = sup.strip("{}")
            head, _, idx = sup.partition("_")
            pieces.append((head, "sup", 1.0))
            if idx:
                pieces.append((idx, "sup", 0.75))  # index of an exponent: smaller superscript
        else:
            pieces.append((base, None, 1.0))
            pieces.append((sub.strip("{}"), "sub", 1.0))
        pos = m.end()
    pieces.append((text[pos:], None, 1.0))
    base_size = size or 10.5
    for chunk, kind, scale in pieces:
        if not chunk:
            continue
        r = p.add_run(chunk)
        r.bold, r.italic = bold, italic
        if size or scale != 1.0:
            r.font.size = Pt(base_size * scale)
        if font:
            r.font.name = font
        if color:
            r.font.color.rgb = rgb(color)
        if kind == "sup":
            r.font.superscript = True
        elif kind == "sub":
            r.font.subscript = True


def runs(p, text: str, size=None, italic_all: bool = False, font=None, color=None) -> None:
    """Add text with **bold** and *italic* markup."""
    for part in INLINE.split(text):
        if not part:
            continue
        bold = part.startswith("**") and part.endswith("**")
        ital = not bold and part.startswith("*") and part.endswith("*") and len(part) > 1
        emit(p, part[2:-2] if bold else part[1:-1] if ital else part, bold or None, (ital or italic_all) or None,
             size, font, color)


def para(text: str, align=None, size=None, italic=False, after=None, indent=None, font=None, color=None):
    p = doc.add_paragraph()
    runs(p, text, size, italic, font, color)
    if align is not None:
        p.alignment = align
    if after is not None:
        p.paragraph_format.space_after = Pt(after)
    if indent is not None:
        p.paragraph_format.left_indent = Inches(indent)
    return p


def bullets(items: list, numbered: bool = False) -> None:
    for it in items:
        p = doc.add_paragraph(style="List Number" if numbered else "List Bullet")
        runs(p, it)


def h1(t):
    doc.add_heading(t, level=1)


def h2(t):
    doc.add_heading(t, level=2)


def spacer(pt: float = 4) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = Pt(pt)


def callout(label: str, texts: list, bulleted: bool = False, fill: str = PANEL, accent: str = NAVY) -> None:
    """Shaded panel with a coloured left rule: abstract, highlights, proposition, lemma."""
    t = doc.add_table(rows=1, cols=1)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    _border(t._tbl.tblPr, "w:tblBorders",
            {s: (0, "") for s in ("top", "left", "bottom", "right", "insideH", "insideV")})
    c = t.rows[0].cells[0]
    c.width = Inches(TEXT_W)
    _border(c._tc.get_or_add_tcPr(), "w:tcBorders", {"left": (24, accent)})
    _shade(c, fill)
    _cell_margins(c, 120, 120, 200, 200)
    lp = c.paragraphs[0]
    lr = lp.add_run(label.upper())
    lr.bold, lr.font.name, lr.font.size, lr.font.color.rgb = True, SANS, Pt(8.5), rgb(accent)
    _letter_spacing(lr, 20)
    lp.paragraph_format.space_after = Pt(4)
    lp.alignment = WD_ALIGN_PARAGRAPH.LEFT
    for i, txt in enumerate(texts):
        p = c.add_paragraph(style="List Bullet") if bulleted else c.add_paragraph()
        runs(p, txt, 10)
        last = i == len(texts) - 1
        p.paragraph_format.space_after = Pt(0 if last else (2 if bulleted else 5))
    spacer(6)


def equation(expr: str, number: str) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    ts = p.paragraph_format.tab_stops
    ts.add_tab_stop(Inches(TEXT_W / 2), WD_TAB_ALIGNMENT.CENTER)
    ts.add_tab_stop(Inches(TEXT_W), WD_TAB_ALIGNMENT.RIGHT)
    p.add_run("\t")
    emit(p, expr, italic=True, size=11)
    n = p.add_run("\t" + number)
    n.font.size = Pt(10.5)
    p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(6), Pt(8)


def caption(label: str, text: str, above: bool = True) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = p.add_run(label + "  ")
    r.bold, r.font.name, r.font.size, r.font.color.rgb = True, SANS, Pt(9), rgb(NAVY)
    runs(p, text, 9, font=SANS, color="3C4043")
    p.paragraph_format.space_before = Pt(2 if above else 4)
    p.paragraph_format.space_after = Pt(4 if above else 12)
    p.paragraph_format.keep_with_next = above


def table(header: list, rows: list, widths: list, first_left: int = 1) -> None:
    """Booktabs-style table: heavy top/bottom rules, light header band, zebra rows,
    our own results (bold rows in the source tables) highlighted in blue."""
    t = doc.add_table(rows=1, cols=len(header))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    _border(t._tbl.tblPr, "w:tblBorders", {"top": (12, NAVY), "left": (0, ""), "bottom": (12, NAVY),
                                           "right": (0, ""), "insideH": (0, ""), "insideV": (0, "")})
    hdr = t.rows[0]
    hdr._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for i, h in enumerate(header):
        c = hdr.cells[i]
        p = c.paragraphs[0]
        emit(p, h, True, None, 8.5, SANS, NAVY)
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if i >= first_left else WD_ALIGN_PARAGRAPH.LEFT
        _border(c._tc.get_or_add_tcPr(), "w:tcBorders", {"bottom": (6, NAVY)})
        _shade(c, HEADFILL)
    for k, row in enumerate(rows):
        tr = t.add_row()
        tr._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        ours = any(style == "b" for _, style in row)
        for i, (txt, style) in enumerate(row):
            c = tr.cells[i]
            p = c.paragraphs[0]
            emit(p, txt, (style == "b" or ours) or None, style == "i" or None, 9, SANS, NAVY if ours else None)
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if i >= first_left else WD_ALIGN_PARAGRAPH.LEFT
            if ours:
                _shade(c, HILITE)
            elif k % 2 == 1:
                _shade(c, ZEBRA)
    if len(t.rows) <= 14:  # short table: keep it on one page
        for row in t.rows[:-1]:
            for c in row.cells:
                c.paragraphs[0].paragraph_format.keep_with_next = True
    for row in t.rows:
        for i, w in enumerate(widths):
            row.cells[i].width = Inches(w)
            _cell_margins(row.cells[i], 45, 45, 90, 90)
        for c in row.cells:
            pf = c.paragraphs[0].paragraph_format
            pf.space_after, pf.line_spacing = Pt(0), 1.0
    spacer(8)


def fig_caption(label: str, text: str) -> None:
    caption(label, text, above=False)


def figure(name: str, width: float) -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run().add_picture(str(PAPER / "figures" / f"{name}.png"), width=Inches(width))
    p.paragraph_format.keep_with_next = True
    p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(8), Pt(2)


# ------------------------------------------------------------------ content

N = macros()

kick = para("RESEARCH ARTICLE  ·  PREPRINT", align=WD_ALIGN_PARAGRAPH.LEFT, size=8.5, font=SANS, color=BLUE,
            after=6)
kick.runs[0].bold = True
_letter_spacing(kick.runs[0], 30)
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.LEFT
r = title.add_run("Towards Quantum-Safe Blockchain Networks: Reuse-Shaped Hash-Based Signatures "
                  "Fitted to Real Key-Reuse Data")
r.bold, r.font.size, r.font.color.rgb = True, Pt(20), rgb(NAVY)
title.paragraph_format.line_spacing, title.paragraph_format.space_after = 1.05, Pt(10)
para("[Author name(s)]", align=WD_ALIGN_PARAGRAPH.LEFT, size=11, font=SANS, after=1)
para("[Affiliation]  ·  [Corresponding author e-mail]", align=WD_ALIGN_PARAGRAPH.LEFT, size=9, font=SANS,
     color=GREY, after=0)
rule = doc.add_paragraph()
rule.paragraph_format.space_after = Pt(12)
_border(rule._p.get_or_add_pPr(), "w:pBdr", {"bottom": (8, NAVY)})

callout("Highlights", [
    f"Per-key reuse measured on {N['btcSigsTwelve']} M Bitcoin and {N['ethSigsTwelve']} M Ethereum signatures.",
    "The tree shape alone changes SHRINCS's on-chain signature cost four-fold.",
    "A Huffman tree over reuse survival is optimal, within 4 B of an entropy bound.",
    "Runs on the draft's unmodified verifier; signer cost equals a balanced tree's.",
    f"About half of Falcon-512's bytes ({N['btcRS']} / {N['ethRS']} B), out of sample over 12 months.",
], bulleted=True, fill="EEF4FC", accent=BLUE)

callout("Abstract", [
    f"Post-quantum signatures are an order of magnitude larger than ECDSA, and on blockchains every byte is stored "
    f"by every node forever. Evaluations so far compare schemes per signature, as if a signature's cost were "
    f"independent of the key that made it. That assumption fails for stateful hash-based schemes such as SHRINCS, "
    f"the hash-based design proposed for Bitcoin: the size of a key's q-th signature depends on the shape of the "
    f"key's Merkle tree, and real keys are reused with an extremely heavy-tailed distribution. We measure that "
    f"distribution on {N['btcSigsTwelve']} M Bitcoin signatures and {N['ethSigsTwelve']} M Ethereum transactions "
    f"over twelve months, and show that the choice of tree shape changes the on-chain cost of SHRINCS four-fold. "
    f"The shape that minimises a population's total signature bytes is exactly a Huffman tree over the reuse "
    f"survival function, which yields *reuse-shaped* trees (SHRINCS-RS). They need no per-key prediction of reuse, "
    f"cost the signer exactly what a balanced tree of the same capacity costs, and are accepted by the draft standard's unmodified reference verifier, which "
    f"we demonstrate. Trained on the month before a twelve-month test window, with no overlap, SHRINCS-RS costs {N['btcRS']} and "
    f"{N['ethRS']} bytes per signature on Bitcoin ({N['typeAllKeyRS']} over all Bitcoin key types) and on "
    f"key-revealing Ethereum accounts (95% bootstrap intervals "
    f"{N['btcCIlo']}\u2013{N['btcCIhi']} and {N['ethCIlo']}\u2013{N['ethCIhi']}): {N['btcVsFalcon']} and {N['ethVsFalcon']} relative "
    f"to Falcon-512, {N['btcVsBX']} and {N['ethVsBX']} relative to the best tree shape the draft prescribes, and "
    f"within {N['btcOracleGap']} and {N['ethOracleGap']} of a per-key oracle over all schemes. We prove that the mean leaf depth of any tree "
    f"equals the entropy of the normalised survival function plus a Kullback\u2013Leibler term; SHRINCS-RS is within "
    f"{N['btcBoundGap']} and {N['ethBoundGap']} bytes per signature of a lower bound that holds for every tree shape with the same leaf budget. "
    f"A tree trained on one "
    f"chain costs at most {N['btcCrossGap']}% and {N['ethCrossGap']}% more on the other than an in-sample tree. "
    f"A dual-leaf address pairing "
    f"SHRINCS-RS with a compact multivariate signature removes most of the cost of signing-state loss "
    f"({N['btcDualLoss']} and {N['ethDualLoss']} at 5% loss). The advantage persists if heavy users rotate "
    f"addresses, saves {N['btcGBsaved']} GB of Bitcoin and {N['ethGBsaved']} GB of Ethereum block space per year "
    f"versus Falcon-512, and leaks {N['btcLeakRS']} bits of activity information per signature, which transparent "
    f"ledgers already expose through address history; trees with two depths cut the leak to {N['btcParTwoLeak']} "
    f"bits and keep most of the saving. A signer with {N['signTenMem']} KiB of state signs in at most "
    f"{N['signTenMeasured']} ms (measured natively), and a 2^23-leaf key takes {N['kgTwentyThreeMulti']} s to "
    f"generate on a laptop. On registry-based wallets, where keys are stored once, shaping brings no "
    f"gain.",
    "**Keywords:** post-quantum cryptography · blockchain · hash-based signatures · SHRINCS · XMSS "
    "· key reuse · Huffman coding · Bitcoin · Ethereum",
])

h1("1. Introduction")
para("Bitcoin and Ethereum authorise transactions with elliptic-curve signatures whose security collapses against a "
     "cryptographically relevant quantum computer (Shor, 1997; Roetteler et al., 2017; Aggarwal et al., 2018). "
     "Replacing them is unusually hard on a blockchain, because signatures are replicated by every full node and "
     "stored forever. The standardised post-quantum signatures are 10\u2013100\u00d7 larger than a 72-byte ECDSA "
     "or 64-byte Schnorr (Wuille et al., 2020a) signature: ML-DSA-44 (NIST, 2024a; Ducas et al., 2018) costs 3.7 KB per signature with its public key, Falcon-512 (Fouque et al., "
     "2020) 1.5 KB, and SLH-DSA (NIST, 2024b; Bernstein et al., 2015, 2019) 7.9\u201317 KB (Table 1). Bitcoin developers have therefore proposed "
     "SHRINCS (Nick, 2025; conduition et al., 2026), a hash-based scheme with a *stateful* path that produces "
     "548-byte signatures for a key's first use and a stateless SLH-DSA-style fallback for when the signing state is "
     "unavailable.")
para("Stateful hash-based signatures break a tacit assumption of every post-quantum blockchain evaluation we know of "
     "(Fern\u00e1ndez-Caram\u00e9s and Fraga-Lamas, 2020): that a signature's cost is a property of the scheme. In "
     "SHRINCS, as in XMSS and LMS (H\u00fclsing et al., 2018; McGrew et al., 2019; Cooper et al., 2020), each key is a "
     "Merkle tree of one-time keys, and a signature carries an authentication path whose length equals the depth of "
     "the leaf used. Which leaf a key's q-th signature uses is fixed by the tree's *shape*. The draft SHRINCS standard "
     "prescribes two shapes, a left-leaning unbalanced tree (UXMSS) that makes the first signatures tiny and a "
     "balanced tree (BXMSS) of constant signature size, and lets the signer choose any other, explicitly inviting "
     "\u201cfurther research into other tree shapes\u201d. The right shape depends on how often keys are reused, a "
     "quantity that varies over seven orders of magnitude on real chains.")
para("**Contributions.**")
bullets([
    "**Measurement.** We measure per-key signature counts on Bitcoin (P2WPKH) and Ethereum (externally owned "
    f"accounts) over 1, 3 and 12 months ({N['btcSigsTwelve']} M and {N['ethSigsTwelve']} M signatures over 12 "
    "months), plus block-level crawls verified by header, Merkle-root and witness-commitment checks. On Bitcoin, "
    "90.9% of keys sign once, yet 43.4% of signatures come from keys used more than 1,023 times (Section 3).",
    "**Reuse-shaped trees.** The population-optimal FXMSS tree shape is the Huffman tree of the reuse survival "
    "function (Proposition 1); its signer cost equals that of any other shape with the same number of leaves "
    "(Lemma 1); a tail regulariser handles finite observation windows (Section 4).",
    "**Entropy bound.** The mean depth of any tree is the entropy of the normalised survival function plus a KL "
    "divergence (Theorem 1). This lower-bounds every possible shape and makes out-of-sample loss an exact, "
    "measurable divergence.",
    "**Compatibility.** Signatures from reuse-shaped trees pass the draft standard's unmodified reference verifier "
    "(Section 4.4); no consensus change beyond SHRINCS is needed.",
    "**Evaluation.** Out-of-sample and cross-chain, SHRINCS-RS roughly halves on-chain signature bytes versus "
    "Falcon-512 and saves 17\u201318% over the best prescribed shape. We quantify the leaf budget each chain needs, the "
    "sensitivity to observation windows, behaviour under state loss, robustness to address rotation, annual block "
    "space and fees, the privacy cost of shaped trees, and the different picture on account "
    "registries (Section 5).",
    "**Artifact.** An open, memory-bounded (under 1 GB) pipeline: benchmarking harness, verified chain collectors, "
    "BigQuery queries, the reuse model and every script that produces this paper's numbers.",
], numbered=True)

h1("2. Background")
h2("2.1 Post-quantum signatures on ledgers")
para("Table 1 and Figure 1 report sizes and timings of the candidates, measured with liboqs (Stebila and Mosca, 2016) "
     "and libsecp256k1 on one laptop core (100 trials, median). Lattice schemes verify as fast as ECDSA, so for "
     "blockchains the binding constraint is size, not computation; the NIST additional-signature candidates (NIST, 2025) "
     "MAYO (Beullens, 2022) and SNOVA (Wang et al., 2026), both descendants of UOV (Beullens et al., 2023), offer the "
     "smallest stateless signature-plus-key totals.")
caption("Table 1.", "Signature schemes. Sizes in bytes; \u201ctotal\u201d is what a revealing ledger pays per spend. "
        "Timings: median \u00b5s over 100 trials (liboqs 0.14, libsecp256k1). SHRINCS sizes from the draft standard.")
table(["Scheme", "NIST level", "pk", "sig", "total", "sign (\u00b5s)", "verify (\u00b5s)"], tex_table("schemes"),
      [1.85, 0.6, 0.55, 0.8, 1.2, 0.75, 0.75])
figure("benchmark", 6.27)
fig_caption("Figure 1.", "Measured key generation, signing and verification time (log scale). XMSS key generation "
        "dominates; verification is fast for every scheme.")
para("Where a public key lives matters as much as the signature. On UTXO ledgers such as Bitcoin, an output commits "
     "to a hash of the key, and every spend reveals the key with the signature; we call this the *reveal* policy. On "
     "account ledgers with a key registry, a key is written once and later signatures reference it (*register* "
     "policy). Standard post-quantum signatures (ML-DSA, SLH-DSA, SHRINCS) cannot recover their key from the "
     "signature as ECDSA can, so any account whose address is a key hash must also reveal its key. Falcon's "
     "specification sketches an optional key-recovery mode (Fouque et al., 2020; Marchsreiter, 2025), but it roughly "
     "doubles the signature (Mikhaiel and Ghadafi, 2026), so it trades key bytes for signature bytes rather than "
     "removing them. Our main results use the reveal policy; Section 5.9 "
     "gives both policies for both chains.")
h2("2.2 Stateful hash-based signatures and SHRINCS")
para("XMSS (Buchmann et al., 2011) signs with one-time WOTS+ keys (H\u00fclsing, 2013) arranged as the leaves of a "
     "Merkle tree whose root is the public key. A signature is a one-time signature plus the authentication path from "
     "its leaf to the root, one hash per level. Each leaf may be used once, so the signer must keep state; losing it "
     "forces either key retirement or a stateless fallback.")
para("SHRINCS combines a stateful component, an FXMSS tree of WOTS+C one-time keys (Kudinov et al., 2023), with a "
     "stateless SLH-DSA-style component behind a single 48-byte public key. Its verifier reads a leaf's height and "
     "index from the signature and walks the path to the committed root, so it accepts any binary tree shape. For a "
     "leaf at depth d, the stateful signature is")
equation("s(d) = 1 + 16 + \u2308min(64, d)/8\u2309 + (2 + 512) + 16d  bytes", "(1)")
para("(height byte, randomiser, leaf index, WOTS+C signature, authentication path). This reproduces the draft's stated "
     "range of 548\u20134,619 B for d from 1 to 255; the stateless fallback is 5,777 B. The draft prescribes UXMSS "
     "(leaves at depths 1, 2, \u2026, 255, i.e. 256 signatures growing about 16 B per use) and BXMSS-h (2^h leaves at "
     "depth h).")

h1("3. Measuring key reuse")
para("**Definitions.** A *key* is the unit that a stateful scheme would replace: on Bitcoin a P2WPKH address (one "
     "public-key hash), on Ethereum an externally owned account. A *use* is one signature: a spent P2WPKH input, or "
     "one Ethereum transaction. For a window, the reuse histogram gives the number of keys n_k that signed exactly k "
     "times.")
para("**Sources.** (i) *Block crawls.* We downloaded 1,008 consecutive Bitcoin blocks (heights 976,872\u2013977,879, "
     "about 7 days, 4.0 M transactions) and verified each block's header hash, transaction Merkle root and BIP-141 "
     "witness commitment locally before counting keys from witnesses and scriptSigs; and 7,200 Ethereum blocks "
     "(24 h, 2.07 M transactions) via JSON-RPC. (ii) *BigQuery.* For month-scale windows we aggregated the public "
     "crypto_bitcoin and crypto_ethereum datasets (Blockchain ETL, 2026) into histograms in the cloud, exporting only "
     "a few thousand rows (exact counts up to 2,000 uses, then 5%-wide logarithmic bins); all windows end on "
     "2026-11-01. The whole pipeline runs in under 1 GB of memory.")
caption("Table 2.", "Reuse datasets (BigQuery). The 1, 3 and 12-month windows end on 2026-11-01; the training "
        "window (train) is the 30 days before the 12-month window starts. Signatures and keys in millions; "
        "\u201c>2^10\u201d and \u201c>2^20\u201d are the shares of signatures made by keys with more than 1,023 and "
        "2^20 uses.")
table(["Chain", "Window", "Sigs (M)", "Keys (M)", "Single-use keys", ">2^10", ">2^20", "Max uses (M)"],
      tex_table("datasets"), [0.85, 0.65, 0.75, 0.75, 0.95, 0.7, 0.7, 0.9], first_left=2)
figure("survival", 6.27)
fig_caption("Figure 2.", "Reuse survival over 12 months: share of signatures (solid) and of keys (dashed) from keys used "
        "at least q times. Most keys sign once, but most signatures come from a small set of extremely reused keys.")
para("**Observations.** Table 2 and Figure 2 show the central fact this paper builds on: reuse is extremely "
     "concentrated. Over 12 months, 90.9% of Bitcoin keys and 55.1% of Ethereum senders sign once, but keys with more "
     "than 1,023 uses produce 43.4% and 40.6% of all signatures, and the busiest keys sign millions of times. A tree "
     "optimised for typical keys (UXMSS) is exhausted by the keys that produce most of the bytes, and a fixed-capacity "
     "scheme such as XMSS-10 (1,023 signatures per key) cannot serve two-fifths of signatures at all on a revealing "
     "ledger, where a reused address cannot rotate its key. Shorter windows truncate reuse, so all evaluations train "
     "on short windows and test on longer ones.")

h1("4. Reuse-shaped trees")
h2("4.1 Population cost of a tree shape")
para("A wallet must fix a key's tree before its first signature, without knowing how often the key will be used. Let "
     "a shape be the multiset of leaf depths d_1 \u2264 d_2 \u2264 \u2026 \u2264 d_L of a full binary tree with L leaves "
     "(Kraft equality: the sum of 2^\u2212d_q equals 1). A key that signs k \u2264 L times pays the sizes of the leaves "
     "it consumes, and the stateless fallback for any uses beyond L. Let")
equation("w_q = \u03a3_{k \u2265 q} n_k", "(2)")
para("be the reuse *survival function*: the number of keys that sign at least q times. Summed over the population, "
     "the stateful bytes of a shape are \u03a3_q w_q \u00b7 s(d_\u03c0(q)), where \u03c0 is the order in which leaves "
     "are consumed.")
callout("Proposition 1  \u00b7  optimal shape", ["Ignoring the leaf-index term of Eq. (1), the total stateful bytes of a "
     "population with survival function w are minimised, over all full binary trees with L leaves and all signing "
     "orders, by (a) signing with leaves in order of non-decreasing depth and (b) choosing the depths as the code "
     "lengths of a Huffman code for weights w_1, \u2026, w_L."])
para("*Proof.* Since s(d) = c + 16d (up to the index term) and \u03a3_q w_q c is shape-independent, it suffices to "
     "minimise \u03a3_q w_q d_\u03c0(q). The weights w_q are non-increasing in q, so by the rearrangement inequality "
     "the sum is minimised when the shallowest leaves are used first, which proves (a). With that order, the objective "
     "is the expected code length of a prefix code with lengths d_q for symbol weights w_q, subject to Kraft's "
     "inequality, which Huffman's algorithm minimises (Huffman, 1952; Cover and Thomas, 2006); an optimal code can be "
     "taken complete, so the tree is full, which proves (b). \u220e")
para("The neglected index term contributes 1\u20134 bytes for the depths that occur (d \u2264 32), so the Huffman tree is "
     "optimal to within 3 bytes per signature; all reported numbers charge Eq. (1) exactly. UXMSS and BXMSS are the "
     "Huffman trees of geometric and uniform weights respectively, which is why each is right for one kind of "
     "population and wrong for the mixture that real chains exhibit. Huffman-shaped Merkle trees are not new in "
     "Bitcoin: BIP 341 already advises that Taproot script trees be built as Huffman trees when the spend "
     "probabilities of their leaves are known (Wuille et al., 2020b), and hash trees over storage blocks have been "
     "shaped by access frequency (Burke et al., 2025; Shangguan et al., 2026). In all of these a leaf is *selected* "
     "once, with a fixed probability attached to a fixed condition. Here every key *consumes* leaves one after "
     "another, the signer chooses the order, and a leaf's weight is the number of keys that reach it, the survival "
     "count w_q. Optimality therefore needs the ordering argument (a) as well as Huffman's algorithm (b), and the "
     "entropy bound of Theorem 1 is taken over the survival function, not over the reuse histogram. With weights already sorted, the in-place "
     "algorithm of Moffat and Katajainen (1995) computes the tree in O(L) time and O(1) extra memory; a 2^23-leaf "
     "tree takes under a minute even in pure Python.")
para("**Tail regulariser.** A window never observes reuse beyond its largest count, so leaves past it get weight 0 and "
     "Huffman buries them arbitrarily deep. That overfits: a tree trained on one day of Bitcoin data put 98% of its "
     "2^20 leaves at depth 37 and lost 3% on a seven-day test. We therefore floor every weight at the smallest "
     "observed positive weight, i.e. we assume the most reused keys seen keep signing; leaves beyond the observed "
     "range then form a balanced subtree. All results use the floor.")
h2("4.2 An entropy bound on any tree shape")
para("Normalising the survival function turns the population cost into an information-theoretic quantity. Let "
     "W = \u03a3_{q \u2264 L} w_q be the number of stateful signatures and p_q = w_q / W the share of them that are some "
     "key's q-th signature.")
callout("Theorem 1  \u00b7  entropy bound and exact excess", ["For any full binary tree with L leaves, signed in depth "
     "order, let r_q = 2^\u2212d_q. Then the mean leaf depth per stateful signature is", "\u2003\u2003E_p[d] = H(p) + "
     "D(p \u2016 r),", "where H is Shannon entropy and D the Kullback\u2013Leibler divergence, both in bits. "
     "Consequently (i) no shape has mean depth below H(p), so every shape pays at least 531 + 16.125 \u00b7 H(p) "
     "stateful bytes per signature; (ii) the Huffman tree of p has D(p \u2016 r) < 1; and (iii) a tree fitted to another "
     "distribution p\u2032 (another window or chain) loses exactly D(p \u2016 r_p\u2032) bits of depth, about 16 bytes per "
     "bit, on p."])
para("*Proof.* E_p[d] = \u03a3_q p_q d_q = \u2212\u03a3_q p_q log\u2082 r_q = H(p) + \u03a3_q p_q log\u2082(p_q / r_q). Kraft "
     "equality makes r a probability distribution, so the divergence is non-negative, which gives (i) together with "
     "s(d) \u2265 531 + 16d + d/8 from Eq. (1). Huffman's code is no longer than the Shannon code with lengths "
     "\u2308\u2212log\u2082 p_q\u2309, whose mean is below H(p) + 1, giving (ii); (iii) is the identity applied to r_p\u2032. \u220e")
para("Theorem 1 gives every chain a single number, its *reuse entropy* H(p), that lower-bounds the stateful cost of any "
     "SHRINCS tree with L leaves, and it turns generalisation into a measurable divergence rather than an empirical "
     "observation (Section 5.3).")
h2("4.3 Signer cost")
callout("Lemma 1  \u00b7  shape-independent signer cost", ["For any full binary tree with L leaves: key generation computes L "
     "one-time public keys and L \u2212 1 internal hashes; a signer without a cache recomputes exactly L \u2212 1 "
     "one-time public keys to build one authentication path, whatever the leaf; with all 2L \u2212 1 nodes cached, "
     "signing is one one-time signature. Verification costs one WOTS+C verification plus d hashes."])
para("*Proof.* A full binary tree with L leaves has L \u2212 1 internal nodes. The siblings of the nodes on a "
     "root-to-leaf path are the roots of disjoint subtrees that together contain every leaf except the signing one; "
     "rebuilding them requires all L \u2212 1 other one-time public keys. \u220e")
para("Reuse-shaped trees therefore cost the signer exactly what a balanced tree with the same leaf budget costs, and "
     "they verify faster on average because their average leaf depth is smaller. The leaf budget L, not the shape, "
     "decides key-generation time (about 4.4 \u00d7 10^9 SHA-256 compressions for L = 2^23, extrapolating the draft's "
     "figures).")
para("That cost is substantial and must be stated plainly. In pure Python, the reference implementation took 24 s for a 2^14-leaf key, so we timed a native C implementation of the draft's stateful hash workload (SHA-256 via OpenSSL with the cached pk_seed midstate that the draft recommends; per leaf 32 PRF calls, 480 chain steps and a 9-compression leaf hash, i.e. the draft's \u2248522 compressions). On a laptop CPU (AMD Ryzen 5 5625U), a full 2^23-leaf key took " + N['kgTwentyThreeSingle'] + " s on one core and " + N['kgTwentyThreeMulti'] + " s on 12 threads; a 2^20-leaf key took " + N['kgTwentySingle'] + " s and " + N['kgTwentyMulti'] + " s. The benchmark is a timing model, not an interoperable implementation: address encodings are not byte-exact, and WOTS+C counter grinding, a shape-independent signing cost, is not included. Compared with UXMSS's 256 leaves, a 2^23-leaf key is 32,768 times more work, and every key pays it, including the 90.9% of Bitcoin keys that sign once. A deployment should therefore use two leaf budgets: wallets that expect to reuse an address (exchanges, services, published payment addresses), which own the heavy keys, generate a 2^23-leaf key, and ordinary wallets a small one. By Lemma 1, each can still use the reuse-shaped layout for its own budget (Table 6).")
h2("4.4 Compatibility with the draft verifier")
para("We place the leaves canonically (canonical Huffman codes read most-significant-bit first are FXMSS node "
     "indices). Using the draft's reference implementation (commit fdf8a5b, whose own 14 tests pass) for every hash, "
     "PRF and WOTS+C operation, we generated keys for reuse-shaped trees, signed with leaves in depth order and checked "
     "each signature with the reference shrincs_verify, unmodified. All 256 leaves of a 256-leaf tree (depths 1\u201312) "
     "and 64 signatures across all depths of a 2^14-leaf tree trained on one month of Bitcoin data (depths 1\u201318) "
     "verified; every length equalled Eq. (1); tampered messages and wrong contexts were rejected. The only "
     "signer-side choice is a reserved shape byte in the PRF domain, which the verifier never sees.")
h2("4.5 Dual-leaf addresses for state loss")
para("If the signing state is lost (for example a wallet restored from its seed), SHRINCS falls back to its 5,777-byte "
     "stateless path. A *dual-leaf* address commits, in a P2MR-style Merkle output (Beast et al., 2024), to a SHRINCS key and a "
     "compact stateless key; each spend uses the cheaper leaf given the key's current state, at the price of a "
     "32-byte Merkle path. Its security is that of the weaker leaf (hash-based and lattice or multivariate "
     "assumptions), a trade-off made explicit in Section 6.")

h1("5. Evaluation")
para("**Setup.** Unless stated otherwise: reveal policy (signature plus 48-byte key per spend); trees with 2^23 leaves "
     "trained on the 30 days immediately *before* the twelve-month test window of the same chain (7 Oct to 5 Nov "
     "2025) and evaluated on the twelve-month window, so training and test data are disjoint; baselines charged "
     "their measured sizes; \u201coracle\u201d is the per-key best choice among all schemes, including SHRINCS-RS, for "
     "each reuse count, an upper bound for any policy that knows each key's future reuse.")
h2("5.1 Headline: shape matters four-fold")
caption("Table 3.", "Bytes per signature over 12 months (reveal policy). SHRINCS-RS is trained only on the month before the "
        "test window.")
table(["Scheme", "Bitcoin", "Ethereum"], tex_table("headline"), [3.6, 1.3, 1.3])
para(f"Table 3 is the main result. UXMSS, the shape the draft recommends for most uses, costs {N['btcUX']} and "
     f"{N['ethUX']} bytes per signature on real reuse: worse than every stateless scheme, because the heavy keys "
     f"exhaust its 256 leaves and pay the 5.8 KB fallback. A balanced tree avoids that, and SHRINCS-RS improves on it "
     f"by {N['btcVsBX']} (Bitcoin) and {N['ethVsBX']} (Ethereum), ending within {N['btcOracleGap']} and "
     f"{N['ethOracleGap']} of the oracle without any knowledge of individual keys. Against Falcon-512, SHRINCS-RS saves "
     f"{N['btcVsFalcon']} and {N['ethVsFalcon']}. Figure 3 shows why: SHRINCS-RS spends a few bytes more than UXMSS on "
     "a key's first signatures and saves hundreds of bytes on the signatures that dominate the population.")
figure("shapes", 4.0)
fig_caption("Figure 3.", "On-chain bytes of a key's q-th signature for the three tree shapes, against the per-signature "
        "cost of Falcon-512 and SNOVA. SHRINCS-RS keeps the first signatures small and stays below Falcon-512 for "
        "2^23 signatures.")
h2("5.2 Generalisation across windows and chains")
caption("Table 4.", "Transfer: 2^23-leaf SHRINCS-RS trained on the row's window, tested on 12 months; in parentheses "
        "the change versus BXMSS-23. The three \u201cbefore test\u201d months are disjoint from the test data; "
        "\u2020: windows inside the test period; italics: in-sample.")
table(["Trained on", "Bitcoin 12 mo", "Ethereum 12 mo"], tex_table("transfer"), [2.6, 1.8, 1.8])
para(f"Training on any of the three months *before* the test window gives {N['btcPreLo']}\u2013{N['btcPreHi']} bytes "
     f"per signature on Bitcoin and {N['ethPreLo']}\u2013{N['ethPreHi']} on Ethereum, at most {N['btcPreGap']}% and "
     f"{N['ethPreGap']}% above the in-sample tree, and the same as training on months inside the test period, so the "
     "result does not depend on overlap between training and test data. A tree trained on the other chain costs at "
     f"most {N['btcCrossGap']}% and {N['ethCrossGap']}% more. Even a 6-hour or one-day crawl yields most of the "
     "gain. The optimal shape is thus a stable property of how blockchain keys are reused rather than of a particular "
     "sample, which makes a single published default shape per chain, or even across chains, practical.")
h2("5.3 Distance to the entropy bound")
caption("Table 5.", "Mean leaf depth per stateful signature on 12 months (L = 2^23), its excess over the entropy H(p) "
        "(equal to D(p \u2016 r) exactly, Theorem 1), bytes per signature (reveal policy, including the key and the "
        "fallback beyond L) and the gap to the entropy bound, which holds for every 2^23-leaf shape.")
table(["Test chain", "Tree", "E_p[d]", "D(p\u2016r)", "B/sig", "Gap to bound"], tex_table("entropy"),
      [0.95, 2.45, 0.7, 0.7, 0.7, 0.8], first_left=2)
para(f"Bitcoin's reuse entropy at 2^23 leaves is {N['btcH']} bits, Ethereum's {N['ethH']}. No tree shape, however it is "
     f"chosen, can average fewer levels, so no SHRINCS tree with this budget can cost less than {N['btcBound']} and "
     f"{N['ethBound']} bytes per signature. Fitted in-sample, the Huffman tree is {N['btcKLin']} and {N['ethKLin']} bits "
     f"above the bound; trained on the month before the test window, {N['btcKLone']} and {N['ethKLone']} bits, i.e. only {N['btcBoundGap']} and "
     f"{N['ethBoundGap']} bytes per signature. Trained on the other chain, the divergence is {N['btcKLcross']} and "
     f"{N['ethKLcross']} bits. BXMSS-23 wastes {N['btcBXkl']} and {N['ethBXkl']} bits, which is its whole gap to "
     "SHRINCS-RS. At this leaf budget, the room left for any shape optimisation is a few bytes per signature.")
h2("5.4 Leaf budget")
figure("budget", 6.27)
fig_caption("Figure 4.", "Bytes per signature versus leaf budget (key-generation cost), trained on the month before the test window and tested on "
        "12. The shape saving grows with the budget; both curves bottom out at 2^23 leaves.")
caption("Table 6.", "Leaf budget: BXMSS vs. SHRINCS-RS (trained on the month before the test window), bytes per signature "
        "on 12 months.")
table(["Leaves", "BTC BXMSS", "BTC RS", "BTC \u0394", "ETH BXMSS", "ETH RS", "ETH \u0394"], tex_table("budget"),
      [0.7, 0.95, 0.85, 0.85, 0.95, 0.85, 0.85])
para(f"The leaf budget is the first-order parameter. Below about 2^20 leaves the heaviest keys exhaust any tree within "
     f"a year and pay the fallback, and shape can do little. The optimum is {N['btcBestBudget']} leaves on Bitcoin and "
     f"{N['ethBestBudget']} on Ethereum, where the shape saving is largest; larger budgets add depth to every leaf. Key "
     "generation at 2^23 leaves is eight times that of the draft's BXMSS-20, acceptable for exchanges and services, "
     "which own the heavy keys, but heavy for hardware wallets. Since Lemma 1 makes signer cost depend only on L, a "
     "wallet can pick L by device class and still use the reuse-shaped layout.")
figure("entropy_budget", 6.27)
fig_caption("Figure 5.", "Mean leaf depth per stateful signature versus leaf budget, tested on 12 months. BXMSS pays "
        "log\u2082 L; SHRINCS-RS (trained on the month before the test window) tracks the entropy bound H(p), which grows only slowly with L.")
para("Figure 5 explains the leaf-budget curve through Theorem 1: a balanced tree pays one level for every doubling of L, "
     "whereas the entropy, and SHRINCS-RS with it, grows only as the extra leaves receive probability mass. Larger "
     "budgets are therefore nearly free in depth for SHRINCS-RS; their cost is the key generation of Lemma 1.")
h2("5.5 Sensitivity to the observation window")
figure("windows", 4.0)
fig_caption("Figure 6.", "Bitcoin bytes per signature as the observation window grows (tree trained on the month before the 12-month window). UXMSS "
        "degrades as more reuse is observed; SHRINCS-RS is stable.")
para("Truncated windows undercount reuse, so results on short samples can mislead. Figure 6 evaluates the same trees "
     "on windows from one day to twelve months. UXMSS grows from 2.3 KB to 3.2\u20133.4 KB per signature as heavier "
     "reuse becomes visible, while SHRINCS-RS stays between 702 and 800 B. Conclusions drawn from day-scale samples "
     "are therefore biased in favour of UXMSS-like shapes. The two data sources differ in scope (the crawl counts all "
     "key-revealing inputs; BigQuery only P2WPKH), which explains the step between 7 days and 1 month.")
h2("5.6 Robustness to address rotation")
para("On a UTXO ledger a heavy user *could* avoid reuse by moving to fresh addresses, and post-quantum signature costs "
     "may push services to do so. We model this by letting a share of the keys with more than 1,023 uses rotate to a "
     "new key every R uses (R = 256: UXMSS capacity; R = 1: a fresh address per spend) and re-evaluate every shape "
     "(Figure 7, Table 7).")
figure("rotation", 6.27)
fig_caption("Figure 7.", "Bytes per signature on 12 months if a share of heavy keys (more than 1,023 uses) move to a fresh "
        "address every R uses (R = 256 solid, R = 1 faded). SHRINCS-RS refit: tree retrained on the rotated training "
        "window.")
caption("Table 7.", "Address rotation by heavy keys: bytes per signature on 12 months. RS fixed: the tree trained on "
        "today's (unrotated) month; RS refit: retrained on the rotated month.")
table(["R", "Rotating", "BTC UXMSS", "BTC BX-23", "BTC RS fixed", "BTC RS refit", "ETH UXMSS", "ETH BX-23",
       "ETH RS fixed", "ETH RS refit"], tex_table("rotation"),
      [0.4, 0.62, 0.66, 0.6, 0.62, 0.62, 0.66, 0.6, 0.62, 0.62], first_left=2)
para(f"Rotation lowers everyone's cost but does not change the ranking. Even if all heavy keys rotate on every spend, "
     f"UXMSS costs {N['btcRotFullUX']} and {N['ethRotFullUX']} bytes per signature, because the many keys with "
     f"257\u20131,023 uses still exhaust it. The SHRINCS-RS tree trained on today's data costs {N['btcRotFullFixed']} "
     f"and {N['ethRotFullFixed']}, and {N['btcRotFullRefit']} and {N['ethRotFullRefit']} once refitted. A shape fitted "
     "before a behaviour change thus stays the best choice after it, and publishing a refitted default recovers the "
     "last few percent. Rotation and shaping are complements, not substitutes.")
h2("5.7 Block space and fees")
caption("Table 8.", "Annual cost of authorisation data at the measured signature volume (12-month window scaled to 365 "
        "days). Bitcoin: P2WPKH spends only, witness data at 4 weight units per byte, fees at assumed feerates of 2 and "
        "10 sat/vB. Ethereum: EOA transactions, calldata at 16 gas per byte (EIP-2028).")
table(["Scheme", "BTC vB/sig", "BTC GB/yr", "BTC/yr @2", "BTC/yr @10", "ETH GB/yr", "ETH gas/sig"],
      tex_table("blockspace"), [1.6, 0.75, 0.75, 0.8, 0.8, 0.75, 0.82])
para(f"At today's P2WPKH volume alone, Bitcoin would store {N['btcGBrs']} GB of authorisation data per year with "
     f"SHRINCS-RS, against {N['btcGBfalcon']} GB with Falcon-512 and {N['btcGBux']} GB with the draft default UXMSS, a "
     f"saving of {N['btcGBsaved']} GB per year. At 2 and 10 sat/vB, users would pay {N['btcFeeSavedLow']} and "
     f"{N['btcFeeSavedHigh']} BTC per year less than with Falcon-512. On Ethereum the saving is {N['ethGBsaved']} GB per "
     f"year, and a SHRINCS-RS signature adds {N['ethGasRS']} gas of calldata, against {N['ethGasFalcon']} for Falcon-512 "
     f"and {N['ethGasUX']} for UXMSS, compared with a 21,000-gas base transaction. A future witness discount for "
     "post-quantum data would scale these columns but not their ordering.")
h2("5.8 State loss and dual-leaf addresses")
caption("Table 9.", "Bytes per signature over 12 months with no and with 5% signing-state loss (per key, before first "
        "use). The dual-leaf partner is chosen by the model among all stateless schemes.")
table(["Loss", "Strategy", "Bitcoin", "Ethereum"], tex_table("stateloss"), [0.6, 3.6, 1.0, 1.0], first_left=2)
para(f"Without state loss, a dual leaf only adds its 32-byte path, since every SHRINCS-RS leaf is cheaper than any "
     f"stateless scheme. With 5% of keys losing state, those keys fall back to 5.8 KB signatures and SHRINCS-RS alone "
     f"degrades by a third. Pairing it with SNOVA recovers most of that ({N['btcDualLoss']} and {N['ethDualLoss']}), "
     "and even beats the per-key oracle that lacks dual leaves (Table 9). Whether a wallet should accept a "
     "multivariate assumption for this resilience is a policy question; with standardised schemes only, the partner "
     "becomes Falcon-512 and the saving remains about 18% on week-scale data.")
h2("5.9 Key policy: registries and the Ethereum case")
caption("Table 10.", "Bytes per signature on 12 months under both key policies. Reveal: the key travels with every "
        "signature. Register: the key is written once and the wallet may rotate keys at will (rotation period "
        "optimised per scheme). SHRINCS-RS trained on the month before the test window.")
table(["Chain", "Key policy", "Falcon", "ML-DSA", "SNOVA", "UXMSS", "BX-23", "SHRINCS-RS", "Oracle"],
      tex_table("policy"), [0.75, 1.45, 0.55, 0.6, 0.55, 0.6, 0.55, 0.75, 0.55], first_left=2)
para(f"Which policy applies is a deployment fact, not a modelling choice (Table 10). Bitcoin outputs commit to a key "
     f"hash, so every spend reveals its key, and the reveal rows apply. Ethereum's externally owned accounts today send "
     f"no key at all, because ECDSA lets the verifier recover it from the signature. Standard post-quantum signatures "
     f"have no such recovery (Falcon's optional recovery mode roughly doubles the signature; Mikhaiel and Ghadafi, "
     f"2026), so an EOA-style account whose address is a key hash must carry its key in every transaction: the "
     f"reveal policy, under which SHRINCS-RS is the best single scheme on both chains. A smart-contract "
     f"(account-abstraction) wallet (Buterin et al., 2021) that stores its key in contract storage is instead a "
     f"registry; EIP-7702 (Buterin et al., 2024) lets an existing account delegate to such code, but its ECDSA key "
     f"keeps full control, so it does not by itself remove the key-revealing case. There, rotation "
     f"already gives every key the cheapest leaves, SHRINCS-RS costs {N['btcRegRS']} and {N['ethRegRS']} bytes per "
     f"signature, and SNOVA, whose 248-byte signature no longer carries its key, is better at {N['btcRegSNOVA']} and "
     f"{N['ethRegSNOVA']}; a per-key oracle that mixes schemes reaches {N['btcRegOracle']} and {N['ethRegOracle']}. Our "
     "Ethereum results therefore hold for key-revealing accounts only; on registry-based wallets shape optimisation "
     "brings no gain and a different design is needed.")
h2("5.10 Concentration and sampling uncertainty")
caption("Table 11.", "Robustness to the heaviest keys: the k most-used keys are removed from the 12-month test data. "
        "RS fixed: the tree trained on the full training month; RS refit: trained on the training month without its "
        "top k keys.")
table(["k", "BTC sigs removed", "BTC UXMSS", "BTC RS fixed", "BTC RS refit", "ETH sigs removed", "ETH UXMSS",
       "ETH RS fixed", "ETH RS refit"], tex_table("topk"), [0.55, 0.75, 0.7, 0.7, 0.7, 0.75, 0.7, 0.7, 0.7])
para(f"Removing the 100 most-used keys deletes {N['btcTopHundredShare']}% of Bitcoin's and "
     f"{N['ethTopHundredShare']}% of Ethereum's signatures, so a handful of services do dominate volume (Table 11). "
     f"The ranking does not depend on them. Without the top 10,000 keys ({N['btcTopTenKShare']}% and "
     f"{N['ethTopTenKShare']}% of signatures), UXMSS still costs {N['btcTopTenKUX']} and {N['ethTopTenKUX']} bytes "
     f"per signature, while the tree trained on all keys costs {N['btcTopTenKRS']} and {N['ethTopTenKRS']}: the shaped "
     "tree gains, not loses, when the heaviest keys leave, because they are the ones that reach its deepest leaves. "
     f"Refitting on a training month without its own top keys is worse ({N['btcTopTenKRefit']} and "
     f"{N['ethTopTenKRefit']}), since one month then under-represents the moderately heavy keys that remain over a "
     "year; a published default should be fitted on all keys. Sampling uncertainty is small by comparison. A Poisson "
     f"bootstrap over keys (2,000 replicates) gives 95% intervals of {N['btcCIlo']}\u2013{N['btcCIhi']} bytes per "
     f"signature on Bitcoin and {N['ethCIlo']}\u2013{N['ethCIhi']} on Ethereum, i.e. savings of "
     f"{N['btcCIFalconLo']}\u2013{N['btcCIFalconHi']}% and {N['ethCIFalconLo']}\u2013{N['ethCIFalconHi']}% versus "
     f"Falcon-512 and {N['btcCIBXLo']}\u2013{N['btcCIBXHi']}% and {N['ethCIBXLo']}\u2013{N['ethCIBXHi']}% versus "
     "BXMSS-23. Bitcoin's wider interval reflects its heavier concentration.")
h2("5.11 Privacy-constrained shapes")
para("The leak quantified in Section 6 is not all-or-nothing. A wallet can restrict its tree to m distinct depths: we "
     "group adjacent depth runs of the Huffman tree by dynamic programming, place each group at a single depth and use "
     "the remaining Kraft slack greedily (Table 12, Figure 8).")
figure("pareto", 6.27)
fig_caption("Figure 8.", "Bytes per signature against the activity information a signature's depth leaks, I(K;D), for "
        "trees restricted to m distinct depths (m = 1 is a balanced tree). Two or three depths capture most of the "
        "saving of the unconstrained Huffman tree at a fraction of its leakage. UXMSS (3,182 and 3,136 B at 1.72 and "
        "1.75 bits) lies far above the plotted range.")
caption("Table 12.", "Trees with at most m distinct leaf depths (contiguous groups of the Huffman depth runs, each group "
        "at one depth; unused Kraft mass is filled with dummy sibling hashes, which cost no key generation), trained on "
        "the month before the test window and evaluated on 12 months.")
table(["Chain", "m", "Depths", "I(K;D) (bits)", "B/sig"], tex_table("pareto"), [1.0, 2.3, 0.8, 1.1, 0.9], first_left=2)
para(f"With two depths, a signature reveals only whether its key is early or late in its life: {N['btcParTwoLeak']} "
     f"bits, at {N['btcParTwoBPS']} and {N['ethParTwoBPS']} bytes per signature, already most of the way from "
     f"BXMSS-23's 950 to SHRINCS-RS. Four depths reach {N['btcParFourBPS']} and {N['ethParFourBPS']} bytes, within "
     f"{N['btcParFourCost']}% and {N['ethParFourCost']}% of SHRINCS-RS, at {N['btcParFourLeak']} and "
     f"{N['ethParFourLeak']} bits. Privacy and size are therefore a dial, not a binary choice between BXMSS and "
     "SHRINCS-RS.")
h2("5.12 Signer memory and time")
caption("Table 13.", f"Signer state versus worst-case work per signature for a 2^23-leaf key, with a cached frontier: "
        f"every node whose subtree has at least m leaves is stored, plus the roots of its children and a working buffer "
        f"of 2m nodes; a signature rebuilds at most the uncached subtrees on its path. Times at the measured "
        f"single-core native cost of {N['usPerLeaf']} \u00b5s per leaf.")
table(["Cache", "RS state", "RS worst leaves", "RS worst time", "BX state", "BX worst leaves", "BX worst time"],
      tex_table("signing"), [1.3, 0.8, 0.85, 0.8, 0.8, 0.85, 0.8], first_left=1)
para(f"Lemma 1 bounds the extremes: caching all 2L \u2212 1 nodes needs {N['signFullMem']} MiB, and caching nothing "
     f"means rebuilding L \u2212 1 leaves, about {N['signNoneWorst']} s, for every signature. Neither suits a hardware "
     "wallet, but the middle ground does (Table 13). Because leaves are consumed left to right in the canonical layout, "
     "a signer can keep every node whose subtree holds at least m leaves and rebuild only the small subtrees below that "
     f"frontier, each once when first needed. This is a simple instance of the time\u2013memory trade-offs for Merkle "
     f"traversal (Jakobsson et al., 2003; Szydlo, 2004; Buchmann et al., 2008), which were designed for balanced trees; "
     f"adapting them to shaped trees could lower the worst case further. With m = 2^10 the state is {N['signTenMem']} KiB and the worst signature "
     f"rebuilds 1,502 leaves, which took {N['signTenMeasured']} ms natively on one core, while the average stays near two leaf computations per "
     "signature. The balanced tree of the same budget needs the same state and a similar worst case, so shaping does "
     "not change what hardware a signer needs.")
h2("5.13 All Bitcoin key types")
caption("Table 14.", "Every key-revealing Bitcoin output type, 12 months (reveal policy). Each type has its own "
        "2^23-leaf SHRINCS-RS tree, trained on that type's training month. Share: of all inputs except keyless anchor "
        "spends; >2^10: share of signatures from keys with more than 1,023 uses.")
table(["Output type", "Sigs (M)", "Share", ">2^10", "UXMSS", "BX-23", "SHRINCS-RS", "vs Falcon", "vs BX-23"],
      tex_table("bytype"), [1.55, 0.6, 0.55, 0.55, 0.6, 0.55, 0.75, 0.7, 0.7])
para(f"Our main Bitcoin data cover P2WPKH spends. To check that the result is not specific to that output type, we "
     f"repeated the measurement for every input type over the same training month and test year (Table 14). "
     f"Key-revealing types, namely legacy P2PKH, P2WPKH and Taproot, whose output key stands in for the key a "
     f"post-quantum output would commit to, make up {N['typeAllKeyShare']}% of all inputs. Taproot reuse is as "
     f"concentrated as P2WPKH's, and SHRINCS-RS saves {N['typeTrVsBX']} against BXMSS-23. Legacy P2PKH reuse is less "
     f"concentrated, so UXMSS fares better there, but SHRINCS-RS still costs only {N['typePkhRS']} bytes per signature "
     f"({N['typePkhVsBX']}). Over all key-revealing types together, {N['typeAllKeySigs']} M signatures, SHRINCS-RS "
     f"costs {N['typeAllKeyRS']} bytes per signature: {N['typeAllKeyVsFalcon']} against Falcon-512 and "
     f"{N['typeAllKeyVsBX']} against BXMSS-23, the same as the P2WPKH headline. Script spends (P2SH, P2WSH, bare "
     "multisig) are excluded, since their addresses commit to a script rather than to a single key.")

h1("6. Discussion")
para("**Security.** SHRINCS-RS changes only which (height, index) positions exist in the tree and in what order "
     "their leaves are used. We argue that the draft's security argument is unaffected; this is an argument, not a new "
     "proof. (i) Every leaf is a WOTS+C one-time key derived from the secret seed and its own address exactly as in the "
     "draft, so one-time security per leaf is unchanged. (ii) In a full binary tree every node has a distinct (height, "
     "index) address, so the tweaks of the tweakable hash remain unique and the domain separation on which the "
     "multi-target argument (H\u00fclsing et al., 2016) rests still holds. (iii) A forgery against any shape yields, at some node on the "
     "authentication path, either a WOTS+C forgery or a collision or second preimage of the tweakable hash, the same "
     "reduction as for a balanced tree, which nowhere uses balance. (iv) The number of hash calls an adversary can "
     "target is set by the number of nodes, 2L \u2212 1, which is shape-independent at a fixed leaf budget, and the "
     "maximum depth (at most 26 here) stays far inside the draft's limit of 255. Statefulness is unchanged: leaves are "
     "used in a fixed order, which a counter records, as in the draft, and the usual state-management risks "
     "(McGrew et al., 2016) apply unchanged. The draft itself is unaudited, and our argument "
     "inherits that status.")
para(f"**Privacy.** A signature reveals its leaf depth, hence something about how often its key has signed. "
     f"Table 15 quantifies this as the mutual information between a signature's depth and its key's total use count. "
     f"Balanced trees leak nothing, UXMSS {N['btcLeakUX']} and {N['ethLeakUX']} bits, and SHRINCS-RS, which uses many "
     f"depths, {N['btcLeakRS']} and {N['ethLeakRS']} bits, out of {N['btcHK']} and {N['ethHK']} bits of activity "
     "entropy. On transparent ledgers this leak is largely redundant: a reused address already links all of a key's "
     "signatures, so its use count is public from the address history, and a fresh address is visibly on its first "
     "use. It matters for wallets that hide address linkage, which can trade bytes for privacy with fewer depths (Section 5.11) or use BXMSS at the cost shown in Table 3. A "
     "wallet with a non-standard shape could also be fingerprinted; publishing one default reuse-shaped layout per "
     "leaf budget, which Table 4 shows to be robust, avoids that.")
caption("Table 15.", "Information leaked by leaf depth on 12 months, in bits: entropy of a random signature's depth, "
        "H(D), and its mutual information with the signing key's total use count, I(K;D). H(K) is computed on the "
        "binned histogram.")
table(["Chain", "Shape", "Depths", "H(D)", "I(K;D)"], tex_table("privacy"), [0.9, 3.3, 0.7, 0.65, 0.7], first_left=2)
para("**Alternatives to smaller signatures.** Signature aggregation (Chalkias et al., 2021) and proof-based "
     "compression, for example a STARK proving the validity of a block's signatures as in hash-based multi-signature "
     "designs for post-quantum Ethereum (Drake et al., 2025), could remove most signature bytes from the chain, but they "
     "change consensus and validation, add prover cost and are not part of the current Bitcoin proposals. Shaping "
     "applies to SHRINCS as proposed and composes with them, since any signature data that remains on chain or in a "
     "proof's witness shrinks with it. Other hash-based parameter sets for Bitcoin (Kudinov and Nick, 2025; Mateos, "
     "2026) trade signature size against the number of signatures per key; reuse-shaping is orthogonal to them and "
     "applies to any stateful Merkle component whose verifier accepts variable depth.")
para("**Deployment.** No verifier change is required. Wallets need the shape (a run-length list of depths, a few "
     "hundred bytes) and a policy to sign in depth order. Services that already reuse addresses heavily benefit most "
     "and are best able to afford 2^23-leaf key generation.")
para("**Limitations.**")
bullets([
    "Fee figures (Section 5.7) assume stated feerates and today's weight rules; a future witness discount for "
    "post-quantum signatures scales all schemes alike but changes absolute costs.",
    "Bitcoin results use key-revealing outputs (P2WPKH throughout, P2PKH and Taproot in Section 5.13); script "
    "spends are excluded; Ethereum counts externally owned accounts, not smart-contract wallets.",
    "Windows end at a common date; keys active before the window are undercounted, which the window analysis bounds "
    "but does not remove.",
    "SHRINCS is a draft; its parameters may change, though the method takes the size function Eq. (1) as input.",
    "The P2MR control-block overhead of dual-leaf spends is modelled as one 32-byte hash.",
    "The reference-implementation check used pure-Python code and trees up to 2^14 leaves; larger trees follow from "
    "the same verifier logic.",
])

h1("7. Related work")
para("**Post-quantum blockchains.** Surveys and benchmarks compare post-quantum signatures per signature and per "
     "transaction (Fern\u00e1ndez-Caram\u00e9s and Fraga-Lamas, 2020; Allende et al., 2023; Marchsreiter, 2025), and a recent evaluation projected onto five public chains finds "
     "that storage, not verification, dominates the migration cost (Mikhaiel and Ghadafi, 2026), the cost this paper "
     "reduces; quantum exposure of existing coins has been measured "
     "from revealed keys (Aggarwal et al., 2018; Schultze-Kraft et al., 2026). QRL deploys XMSS (QRL, 2016). Bitcoin proposals "
     "include P2MR outputs that commit to several leaves (Beast et al., 2024), with explicit discussion of algorithm agility "
     "through multiple post-quantum leaves (Heilman, 2026), and hash-based schemes tailored to Bitcoin (Kudinov and "
     "Nick, 2025; Nick, 2025; conduition et al., 2026; Mateos, 2026). These works choose tree shapes by reasoning "
     "about typical wallets; to our knowledge none derives the shape from measured reuse, and the draft standard "
     "explicitly leaves custom shapes to future research.")
para("**Key reuse.** Address reuse has been studied for privacy and clustering (Meiklejohn et al., 2013; Ron and "
     "Shamir, 2013; Androulaki et al., 2013) and, "
     "recently, across UTXO and account chains (St\u00fctz et al., 2026). We use reuse distributions as an input to "
     "cryptographic parameter selection.")
para("**Hash-based signatures and coding.** XMSS, LMS and their variants (Buchmann et al., 2011; H\u00fclsing, 2013; "
     "H\u00fclsing et al., 2018; McGrew et al., 2019; Kudinov et al., 2023) use balanced trees or hypertrees (H\u00fclsing et al., "
     "2013; Bernstein et al., 2015). The link "
     "between optimal trees and Huffman coding is classical (Huffman, 1952; Cover and Thomas, 2006), and Huffman-shaped "
     "Merkle trees appear in Taproot script trees (Wuille et al., 2020b) and in integrity trees for storage (Burke et al., "
     "2025; Shangguan et al., 2026), all for leaves selected once with a fixed probability. Our contribution is the "
     "sequential-consumption setting of stateful signatures, where the weights are survival counts; the entropy bound "
     "and exact divergence of Theorem 1 for that setting; the proof that such trees run on an existing verifier at a "
     "balanced tree's signer cost; and their evaluation on real reuse.")

h1("8. Conclusion")
para("How expensive a stateful post-quantum signature is on a blockchain depends less on the scheme than on the shape "
     "of its key tree and on how real keys are reused. Measured over a year on Bitcoin and Ethereum, reuse is "
     "concentrated enough that the prescribed default shape is worse than every stateless alternative, while a Huffman "
     "tree of the reuse survival function roughly halves on-chain bytes versus Falcon-512 wherever keys travel with their signatures, generalises across months "
     "and chains, costs the signer no more than a balanced tree of the same capacity, and runs on the draft verifier unchanged. Two next steps follow: "
     "rotation-aware shapes for account registries, and an interoperable, constant-time implementation measured on "
     "hardware-wallet microcontrollers.")
h1("Data and code availability")
para("All code, the BigQuery queries, the derived histograms and the scripts that generate every table and figure "
     "(scripts/make_paper_*.py), and the native timing benchmark (scripts/bench/shrincs_native.c) are available "
     "at [repository URL].")

h1("References")
REFS = [
    ("Marchsreiter, D. (2025). Towards quantum-safe blockchain: exploration of PQC and public-key recovery on "
     "embedded systems. *IET Blockchain*, 5(1), e12094. https://doi.org/10.1049/blc2.12094", False),
    ("Mikhaiel, A., Ghadafi, E. (2026). Evaluating post-quantum and hybrid signatures for blockchains: performance, "
     "storage and ledger growth. arXiv preprint arXiv:2611.34229.", False),
    ("Aggarwal, D., Brennen, G. K., Lee, T., Santha, M., Tomamichel, M. (2018). Quantum attacks on Bitcoin, and how to "
     "protect against them. *Ledger*, 3.", False),
    ("Blockchain ETL and Google Cloud (2026). Public cryptocurrency datasets in BigQuery: crypto_bitcoin and "
     "crypto_ethereum. https://cloud.google.com/bigquery/public-data", False),
    ("Beast, H., Heilman, E., Foxen Duke, I. (2024). BIP 360: Pay-to-Merkle-Root (P2MR). Draft Bitcoin Improvement "
     "Proposal. https://github.com/bitcoin/bips/blob/master/bip-0360.mediawiki", False),
    ("Buchmann, J., Dahmen, E., H\u00fclsing, A. (2011). XMSS \u2013 a practical forward secure signature scheme based on "
     "minimal security assumptions. In *PQCrypto 2011*, LNCS 7071, 117\u2013129. Springer.", False),
    ("Burke, Q., Sheatsley, R., King, R., Hines, O., Swift, M., McDaniel, P. (2025). On scalable integrity checking "
     "for secure cloud disks. In *23rd USENIX Conference on File and Storage Technologies (FAST '25)*.", False),
    ("conduition, Heilman, E., Kudinov, M., Kurbatov, O., Nick, J., remix7531 (2026). SHRINCS: a compact hash-based "
     "signature scheme. Draft BIP (no number assigned), https://github.com/SHRINCS/shrincs-bip, commit fdf8a5b; "
     "announced on the bitcoindev mailing list, 26 Aug 2026.", False),
    ("Cooper, D. A., Apon, D. C., Dang, Q. H., Davidson, M. S., Dworkin, M. J., Miller, C. A. (2020). *Recommendation "
     "for Stateful Hash-Based Signature Schemes*. NIST SP 800-208.", False),
    ("Cover, T. M., Thomas, J. A. (2006). *Elements of Information Theory*, 2nd ed. Wiley.", False),
    ("Fern\u00e1ndez-Caram\u00e9s, T. M., Fraga-Lamas, P. (2020). Towards post-quantum blockchain: a review on blockchain "
     "cryptography resistant to quantum computing attacks. *IEEE Access*, 8, 21091\u201321116.", False),
    ("Fouque, P.-A., Hoffstein, J., Kirchner, P., Lyubashevsky, V., Pornin, T., Prest, T., Ricosset, T., Seiler, G., "
     "Whyte, W., Zhang, Z. (2020). Falcon: Fast-Fourier lattice-based compact signatures over NTRU, specification "
     "v1.2. NIST PQC Round 3 submission.", False),
    ("Heilman, E. (2026). Algorithm agility for Bitcoin to maintain security in the face of quantum and classic "
     "breaks in the signature algorithms. bitcoindev mailing list, 9 Feb 2026. "
     "https://groups.google.com/g/bitcoindev/c/7jkVS1K9WLo", False),
    ("Huffman, D. A. (1952). A method for the construction of minimum-redundancy codes. *Proceedings of the IRE*, "
     "40(9), 1098\u20131101.", False),
    ("H\u00fclsing, A. (2013). W-OTS+ \u2013 shorter signatures for hash-based signature schemes. In *AFRICACRYPT 2013*, "
     "LNCS 7918, 173\u2013188. Springer.", False),
    ("H\u00fclsing, A., Butin, D., Gazdag, S.-L., Rijneveld, J., Mohaisen, A. (2018). XMSS: eXtended Merkle Signature "
     "Scheme. RFC 8391.", False),
    ("Kudinov, M., H\u00fclsing, A., Ronen, E., Yogev, E. (2023). SPHINCS+C: compressing SPHINCS+ with (almost) no "
     "cost. In *IEEE Symposium on Security and Privacy*, 1435\u20131453.", False),
    ("Kudinov, M., Nick, J. (2025). Hash-based signature schemes for Bitcoin. Cryptology ePrint Archive, Paper "
     "2025/2203. https://eprint.iacr.org/2025/2203", False),
    ("Mateos, J. (2026). WOTS-Tree: Merkle-optimized Winternitz signatures for post-quantum Bitcoin. Cryptology "
     "ePrint Archive, Paper 2026/374. https://eprint.iacr.org/2026/374", False),
    ("McGrew, D., Curcio, M., Fluhrer, S. (2019). Leighton-Micali hash-based signatures. RFC 8554.", False),
    ("Meiklejohn, S., Pomarole, M., Jordan, G., Levchenko, K., McCoy, D., Voelker, G. M., Savage, S. (2013). A fistful "
     "of bitcoins: characterizing payments among men with no names. In *Proc. Internet Measurement Conference*, "
     "127\u2013140.", False),
    ("Moffat, A., Katajainen, J. (1995). In-place calculation of minimum-redundancy codes. In *WADS 1995*, LNCS 955, "
     "393\u2013402. Springer.", False),
    ("Nick, J. (2025). SHRINCS: 324-byte stateful post-quantum signatures with static backups. Delving Bitcoin, "
     "11 Dec 2025. https://delvingbitcoin.org/t/2158", False),
    ("NIST (2024a). *Module-Lattice-Based Digital Signature Standard*. FIPS 204.", False),
    ("NIST (2024b). *Stateless Hash-Based Digital Signature Standard*. FIPS 205.", False),
    ("NIST (2025). Post-quantum cryptography: additional digital signature schemes. "
     "https://csrc.nist.gov/projects/pqc-dig-sig", False),
    ("QRL Foundation (2016). Quantum Resistant Ledger (QRL) whitepaper. https://www.theqrl.org", False),
    ("Roetteler, M., Naehrig, M., Svore, K. M., Lauter, K. (2017). Quantum resource estimates for computing elliptic "
     "curve discrete logarithms. In *ASIACRYPT 2017*, LNCS 10625, 241\u2013270. Springer.", False),
    ("Schultze-Kraft, R., Heeg, K., CryptoVizArt (2026). Measuring Bitcoin's quantum-exposed supply. Glassnode "
     "Research, 20 May 2026. https://research.glassnode.com/measuring-bitcoins-quantum-exposed-supply/", False),
    ("Shangguan, Z., Yaish, A., Malkhi, D. (2026). Authenticated data structures for dynamic workloads. Cryptology "
     "ePrint Archive, Paper 2026/1235.", False),
    ("Shor, P. W. (1997). Polynomial-time algorithms for prime factorization and discrete logarithms on a quantum "
     "computer. *SIAM Journal on Computing*, 26(5), 1484\u20131509.", False),
    ("Stebila, D., Mosca, M. (2016). Post-quantum key exchange for the Internet and the Open Quantum Safe project. In "
     "*Selected Areas in Cryptography (SAC 2016)*, LNCS 10532, 14\u201337. Springer.", False),
    ("St\u00fctz, R., Stifter, N., Dragaschnig, M., Haslhofer, B., Judmayer, A. (2026). Reuse of public keys across UTXO "
     "and account-based cryptocurrencies. arXiv:2601.19500; accepted at Financial Cryptography and Data Security "
     "(FC) 2026. [The proceedings record lists four authors, without Dragaschnig.]", True),
    ("Wuille, P., Nick, J., Towns, A. (2020b). BIP 341: Taproot: SegWit version 1 spending rules. Bitcoin Improvement "
     "Proposals. https://github.com/bitcoin/bips/blob/master/bip-0341.mediawiki", False),
    ('Allende, M., López León, D., Cerón, S., et al. (2023). Quantum-resistance in blockchain networks. *Scientific Reports*, 13, 5664.', False),
    ('Androulaki, E., Karame, G. O., Roeschlin, M., Scherer, T., Capkun, S. (2013). Evaluating user privacy in Bitcoin. In *Financial Cryptography and Data Security (FC 2013)*, LNCS, 34–51. Springer.', False),
    ("Bernstein, D. J., Hopwood, D., Hülsing, A., Lange, T., Niederhagen, R., Papachristodoulou, L., Schneider, M., Schwabe, P., Wilcox-O'Hearn, Z. (2015). SPHINCS: practical stateless hash-based signatures. In *EUROCRYPT 2015*, LNCS, 368–397. Springer.", False),
    ('Bernstein, D. J., Hülsing, A., Kölbl, S., Niederhagen, R., Rijneveld, J., Schwabe, P. (2019). The SPHINCS+ signature framework. In *ACM CCS 2019*, 2129–2146.', False),
    ('Beullens, W. (2022). MAYO: practical post-quantum signatures from oil-and-vinegar maps. In *Selected Areas in Cryptography (SAC 2021)*, LNCS, 355–376. Springer.', False),
    ('Beullens, W., Chen, M.-S., Hung, S.-H., Kannwischer, M. J., Peng, B.-Y., Shih, C.-J., Yang, B.-Y. (2023). Oil and vinegar: modern parameters and implementations. *IACR TCHES*, 2023(3), 321–365.', False),
    ('Buchmann, J., Dahmen, E., Schneider, M. (2008). Merkle tree traversal revisited. In *PQCrypto 2008*, LNCS, 63–78. Springer.', False),
    ('Buterin, V., Weiss, Y., Tirosh, D., Nacson, S., Forshtat, A., Gazso, K., Hess, T. (2021). ERC-4337: account abstraction using alt mempool. Ethereum Improvement Proposals. https://eips.ethereum.org/EIPS/eip-4337', False),
    ('Buterin, V., Wilson, S., Dietrichs, A., lightclient (2024). EIP-7702: set code for EOAs. Ethereum Improvement Proposals. https://eips.ethereum.org/EIPS/eip-7702', False),
    ('Chalkias, K., Garillot, F., Kondi, Y., Nikolaenko, V. (2021). Non-interactive half-aggregation of EdDSA and variants of Schnorr signatures. In *CT-RSA 2021*, LNCS, 577–608. Springer.', False),
    ('Drake, J., Khovratovich, D., Kudinov, M., Wagner, B. (2025). Hash-based multi-signatures for post-quantum Ethereum. *IACR Communications in Cryptology*, 2(1).', False),
    ('Ducas, L., Kiltz, E., Lepoint, T., Lyubashevsky, V., Schwabe, P., Seiler, G., Stehlé, D. (2018). CRYSTALS-Dilithium: a lattice-based digital signature scheme. *IACR TCHES*, 2018(1), 238–268.', False),
    ('Hülsing, A., Rausch, L., Buchmann, J. (2013). Optimal parameters for XMSS^MT. In *Security Engineering and Intelligence Informatics (CD-ARES 2013 Workshops)*, LNCS, 194–208. Springer.', False),
    ('Hülsing, A., Rijneveld, J., Song, F. (2016). Mitigating multi-target attacks in hash-based signatures. In *PKC 2016*, LNCS, 387–416. Springer.', False),
    ('Jakobsson, M., Leighton, T., Micali, S., Szydlo, M. (2003). Fractal Merkle tree representation and traversal. In *CT-RSA 2003*, LNCS, 314–326. Springer.', False),
    ('McGrew, D., Kampanakis, P., Fluhrer, S., Gazdag, S.-L., Butin, D., Buchmann, J. (2016). State management for hash-based signatures. In *Security Standardisation Research (SSR 2016)*, LNCS, 244–260. Springer.', False),
    ('Ron, D., Shamir, A. (2013). Quantitative analysis of the full Bitcoin transaction graph. In *Financial Cryptography and Data Security (FC 2013)*, LNCS, 6–24. Springer.', False),
    ('Szydlo, M. (2004). Merkle tree traversal in log space and time. In *EUROCRYPT 2004*, LNCS, 541–554. Springer.', False),
    ('Wang, L.-C., Tseng, P.-E., Kuan, Y.-L., Chou, C.-Y. (2026). A simple noncommutative UOV scheme. *Taiwanese Journal of Mathematics*, 30(3), 445–479.', False),
    ('Wuille, P., Nick, J., Ruffing, T. (2020a). BIP 340: Schnorr signatures for secp256k1. Bitcoin Improvement Proposals. https://github.com/bitcoin/bips/blob/master/bip-0340.mediawiki', False),
]
for text, verify in sorted(REFS, key=lambda r: r[0].lower()):
    p = para(text, size=9, after=3, align=WD_ALIGN_PARAGRAPH.LEFT)
    p.paragraph_format.left_indent = Inches(0.3)
    p.paragraph_format.first_line_indent = Inches(-0.3)
    if verify:
        r = p.add_run("  [verify before submission]")
        r.font.name, r.font.size, r.font.color.rgb = SANS, Pt(7.5), RGBColor(0xC0, 0x00, 0x00)

cp = doc.core_properties  # no personal or organisation names in metadata
cp.author, cp.last_modified_by, cp.comments = "", "", ""
cp.title = "Towards Quantum-Safe Blockchain Networks: Reuse-Shaped Hash-Based Signatures"
out = PAPER / "paper.docx"
try:
    doc.save(out)
except PermissionError:  # the file is open in Word
    out = PAPER / "paper_new.docx"
    doc.save(out)
    print("paper.docx is open in Word; wrote paper_new.docx instead")
print(f"saved {out}")
sys.exit(0)
