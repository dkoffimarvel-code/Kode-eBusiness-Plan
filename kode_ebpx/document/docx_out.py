"""Export Word (.docx) d'un document, avec la même mise en forme que le PDF."""
from __future__ import annotations

import io

from docx import Document as Docx
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Mm, Pt, RGBColor

from . import charts
from .markup import BOX_TITLES, Document
from .resolve import Resolver

NAVY = RGBColor(0x22, 0x32, 0x5C)
TEXT = RGBColor(0x19, 0x19, 0x19)
GREY = RGBColor(0x55, 0x55, 0x55)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
FONT = "Arial"
SW_COLORS = {"forces": ("22325C", "EEF1F7"), "opportunites": ("22325C", "EEF1F7"),
             "faiblesses": ("8A3324", "F8EEEB"), "menaces": ("8A3324", "F8EEEB")}


def _shade(el, fill):
    pr = el.get_or_add_tcPr() if hasattr(el, "get_or_add_tcPr") else el.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    pr.append(shd)


def _cell_borders(cell, **edges):
    tcPr = cell._tc.get_or_add_tcPr()
    b = OxmlElement("w:tcBorders")
    for edge in ("top", "left", "bottom", "right"):
        spec = edges.get(edge)
        e = OxmlElement(f"w:{edge}")
        if spec:
            sz, color = spec
            e.set(qn("w:val"), "single")
            e.set(qn("w:sz"), str(sz))
            e.set(qn("w:color"), color)
        else:
            e.set(qn("w:val"), "nil")
        b.append(e)
    tcPr.append(b)


def _cell_margins(table, top=60, bottom=60, left=110, right=110):
    tblPr = table._tbl.tblPr
    m = OxmlElement("w:tblCellMar")
    for k, v in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        e = OxmlElement(f"w:{k}")
        e.set(qn("w:w"), str(v))
        e.set(qn("w:type"), "dxa")
        m.append(e)
    tblPr.append(m)


def _no_borders(table):
    tblPr = table._tbl.tblPr
    b = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{edge}")
        e.set(qn("w:val"), "nil")
        b.append(e)
    tblPr.append(b)


def _spacing(table, twips):
    tblPr = table._tbl.tblPr
    e = OxmlElement("w:tblCellSpacing")
    e.set(qn("w:w"), str(twips))
    e.set(qn("w:type"), "dxa")
    tblPr.append(e)


def _para_border_bottom(p, color="E0E1E3", sz=6, space=4):
    pPr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    b = OxmlElement("w:bottom")
    b.set(qn("w:val"), "single")
    b.set(qn("w:sz"), str(sz))
    b.set(qn("w:space"), str(space))
    b.set(qn("w:color"), color)
    bdr.append(b)
    pPr.append(bdr)


def _keep_next(p):
    p.paragraph_format.keep_with_next = True


def _field(run, code):
    for tag, text in (("begin", None), (None, code), ("end", None)):
        if tag:
            f = OxmlElement("w:fldChar")
            f.set(qn("w:fldCharType"), tag)
            run._r.append(f)
        else:
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = f" {text} "
            run._r.append(it)


