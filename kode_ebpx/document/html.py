"""Rendu HTML d'un document (aperçu à l'écran et source de l'export PDF)."""
from __future__ import annotations

from markupsafe import escape

from . import charts
from .markup import BOX_TITLES, Document
from .resolve import Resolver

CSS = r"""
@page { size: A4; margin: 18mm 16mm 17mm 16mm; }
* { box-sizing: border-box; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font-family: "Liberation Sans", Arial, Helvetica, sans-serif; font-size: 10pt; line-height: 1.45;
       color: #191919; margin: 0; }
.doc { max-width: 178mm; margin: 0 auto; }
.screen .doc { background: #fff; padding: 18mm 16mm; box-shadow: 0 1px 6px rgba(0,0,0,.12); margin: 12px auto; max-width: 210mm; }
.cover .over { font-size: 9pt; letter-spacing: .1em; color: #444; text-transform: uppercase; margin: 0 0 4mm; }
.cover h1.title { font-size: 25pt; line-height: 1.22; color: #22325c; margin: 0 0 3mm; border: 0; padding: 0; }
.cover .sub { font-size: 11.8pt; margin-bottom: 4mm; }
.cover .place { font-size: 9.3pt; color: #555; line-height: 1.5; }
.cover .rule { border-top: 3px solid #22325c; margin: 9mm 0 7mm; }
.toc { background: #f6f7fa; padding: 5mm 6.5mm; columns: 2; column-gap: 10mm; font-size: 10pt; line-height: 2.05; }
.toc .t { font-weight: bold; color: #22325c; column-span: all; margin-bottom: 1mm; }
.toc div { break-inside: avoid; }
h1 { font-size: 17pt; color: #22325c; margin: 8mm 0 4mm; padding-bottom: 2.4mm; border-bottom: 1px solid #e0e1e3;
     break-after: avoid; line-height: 1.2; }
h2 { font-size: 12pt; color: #22325c; margin: 5.5mm 0 2.2mm; break-after: avoid; }
h3 { font-size: 9.6pt; color: #22325c; margin: 4mm 0 1.6mm; break-after: avoid; }
h1:first-child { margin-top: 0; }
.pb + h1 { margin-top: 8mm; }
p { margin: 0 0 2.6mm; text-align: left; orphans: 3; widows: 3; }
ul, ol { margin: 0 0 3mm; padding-left: 6.5mm; }
li { margin-bottom: .9mm; }
.box { background: #f6f7fa; border-left: 3px solid #22325c; padding: 3.6mm 5mm 2.5mm; margin: 4mm 0; font-size: 9.5pt;
       line-height: 1.7; break-inside: avoid; }
.box .bt { font-weight: bold; color: #22325c; margin-bottom: 1.4mm; font-size: 9.5pt; }
.box p, .box li { margin-bottom: .6mm; }
.box ol, .box ul { padding-left: 4mm; }
.swot { display: grid; grid-template-columns: 1fr 1fr; gap: 1.8mm; margin: 4mm 0; break-inside: avoid; }
.sw { font-size: 6.9pt; line-height: 1.45; break-inside: avoid; }
.sw .sh { display: flex; justify-content: space-between; align-items: baseline; color: #fff; padding: 1.6mm 2.6mm;
          font-weight: bold; font-size: 8.4pt; letter-spacing: .02em; }
.sw .sh span { font-weight: normal; font-size: 6.6pt; letter-spacing: 0; }
.sw .sb { padding: 2.4mm 2.6mm 2mm; }
.sw ul { padding-left: 4.5mm; margin: 0; } .sw li { margin-bottom: 1.6mm; }
.sw.forces .sh, .sw.opportunites .sh { background: #22325c; } .sw.forces .sb, .sw.opportunites .sb { background: #eef1f7; }
.sw.faiblesses .sh, .sw.menaces .sh { background: #8a3324; } .sw.faiblesses .sb, .sw.menaces .sb { background: #f8eeeb; }
table.t { width: 100%; border-collapse: collapse; font-size: 8.2pt; line-height: 1.32; margin: 2mm 0 2.4mm; }
table.t th { background: #22325c; color: #fff; font-weight: bold; text-align: left; padding: 1.5mm 2.3mm; }
table.t td { padding: 1.5mm 2.3mm; border-bottom: 1px solid #e0e1e3; vertical-align: top; }
table.t tr { break-inside: avoid; }
table.t .n { text-align: right; white-space: nowrap; }
table.t tr.total td { background: #f2e6d0; font-weight: bold; }
table.t tr.gras td { font-weight: bold; }
table.t tr.section td { font-weight: bold; color: #22325c; background: #fff; }
table.t tr.entete td { background: #22325c; color: #fff; font-weight: bold; }
table.t tr.sous td:first-child { padding-left: 5mm; }
.tnote { font-size: 7.2pt; color: #555; line-height: 1.4; margin: -1mm 0 3.5mm; }
.kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 2.6mm; margin: 4mm 0 4.5mm; }
.kpi { background: #f2e6d0; border-radius: 1.5mm; padding: 4.4mm 3.8mm 5mm; break-inside: avoid; }
.kpi .kl { font-size: 7.8pt; letter-spacing: .06em; text-transform: uppercase; color: #22325c; margin-bottom: .6mm; }
.kpi .kv { font-size: 15.5pt; font-weight: bold; color: #22325c; line-height: 1.25; margin-bottom: 1mm; }
.kpi .ks { font-size: 8pt; color: #555; line-height: 1.4; }
figure { margin: 3mm 0 4mm; break-inside: avoid; }
figure svg { width: 100%; height: auto; display: block; }
figcaption { font-size: 7.2pt; color: #555; line-height: 1.4; margin-top: 1.6mm; }
.org { margin: 4mm 0 1mm; font-size: 6.6pt; break-inside: avoid; }
.org .head { margin: 0 auto 4mm; width: 52mm; background: #22325c; color: #fff; text-align: center; padding: 1.8mm;
             border-radius: 1mm; position: relative; }
.org .head .k { font-size: 5.6pt; letter-spacing: .14em; opacity: .85; } .org .head .n { font-weight: bold; font-size: 7.8pt; }
.org .dirs { display: grid; gap: 2.4mm; border-top: 1px solid #9aa3b5; padding-top: 3mm; position: relative; }
.org .dir .db { background: #eef1f7; border: 1px solid #c6cddb; border-radius: 1mm; padding: 1.6mm 2mm; min-height: 15mm; }
.org .dir .dn { font-weight: bold; color: #22325c; font-size: 6.8pt; }
.org .dir .dc { margin-top: 1mm; }
.org .dir .st { margin: 2mm 0 0 3mm; border-left: 1px solid #9aa3b5; padding-left: 2.4mm; }
.org .dir .st div { border: 1px solid #d0d5df; border-radius: .8mm; padding: 1mm 1.6mm; margin-bottom: 1.4mm; background: #fff; }
.pb { break-after: page; height: 0; }
.err { color: #b42318; }
"""


