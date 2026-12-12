"""Graphiques des documents (courbes, barres, barres horizontales) dessinés avec matplotlib."""
from __future__ import annotations

import io

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

from .resolve import fmt_number  # noqa: E402

BLUE = "#2f72d8"
ORANGE = "#f07b2d"
GRID = "#e3e6ec"
TEXT = "#4a4f5c"
NAVY = "#22325c"
PALETTE = [BLUE, ORANGE, "#2b8a3e", "#8a3324", "#7048e8", "#868e96"]


def _font():
    names = {f.name for f in font_manager.fontManager.ttflist}
    for n in ("Liberation Sans", "Arial", "Helvetica", "DejaVu Sans"):
        if n in names:
            return n
    return "sans-serif"


def _figure(spec, width_in=7.0):
    h = float(spec.get("height") or 260) / 96
    plt.rcParams.update({"font.family": _font(), "font.size": 7.5, "axes.edgecolor": GRID,
                         "axes.labelcolor": TEXT, "xtick.color": TEXT, "ytick.color": TEXT,
                         "svg.fonttype": "none"})
    fig, ax = plt.subplots(figsize=(width_in, h), dpi=96)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color("#c9ccd3")
    ax.tick_params(length=0)
    ax.grid(axis="y" if spec["type"] != "barres-h" else "x", color=GRID, linewidth=0.7)
    ax.set_axisbelow(True)
    return fig, ax


def _label_indices(spec, n):
    lab = (spec.get("labels") or "").strip().lower()
    if not lab or lab == "aucune":
        return set()
    if lab in ("toutes", "tous"):
        return set(range(n))
    if lab in ("extrêmes", "extremes"):
        return {0, n - 1}
    out = set()
    for x in lab.replace(";", ",").split(","):
        x = x.strip()
        if x.lstrip("-").isdigit():
            i = int(x)
            out.add(i if i >= 0 else n + i)
    return out