class DocxRenderer:
    def __init__(self, doc: Document, r: Resolver):
        self.doc, self.r = doc, r
        self.d = Docx()
        self._setup()

    def _setup(self):
        s = self.d.sections[0]
        s.page_width, s.page_height = Mm(210), Mm(297)
        s.left_margin = s.right_margin = Mm(16)
        s.top_margin, s.bottom_margin = Mm(18), Mm(17)
        s.footer_distance = Mm(7)
        st = self.d.styles["Normal"]
        st.font.name = FONT
        st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
        st.font.size = Pt(10)
        st.font.color.rgb = TEXT
        pf = st.paragraph_format
        pf.space_after = Pt(6.5)
        pf.line_spacing = 1.18
        for name, size, before, after in (("Heading 1", 15.5, 20, 9), ("Heading 2", 11.6, 13, 5),
                                          ("Heading 3", 8.6, 9, 3)):
            h = self.d.styles[name]
            h.font.name = FONT
            rf = h.element.rPr.rFonts
            for att in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
                if rf.get(qn(att)) is not None:
                    del rf.attrib[qn(att)]
            rf.set(qn("w:ascii"), FONT)
            rf.set(qn("w:hAnsi"), FONT)
            h.font.size = Pt(size)
            h.font.bold = True
            h.font.italic = False
            h.font.color.rgb = NAVY
            h.paragraph_format.space_before = Pt(before)
            h.paragraph_format.space_after = Pt(after)
            h.paragraph_format.keep_with_next = True
        # pied de page numéroté
        footer = s.footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        txt = self.r.text(self.doc.meta.get("pied", ""))
        run = footer.add_run((txt + " — " if txt else "") + "page ")
        run2 = footer.add_run()
        _field(run2, "PAGE")
        run3 = footer.add_run(" / ")
        run4 = footer.add_run()
        _field(run4, "NUMPAGES")
        for rr in (run, run2, run3, run4):
            rr.font.size = Pt(6.2)
            rr.font.color.rgb = GREY

    # ------------------------------------------------------------------
    def runs(self, p, runs, size=None, color=None, bold=None):
        for text, b, i in runs:
            rr = p.add_run(text)
            rr.bold = True if (b or bold) else None
            rr.italic = True if i else None
            if size:
                rr.font.size = Pt(size)
            if color is not None:
                rr.font.color.rgb = color
        return p

    def para(self, text="", container=None, size=None, color=None, style=None, bold=None, runs=None, after=None,
             line=None):
        c = container or self.d
        p = c.add_paragraph(style=style) if style else c.add_paragraph()
        self.runs(p, runs if runs is not None else self.r.runs(text), size=size, color=color, bold=bold)
        if after is not None:
            p.paragraph_format.space_after = Pt(after)
        if line is not None:
            p.paragraph_format.line_spacing = line
        return p

    def render(self) -> bytes:
        self.cover()
        group = []
        blocks = self.doc.blocks
        for b in blocks + [None]:
            if b is not None and b.kind == "box" and b.opts.get("style") in BOX_TITLES:
                group.append(b)
                continue
            if group:
                self.swot(group)
                group = []
            if b is not None:
                self.block(b, self.d)
        out = io.BytesIO()
        self.d.core_properties.title = self.r.text(self.doc.meta.get("titre", ""))
        self.d.core_properties.author = "ERP Kode eBPx"
        self.d.save(out)
        return out.getvalue()

    def cover(self):
        m = self.doc.meta
        if not m.get("titre"):
            return
        if m.get("surtitre"):
            p = self.para(self.r.text(m["surtitre"]).upper(), size=7.6, color=GREY, after=10)
            for rr in p.runs:
                rr.font._element.get_or_add_rPr()
                sp = OxmlElement("w:spacing")
                sp.set(qn("w:val"), "24")
                rr._r.get_or_add_rPr().append(sp)
        p = self.para(runs=self.r.runs(m["titre"]), size=19, color=NAVY, bold=True, after=8, line=1.05)
        if m.get("sous-titre"):
            self.para(m["sous-titre"], size=10.5, after=9)
        for k in ("lieu", "mention"):
            if m.get(k):
                self.para(m[k], size=8.6, color=GREY, after=0)
        p = self.para("", after=18)
        _para_border_bottom(p, "22325C", 18, 1)
        del p

    def block(self, b, c):
        k = b.kind
        if k in ("h1", "h2", "h3"):
            p = c.add_paragraph(style={"h1": "Heading 1", "h2": "Heading 2", "h3": "Heading 3"}[k]) \
                if c is self.d else c.add_paragraph()
            self.runs(p, self.r.runs(b.text))
            if k == "h1":
                _para_border_bottom(p)
            return
        if k == "p":
            self.para(b.text, container=c)
            return
        if k in ("ul", "ol"):
            style = "List Bullet" if k == "ul" else "List Number"
            for n, item in enumerate(b.items, start=b.opts.get("start", 1)):
                if c is self.d:
                    p = self.para(item, container=c, style=style, after=2.5)
                else:
                    prefix = "•  " if k == "ul" else f"{n}. "
                    p = self.para(container=c, runs=[(prefix, False, False)] + self.r.runs(item), after=2)
                    p.paragraph_format.left_indent = Mm(3)
                    p.paragraph_format.first_line_indent = Mm(-3)
            return
        if k == "pagebreak":
            self.d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
            return
        if k == "toc":
            self.toc(b)
            return
        if k == "box":
            if b.opts.get("style") in BOX_TITLES:
                self.swot([b])
            else:
                self.callout(b)
            return
        if k == "table":
            self.table(b)
            return
        if k == "chart":
            self.chart(b)
            return
        if k == "kpis":
            self.kpis(b)
            return
        if k == "org":
            self.org(b)

    def toc(self, b):
        heads = self.doc.headings(1)
        half = (len(heads) + 1) // 2
        t = self.d.add_table(rows=1, cols=2)
        _no_borders(t)
        _cell_margins(t, 120, 120, 200, 200)
        for i, cell in enumerate(t.rows[0].cells):
            _shade(cell._tc, "F6F7FA")
            first = cell.paragraphs[0]
            if i == 0:
                self.runs(first, [(b.text or "Sommaire", True, False)], size=8.6, color=NAVY)
            for h in (heads[:half] if i == 0 else heads[half:]):
                self.para(h, container=cell, size=8.6, after=2.5)
        self.d.add_paragraph()

    def callout(self, b):
        t = self.d.add_table(rows=1, cols=1)
        cell = t.rows[0].cells[0]
        _shade(cell._tc, "F6F7FA")
        _cell_borders(cell, left=(18, "22325C"))
        _cell_margins(t, 120, 80, 220, 160)
        first = cell.paragraphs[0]
        if b.text:
            self.runs(first, self.r.runs(b.text), size=8.6, color=NAVY, bold=True)
        for child in b.children:
            self._small(child, cell, 8.6)
        if not b.text:
            first._p.getparent().remove(first._p)
        self.d.add_paragraph().paragraph_format.space_after = Pt(2)

    def _small(self, child, cell, size):
        if child.kind == "p":
            self.para(child.text, container=cell, size=size, after=2, line=1.4)
        elif child.kind in ("ul", "ol"):
            for n, item in enumerate(child.items, start=child.opts.get("start", 1)):
                prefix = "•  " if child.kind == "ul" else f"{n}. "
                p = self.para(container=cell, runs=[(prefix, False, False)] + self.r.runs(item), size=size, after=2,
                              line=1.35)
                p.paragraph_format.left_indent = Mm(3)
                p.paragraph_format.first_line_indent = Mm(-3)
        else:
            self.block(child, cell)

    def swot(self, boxes):
        for i in range(0, len(boxes), 2):
            pair = boxes[i:i + 2]
            t = self.d.add_table(rows=1, cols=2)
            _no_borders(t)
            _spacing(t, 40)
            _cell_margins(t, 0, 80, 120, 120)
            for cell, b in zip(t.rows[0].cells, pair):
                style = b.opts["style"]
                head, body = SW_COLORS[style]
                _shade(cell._tc, body)
                p = cell.paragraphs[0]
                _shade(p._p, head)
                self.runs(p, [(BOX_TITLES[style] + "    ", True, False)], size=8.4, color=WHITE)
                self.runs(p, self.r.runs(b.text), size=6.6, color=WHITE)
                p.paragraph_format.space_after = Pt(4)
                for child in b.children:
                    self._small(child, cell, 6.9)
            self.d.add_paragraph().paragraph_format.space_after = Pt(2)

    def table(self, b):
        t = self.r.table(b)
        ncols = t["ncols"]
        rows = t["rows"]
        nrows = len(rows) + (1 if t["header"] else 0)
        tab = self.d.add_table(rows=nrows, cols=ncols)
        tab.alignment = WD_TABLE_ALIGNMENT.CENTER
        _no_borders(tab)
        _cell_margins(tab, 45, 45, 100, 100)
        widths = t["widths"]
        if not widths and t["numeric"] and ncols > 2:
            widths = [2.6] + [1] * (ncols - 1)  # libellé plus large que les colonnes de chiffres
        if widths:
            tot = sum(widths[:ncols]) or 1
            for i, w in enumerate(widths[:ncols]):
                for row in tab.rows:
                    row.cells[i].width = Mm(178 * w / tot)
        r0 = 0
        if t["header"]:
            hdr = tab.rows[0]
            n = len(t["header"])
            if n < ncols:
                hdr.cells[n - 1].merge(hdr.cells[ncols - 1])
            for i, runs in enumerate(t["header"]):
                cell = hdr.cells[i]
                _shade(cell._tc, "22325C")
                p = cell.paragraphs[0]
                self.runs(p, runs, size=7.7, color=WHITE, bold=True)
                if i in t["numeric"] and i > 0:
                    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                p.paragraph_format.space_after = Pt(0)
            _repeat_header(hdr)
            r0 = 1
        for ri, row in enumerate(rows):
            trow = tab.rows[r0 + ri]
            _cant_split(trow)
            cells = row["cells"]
            if len(cells) < ncols and cells:
                trow.cells[len(cells) - 1].merge(trow.cells[ncols - 1])
            for i, c in enumerate(cells[:ncols]):
                cell = trow.cells[i]
                kind = row["kind"]
                fill = {"total": "F2E6D0", "entete": "22325C"}.get(kind)
                if fill:
                    _shade(cell._tc, fill)
                _cell_borders(cell, bottom=(4, "E0E1E3"))
                p = cell.paragraphs[0]
                self.runs(p, c["runs"], size=7.7, color=WHITE if kind == "entete" else (NAVY if kind == "section" else None),
                          bold=kind in ("total", "gras", "section", "entete"))
                p.paragraph_format.space_after = Pt(0)
                p.paragraph_format.line_spacing = 1.1
                if kind == "sous" and i == 0:
                    p.paragraph_format.left_indent = Mm(3)
                if i in t["numeric"] and i > 0 and kind != "section":
                    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        if t["note"]:
            self.para(t["note"], size=6.9, color=GREY, after=9, line=1.15)
        else:
            self.d.add_paragraph().paragraph_format.space_after = Pt(0)

    def chart(self, b):
        spec = self.r.chart(b)
        try:
            data = charts.png(spec)
        except Exception as e:
            self.para(f"Graphique impossible : {e}")
            return
        self.d.add_picture(io.BytesIO(data), width=Mm(178))
        if spec["caption"]:
            self.para(runs=spec["caption"], size=6.9, color=GREY, after=9, line=1.15)

    def kpis(self, b):
        cards = self.r.kpis(b)
        for i in range(0, len(cards), 3):
            chunk = cards[i:i + 3]
            t = self.d.add_table(rows=1, cols=3)
            _no_borders(t)
            _spacing(t, 70)
            _cell_margins(t, 120, 120, 150, 150)
            for cell, card in zip(t.rows[0].cells, chunk):
                _shade(cell._tc, "F2E6D0")
                p = cell.paragraphs[0]
                self.runs(p, [(card["label"].upper(), False, False)], size=7.2, color=NAVY)
                p.paragraph_format.space_after = Pt(1)
                p2 = self.para(card["value"], container=cell, size=14.5, color=NAVY, bold=True, after=2, line=1.05)
                del p2
                self.para(container=cell, runs=card["sub"], size=7.4, color=GREY, after=0, line=1.2)
        self.d.add_paragraph().paragraph_format.space_after = Pt(2)

    def org(self, b):
        o = self.r.org(b)
        n = max(len(o["dirs"]), 1)
        t = self.d.add_table(rows=2, cols=n)
        _no_borders(t)
        _spacing(t, 40)
        _cell_margins(t, 60, 60, 90, 90)
        top = t.rows[0].cells[0]
        if n > 1:
            top = top.merge(t.rows[0].cells[n - 1])
        p = top.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        self.runs(p, [(o["head"][0], False, False)], size=5.8, color=NAVY)
        p2 = self.para(o["head"][1] if len(o["head"]) > 1 else "", container=top, size=8, color=NAVY, bold=True, after=2)
        p2.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for cell, d in zip(t.rows[1].cells, o["dirs"]):
            _shade(cell._tc, "EEF1F7")
            p = cell.paragraphs[0]
            self.runs(p, [(d["name"], True, False)], size=6.8, color=NAVY)
            p.paragraph_format.space_after = Pt(1)
            self.para(d["chief"], container=cell, size=6.6, after=4)
            for s in d["staff"]:
                q = self.para("▪ " + s, container=cell, size=6.4, after=1.5, line=1.1)
                q.paragraph_format.left_indent = Mm(2)
        if o["caption"]:
            self.para(runs=o["caption"], size=6.9, color=GREY, after=9)


def _repeat_header(row):
    trPr = row._tr.get_or_add_trPr()
    e = OxmlElement("w:tblHeader")
    e.set(qn("w:val"), "true")
    trPr.append(e)


def _cant_split(row):
    trPr = row._tr.get_or_add_trPr()
    e = OxmlElement("w:cantSplit")
    e.set(qn("w:val"), "true")
    trPr.append(e)


def render_docx(doc: Document, r: Resolver) -> bytes:
    return DocxRenderer(doc, r).render()


__all__ = ["render_docx", "Cm", "WD_SECTION"]
