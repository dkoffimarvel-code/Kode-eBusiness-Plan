"""Export PDF : rendu du HTML par le moteur de Chrome ou d'Edge (mode sans interface),
puis ajout du pied de page (« … — page 3 / 21 ») et du filigrane.

Sous Windows, Microsoft Edge est toujours présent : aucun logiciel à installer.
Le chemin du navigateur peut être imposé par ``KODE_NAVIGATEUR``. À défaut de
navigateur, LibreOffice convertit le document Word.
"""
from __future__ import annotations

import glob
import io
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
]
NAMES = ["chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "microsoft-edge", "msedge", "chrome"]


class PdfError(Exception):
    pass


def find_browser() -> str | None:
    env = os.environ.get("KODE_NAVIGATEUR")
    if env and Path(env).exists():
        return env
    for c in CANDIDATES:
        if Path(c).exists():
            return c
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for sub in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
            p = Path(local) / sub
            if p.exists():
                return str(p)
    for n in NAMES:
        p = shutil.which(n)
        if p:
            return p
    for p in sorted(glob.glob("/opt/pw-browsers/chromium*/chrome-linux*/chrome")) + ["/opt/pw-browsers/chromium"]:
        if Path(p).is_file():
            return p
    return None


def html_to_pdf(html: str, timeout: int = 120) -> bytes:
    browser = find_browser()
    if not browser:
        raise PdfError("Aucun navigateur Chrome ou Edge trouvé pour produire le PDF "
                       "(renseignez KODE_NAVIGATEUR dans config.env).")
    with tempfile.TemporaryDirectory(prefix="kode_pdf_") as tmp:
        src = Path(tmp) / "document.html"
        out = Path(tmp) / "document.pdf"
        src.write_text(html, encoding="utf-8")
        cmd = [browser, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
               "--disable-extensions", f"--user-data-dir={Path(tmp) / 'profil'}", "--no-pdf-header-footer",
               "--print-to-pdf-no-header", f"--print-to-pdf={out}", src.as_uri()]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise PdfError(f"Le navigateur n'a pas pu produire le PDF ({e}).") from e
        if not out.exists() or out.stat().st_size == 0:
            raise PdfError("Le navigateur n'a pas produit de PDF.")
        return out.read_bytes()


def docx_to_pdf(docx: bytes, timeout: int = 180) -> bytes:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        for c in (r"C:\Program Files\LibreOffice\program\soffice.exe",):
            if Path(c).exists():
                soffice = c
    if not soffice:
        raise PdfError("Ni Chrome/Edge ni LibreOffice ne sont disponibles pour produire le PDF.")
    with tempfile.TemporaryDirectory(prefix="kode_pdf_") as tmp:
        src = Path(tmp) / "document.docx"
        src.write_bytes(docx)
        subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(src)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
        out = Path(tmp) / "document.pdf"
        if not out.exists():
            raise PdfError("LibreOffice n'a pas produit de PDF.")
        return out.read_bytes()


def decorate(pdf: bytes, footer: str = "", watermark: str = "") -> bytes:
    """Ajoute le pied de page numéroté et le filigrane à chaque page."""
    from pypdf import PdfReader, PdfWriter
    from reportlab.lib.colors import Color
    from reportlab.pdfgen import canvas

    reader = PdfReader(io.BytesIO(pdf))
    writer = PdfWriter(clone_from=reader)
    n = len(writer.pages)
    for i, page in enumerate(writer.pages, start=1):
        w = float(page.mediabox.width)
        h = float(page.mediabox.height)
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(w, h))
        if watermark:
            c.saveState()
            c.translate(w / 2, h / 2)
            c.rotate(54)
            c.setFont("Helvetica-Bold", 170 if len(watermark) <= 6 else max(60, 1000 // len(watermark)))
            c.setFillColor(Color(0.55, 0.55, 0.55, alpha=0.2))
            c.setStrokeColor(Color(0.45, 0.45, 0.45, alpha=0.45))
            c.setLineWidth(2.2)
            t = c.beginText()
            t.setTextRenderMode(2)
            tw = c.stringWidth(watermark, "Helvetica-Bold", 170 if len(watermark) <= 6 else max(60, 1000 // len(watermark)))
            t.setTextOrigin(-tw / 2, -55)
            t.textLine(watermark)
            c.drawText(t)
            c.restoreState()
        if footer is not None:
            c.setFont("Helvetica", 6.2)
            c.setFillColor(Color(0.45, 0.45, 0.45))
            label = f"{footer} — page {i} / {n}" if footer else f"page {i} / {n}"
            c.drawRightString(w - 45.4, 22, label)
        c.save()
        buf.seek(0)
        overlay = PdfReader(buf).pages[0]
        page.merge_page(overlay)
    writer.add_metadata({k: v for k, v in (reader.metadata or {}).items() if isinstance(v, str)})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