def draw(spec) -> "plt.Figure":
    kind = spec["type"]
    fmt = spec.get("format") or "0"
    fig, ax = _figure(spec)
    cats = spec["categories"]
    series = [s for s in spec["series"] if s["data"]]
    if kind in ("courbe", "ligne"):
        for k, s in enumerate(series):
            color = s.get("color") or PALETTE[k % len(PALETTE)]
            data = s["data"]
            n = len(data)
            x = list(range(n))
            est = spec.get("estimate") or 0
            solid = n - est
            ax.plot(x[:solid], data[:solid], color=color, linewidth=1.6, marker="o", markersize=3.6, zorder=3)
            if est:
                ax.plot(x[solid - 1:], data[solid - 1:], color=color, linewidth=1.4, linestyle=(0, (3, 3)), zorder=3)
                ax.plot(x[solid:], data[solid:], linestyle="none", marker="o", markersize=5, markerfacecolor="white",
                        markeredgecolor=color, zorder=4)
            for i in _label_indices(spec, n):
                if 0 <= i < n and data[i] is not None:
                    txt = fmt_number(data[i], fmt) + ("*" if i >= solid else "")
                    ax.annotate(txt, (i, data[i]), textcoords="offset points", xytext=(0, 6), ha="center",
                                fontsize=7.5, fontweight="bold", color="#191919")
        ax.set_xticks(range(len(cats)))
        ax.set_xticklabels(cats)
        ax.set_xlim(-0.6, max(len(cats), 1) - 0.4)
    elif kind == "barres":
        n = len(cats)
        k = max(len(series), 1)
        w = 0.72 / k
        for j, s in enumerate(series):
            color = s.get("color") or PALETTE[j % len(PALETTE)]
            xs = [i - 0.36 + w * (j + 0.5) for i in range(n)]
            vals = [v or 0 for v in s["data"][:n]]
            ax.bar(xs, vals, width=w * 0.92, color=color, label=s["label"], zorder=3)
            for i in _label_indices(spec, n):
                if 0 <= i < len(vals):
                    ax.annotate(fmt_number(vals[i], fmt), (xs[i], vals[i]), textcoords="offset points",
                                xytext=(0, 3), ha="center", fontsize=7, color="#191919")
        ax.set_xticks(range(n))
        ax.set_xticklabels(cats)
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, 1.12), ncol=k, frameon=False, fontsize=7.5,
                  handlelength=1, handleheight=1)
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: fmt_number(v, "0")))
    elif kind == "barres-h":
        s = series[0] if series else {"data": [], "label": ""}
        pairs = [(c, v) for c, v in zip(cats, s["data"]) if v is not None]
        pairs.sort(key=lambda p: p[1])
        hl = spec.get("highlight")
        ys = range(len(pairs))
        colors = [ORANGE if hl and c == hl else (s.get("color") or BLUE) for c, _ in pairs]
        ax.barh(list(ys), [v for _, v in pairs], color=colors, height=0.62, zorder=3)
        ax.set_yticks(list(ys))
        ax.set_yticklabels([c for c, _ in pairs])
        ax.invert_yaxis()  # la plus petite valeur en haut, comme un graphique en tornade
        ax.axvline(0, color="#c9ccd3", linewidth=0.8)
        for y, (_, v) in zip(ys, pairs):
            ax.annotate(fmt_number(v, fmt), (v, y), textcoords="offset points", xytext=(3 if v >= 0 else -3, 0),
                        ha="left" if v >= 0 else "right", va="center", fontsize=7, color="#191919")
        ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: fmt_number(v, "0")))
        ax.grid(axis="y", visible=False)
    if spec.get("axis") and kind != "barres-h":
        a = spec["axis"]
        ax.set_ylim(a[0], a[1])
        if len(a) > 2 and a[2] > 0:
            ticks, t = [], a[0]
            while t <= a[1] + 1e-9:
                ticks.append(t)
                t += a[2]
            ax.set_yticks(ticks)
    elif spec.get("axis") and kind == "barres-h":
        a = spec["axis"]
        ax.set_xlim(a[0], a[1])
    if kind in ("courbe", "ligne"):
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(
            lambda v, _: fmt_number(v, "0,0" if abs(v) < 10 else "0")))
    if spec.get("ref_line") and spec["ref_line"][0] is not None:
        y, lab = spec["ref_line"]
        ax.axhline(y, color="#555b66", linewidth=0.9, linestyle=(0, (4, 3)), zorder=2)
        if lab:
            ax.annotate(lab, (0, y), xycoords=("axes fraction", "data"), textcoords="offset points", xytext=(4, 3),
                        fontsize=7.5, color="#191919")
    groups = spec.get("groups") or []
    if groups and cats:
        per = len(cats) / len(groups)
        for g, name in enumerate(groups):
            ax.annotate(name, ((g + 0.5) * per - 0.5, 0), xycoords=("data", "axes fraction"),
                        textcoords="offset points", xytext=(0, -24), ha="center", fontsize=7.5, fontweight="bold",
                        color="#191919", annotation_clip=False)
            if g:
                ax.annotate("", xy=(g * per - 0.5, 0), xycoords=("data", "axes fraction"), xytext=(0, -28),
                            textcoords="offset points", annotation_clip=False,
                            arrowprops={"arrowstyle": "-", "color": GRID})
    fig.tight_layout(pad=0.4)
    if groups:
        fig.subplots_adjust(bottom=max(fig.subplotpars.bottom, 0.2))
    return fig


def svg(spec) -> str:
    fig = draw(spec)
    buf = io.StringIO()
    fig.savefig(buf, format="svg", transparent=True)
    plt.close(fig)
    s = buf.getvalue()
    return s[s.index("<svg"):]


def png(spec, dpi=200) -> bytes:
    fig = draw(spec)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi, facecolor="white")
    plt.close(fig)
    return buf.getvalue()