def _runs_html(runs) -> str:
    out = []
    for text, bold, italic in runs:
        t = str(escape(text))
        if italic:
            t = f"<em>{t}</em>"
        if bold:
            t = f"<strong>{t}</strong>"
        out.append(t)
    return "".join(out)


class HtmlRenderer:
    def __init__(self, doc: Document, r: Resolver):
        self.doc, self.r = doc, r
        self.fig = 0

    def inline(self, text):
        return _runs_html(self.r.runs(text))

    def fragment(self) -> str:
        """Blocs du document sans page de garde ni styles (réponses de l'assistant IA)."""
        return self._blocks([])

    def render(self, screen=False) -> str:
        body = self._blocks([self.cover()])
        title = escape(self.r.text(self.doc.meta.get("titre", "Business plan")))
        cls = "screen" if screen else "print"
        bg = "background:#eef0f3;" if screen else ""
        return (f"<!DOCTYPE html><html lang=\"fr\"><head><meta charset=\"utf-8\"><title>{title}</title>"
                f"<style>{CSS}</style></head><body class=\"{cls}\" style=\"{bg}\"><div class=\"doc\">{body}</div>"
                f"</body></html>")

    def _blocks(self, parts: list) -> str:
        group: list = []
        for blk in self.doc.blocks + [None]:
            if blk is not None and blk.kind == "box" and blk.opts.get("style") in BOX_TITLES:
                group.append(self.block(blk))
                continue
            if group:
                parts.append('<div class="swot">' + "".join(group) + "</div>")
                group = []
            if blk is not None:
                parts.append(self.block(blk))
        return "\n".join(p for p in parts if p)

    def cover(self) -> str:
        m = self.doc.meta
        if not m.get("titre"):
            return ""
        h = ['<div class="cover">']
        if m.get("surtitre"):
            h.append(f'<div class="over">{self.inline(m["surtitre"])}</div>')
        h.append(f'<h1 class="title">{self.inline(m["titre"])}</h1>')
        if m.get("sous-titre"):
            h.append(f'<div class="sub">{self.inline(m["sous-titre"])}</div>')
        place = [x for x in (m.get("lieu"), m.get("mention")) if x]
        if place:
            h.append('<div class="place">' + "<br>".join(self.inline(x) for x in place) + "</div>")
        h.append('<div class="rule"></div></div>')
        return "".join(h)

    def block(self, b) -> str:
        k = b.kind
        if k in ("h1", "h2", "h3"):
            return f"<{k}>{self.inline(b.text)}</{k}>"
        if k == "p":
            return f"<p>{self.inline(b.text)}</p>"
        if k in ("ul", "ol"):
            start = f' start="{b.opts.get("start", 1)}"' if k == "ol" and b.opts.get("start", 1) != 1 else ""
            return f"<{k}{start}>" + "".join(f"<li>{self.inline(i)}</li>" for i in b.items) + f"</{k}>"
        if k == "pagebreak":
            return '<div class="pb"></div>'
        if k == "toc":
            items = "".join(f"<div>{self.inline(t)}</div>" for t in self.doc.headings(1))
            return f'<div class="toc"><div class="t">{escape(b.text or "Sommaire")}</div>{items}</div>'
        if k == "box":
            return self.box(b)
        if k == "table":
            return self.table(b)
        if k == "chart":
            return self.chart(b)
        if k == "kpis":
            cards = self.r.kpis(b)
            return '<div class="kpis">' + "".join(
                f'<div class="kpi"><div class="kl">{escape(c["label"])}</div><div class="kv">{escape(c["value"])}</div>'
                f'<div class="ks">{_runs_html(c["sub"])}</div></div>' for c in cards) + "</div>"
        if k == "org":
            return self.org(b)
        return ""

    def box(self, b) -> str:
        style = b.opts.get("style", "encadre")
        inner = "".join(self.block(c) for c in b.children)
        if style == "encadre":
            title = f'<div class="bt">{self.inline(b.text)}</div>' if b.text else ""
            return f'<div class="box">{title}{inner}</div>'
        return (f'<div class="sw {style}"><div class="sh">{BOX_TITLES[style]}<span>{self.inline(b.text)}</span></div>'
                f'<div class="sb">{inner}</div></div>')

    def table(self, b) -> str:
        t = self.r.table(b)
        cols = ""
        if t["widths"]:
            tot = sum(t["widths"]) or 1
            cols = "<colgroup>" + "".join(f'<col style="width:{w * 100 / tot:.2f}%">' for w in t["widths"]) + "</colgroup>"
        h = [f'<table class="t">{cols}']
        if t["header"]:
            h.append("<thead><tr>")
            n = len(t["header"])
            for i, cell in enumerate(t["header"]):
                span = t["ncols"] - n + 1 if i == n - 1 and n < t["ncols"] else 1
                cls = ' class="n"' if i in t["numeric"] and i > 0 else ""
                sp = f' colspan="{span}"' if span > 1 else ""
                h.append(f"<th{cls}{sp}>{_runs_html(cell)}</th>")
            h.append("</tr></thead>")
        h.append("<tbody>")
        for row in t["rows"]:
            h.append(f'<tr class="{row["kind"]}">')
            cells = row["cells"]
            for i, c in enumerate(cells):
                span = t["ncols"] - len(cells) + 1 if i == len(cells) - 1 and len(cells) < t["ncols"] else 1
                sp = f' colspan="{span}"' if span > 1 else ""
                cls = ' class="n"' if (i in t["numeric"] and i > 0 and row["kind"] not in ("section",)) else ""
                h.append(f"<td{cls}{sp}>{_runs_html(c['runs'])}</td>")
            h.append("</tr>")
        h.append("</tbody></table>")
        if t["note"]:
            h.append(f'<div class="tnote">{self.inline(t["note"])}</div>')
        return "".join(h)

    def chart(self, b) -> str:
        spec = self.r.chart(b)
        try:
            svg = charts.svg(spec)
        except Exception as e:  # données incomplètes
            return f'<p class="err">Graphique impossible : {escape(str(e))}</p>'
        cap = f"<figcaption>{_runs_html(spec['caption'])}</figcaption>" if spec["caption"] else ""
        return f"<figure>{svg}{cap}</figure>"

    def org(self, b) -> str:
        o = self.r.org(b)
        head = o["head"]
        dirs = "".join(
            f'<div class="dir"><div class="db"><div class="dn">{escape(d["name"])}</div>'
            f'<div class="dc">{escape(d["chief"])}</div></div>'
            f'<div class="st">' + "".join(f"<div>{escape(s)}</div>" for s in d["staff"]) + "</div></div>"
            for d in o["dirs"])
        n = max(len(o["dirs"]), 1)
        cap = f"<figcaption>{_runs_html(o['caption'])}</figcaption>" if o["caption"] else ""
        return (f'<figure class="org"><div class="head"><div class="k">{escape(head[0])}</div>'
                f'<div class="n">{escape(head[1] if len(head) > 1 else "")}</div></div>'
                f'<div class="dirs" style="grid-template-columns:repeat({n},1fr)">{dirs}</div>{cap}</figure>')


def render_html(doc: Document, r: Resolver, screen=False) -> str:
    return HtmlRenderer(doc, r).render(screen=screen)
