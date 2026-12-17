"""Render a SarReport to Markdown (Jinja2) or PDF (fpdf2), checklist 6.8.

fpdf2 is pure Python, so PDF export works on Windows without GTK. The PDF uses the DejaVu Sans font that
ships with matplotlib (full Unicode); if it is missing, text falls back to Latin-1 with a core font.
"""

from __future__ import annotations

import io
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from fincrime.reports.sar import SECTIONS, SarReport

TEMPLATES = Path(__file__).parent / "templates"
_env = Environment(
    loader=FileSystemLoader(TEMPLATES),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
    autoescape=False,  # Markdown output, not HTML
)


def to_markdown(r: SarReport) -> str:
    text = _env.get_template("sar_report.md.j2").render(r=r)
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text


def shap_chart_png(r: SarReport) -> bytes | None:
    """Horizontal bar chart of the case's SHAP contributions (red raises risk, blue lowers it)."""
    if not r.risk or not r.risk.shap_factors:
        return None
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fs = list(reversed(r.risk.shap_factors))
    fig, ax = plt.subplots(figsize=(7, 0.45 * len(fs) + 1.1))
    ax.barh(
        [f"{f.feature} = {f.value:,.2f}" for f in fs],
        [f.shap for f in fs],
        color=["#c0392b" if f.shap > 0 else "#2e6da4" for f in fs],
    )
    ax.axvline(0, color="#555", lw=0.8)
    ax.set_xlabel("SHAP contribution (log-odds)")
    ax.set_title(f"Why the score is {r.risk.score:.1f} ({r.risk.tier})", fontsize=10)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    return buf.getvalue()


def _font_path() -> Path | None:
    try:
        import matplotlib

        p = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        return p if (p / "DejaVuSans.ttf").exists() else None
    except Exception:  # pragma: no cover
        return None


def to_pdf(r: SarReport) -> bytes:
    from fpdf import FPDF, XPos, YPos
    from fpdf.fonts import FontFace

    fonts = _font_path()
    unicode_ok = fonts is not None

    def t(s: object) -> str:
        s = str(s)
        return s if unicode_ok else s.encode("latin-1", "replace").decode("latin-1")

    class PDF(FPDF):
        def header(self) -> None:
            self.set_font(family, "B", 7)
            self.set_text_color(160, 0, 0)
            self.multi_cell(0, 3.5, t(r.banner), align="C", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            self.set_text_color(0, 0, 0)
            self.ln(2)

        def footer(self) -> None:
            self.set_y(-12)
            self.set_font(family, "", 7)
            self.set_text_color(110, 110, 110)
            self.cell(0, 5, t(f"{r.report_id} | page {self.page_no()}/{{nb}}"), align="C")

    pdf = PDF(format="A4")
    if unicode_ok:
        pdf.add_font("DejaVu", "", str(fonts / "DejaVuSans.ttf"))
        pdf.add_font("DejaVu", "B", str(fonts / "DejaVuSans-Bold.ttf"))
        pdf.add_font("DejaVu", "I", str(fonts / "DejaVuSans-Oblique.ttf"))
        family = "DejaVu"
    else:
        family = "Helvetica"
    pdf.set_auto_page_break(True, margin=15)
    pdf.set_margins(14, 12, 14)
    pdf.add_page()
    w = pdf.epw

    def h1(text: str) -> None:
        pdf.set_font(family, "B", 15)
        pdf.multi_cell(w, 8, t(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(1)

    def h2(text: str) -> None:
        pdf.ln(2)
        pdf.set_font(family, "B", 11.5)
        pdf.set_text_color(30, 60, 110)
        pdf.multi_cell(w, 6.5, t(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_text_color(0, 0, 0)
        pdf.ln(0.5)

    def para(text: str, size: float = 9, style: str = "") -> None:
        pdf.set_font(family, style, size)
        pdf.multi_cell(w, 4.6, t(text), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(0.8)

    def table(
        headers: list[str], rows: list[list[object]], widths: tuple[float, ...], size: float = 7.5
    ) -> None:
        pdf.set_font(family, "", size)
        with pdf.table(
            col_widths=widths,
            text_align="LEFT",
            line_height=size * 0.5,
            headings_style=FontFace(emphasis="BOLD", fill_color=(225, 232, 242)),
            first_row_as_headings=True,
        ) as tbl:
            tbl.row([t(h) for h in headers])
            for row in rows:
                tbl.row([t(c) for c in row])
        pdf.ln(1.5)

    h1(f"Suspicious Activity Report{' (DRAFT)' if r.is_draft else ''}: {r.case_id}")
    risk = (
        f"{r.risk.tier.upper()} ({r.risk.score:.1f} / 100), model {r.risk.model_version}"
        if r.risk
        else "not scored"
    )
    header_rows = [
        ["Report id", r.report_id],
        ["Generated", f"{r.generated_at:%Y-%m-%d %H:%M} UTC for {r.generated_for}"],
        ["Case status", r.status],
        ["Recommendation", r.recommendation_text],
        ["Risk", risk],
        ["Typologies", ", ".join(r.typologies) or "none identified"],
    ]
    if r.human_decision:
        hd = r.human_decision
        header_rows.append(
            ["Human decision", f"{hd['decision']} by {hd['user_id']} ({hd.get('reason') or '-'})"]
        )
    table(["Field", "Value"], header_rows, (1, 4), size=8.5)
    if r.summary:
        h2("Summary")
        para(r.summary)

    h2("1. Subjects")
    table(
        ["Customer", "Name", "Type", "Segment", "Occupation", "Risk", "PEP", "Accounts"],
        [
            [
                s.customer_id,
                s.name,
                s.customer_type,
                s.segment,
                s.occupation,
                s.risk_rating,
                "yes" if s.is_pep else "no",
                ", ".join(s.accounts),
            ]
            for s in r.subjects
        ],
        (2.2, 2.6, 1.6, 1.6, 2.4, 1.2, 0.9, 2.5),
    )
    h2("2. Alerts")
    table(
        ["Alert", "Rule", "Triggered", "Severity", "Txns"],
        [
            [a["alert_id"], a["rule_id"], a["triggered_at"], a["severity"], a["transactions"]]
            for a in r.alerts
        ],
        (2, 3.2, 2.4, 1.4, 1),
    )

    h2("3. Narrative (5W+H)")
    for k in SECTIONS:
        pdf.set_font(family, "B", 9)
        pdf.multi_cell(w, 4.6, t(k.upper()), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        para(r.narrative.get(k, ""))

    h2("4. Risk score and explanation")
    if r.risk:
        line = f"Score {r.risk.score:.1f} / 100, tier {r.risk.tier}, model {r.risk.model_version}"
        if r.risk.scored_account_id:
            line += f"; highest-risk account-month {r.risk.scored_account_id} in {r.risk.scored_month}"
        para(line + ".")
        if r.risk.override:
            para(f"Policy override: {r.risk.override}.", style="B")
        png = shap_chart_png(r)
        if png:
            pdf.image(io.BytesIO(png), w=min(w, 150))
            pdf.ln(1)
            table(
                ["Factor", "Value", "SHAP", "Effect"],
                [
                    [
                        f"{f.description} ({f.feature})",
                        f"{f.value:,.2f}",
                        f"{f.shap:+.3f}",
                        "raises risk" if f.shap > 0 else "lowers risk",
                    ]
                    for f in r.risk.shap_factors
                ],
                (5, 1.4, 1.1, 1.4),
            )
        else:
            for f in r.risk.top_factors:
                para(f"- {f}")
    else:
        para("Not scored.")

    h2("5. Deterministic findings")
    for title, key in [
        ("Rule hits", "rule_hits"),
        ("Screening hits", "screening_hits"),
        ("Network", "network"),
        ("KYC gaps", "kyc_gaps"),
    ]:
        vals = r.deterministic.get(key) or []
        para(f"{title}: " + ("none" if not vals else ""), style="B")
        for v in vals:
            para(f"- {v}", size=8)

    h2("6. Evidence")
    table(
        ["#", "Reference", "Type", "Details", "Note", "Source"],
        [[i, e.ref, e.kind, e.details, e.note, e.source] for i, e in enumerate(r.evidence, 1)],
        (0.5, 2.2, 1.4, 5, 3, 1.9),
        size=6.8,
    )
    h2("7. Citations")
    if r.citations:
        for i, c in enumerate(r.citations, 1):
            sec = f', section "{c.section}"' if c.section else ""
            meta = f"{c.doc_type}, version {c.version}, effective {c.effective_date}"
            para(f"{i}. {c.ref}: {c.title}{sec} ({meta})", size=8.5)
    else:
        para("No policy or regulation passages cited.")

    h2("8. Validation and provenance")
    if r.validation:
        v = r.validation
        para("Validation: " + ("passed" if v["passed"] else "FAILED"))
        for i in v.get("issues", []):
            para(f"- issue: {i}", size=8)
        for x in v.get("warnings", []):
            para(f"- warning: {x}", size=8)
    else:
        para("Validation: not run")
    for name, a in r.provenance.get("agents", {}).items():
        para(
            f"{name}: model {a['model']}, prompt {a['prompt_version']}, confidence {a['confidence']}", size=8
        )
    para(f"Risk model: {r.provenance.get('risk_model')}; report format {r.format_version}", size=8)
    return bytes(pdf.output())


def write(r: SarReport, out_dir: Path, formats: tuple[str, ...] = ("md", "pdf")) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    if "md" in formats:
        p = out_dir / f"{r.case_id}_report.md"
        p.write_text(to_markdown(r), encoding="utf-8")
        paths.append(p)
    if "pdf" in formats:
        p = out_dir / f"{r.case_id}_report.pdf"
        p.write_bytes(to_pdf(r))
        paths.append(p)
    if "json" in formats:
        p = out_dir / f"{r.case_id}_report.json"
        p.write_text(r.model_dump_json(indent=2), encoding="utf-8")
        paths.append(p)
    return paths
