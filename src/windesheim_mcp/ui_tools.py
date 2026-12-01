"""MCP Apps: UI-resources (ui://windesheim/*.html) en de tools die ze voeden. Getoond in T3 Code / Claude Desktop;
andere hosts krijgen gewoon de (gestructureerde) tekst."""
from __future__ import annotations

import asyncio
import base64
import datetime as dt
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import Context
from mcp.types import ToolAnnotations

from .ans import SessionExpired
from .brightspace.tools import _get_app, _with_auth_retry, mcp
from .server import _ans_client, _ans_reset, _dash_cache, _expired

UI_DIR = Path(__file__).parent / "ui"
MIME = "text/html;profile=mcp-app"
VAULT = Path(os.environ.get("WINDESHEIM_VAULT", Path.home() / "Documents/Windesheim")).expanduser()
COURSE_ID = int(os.environ.get("BRIGHTSPACE_COURSE_ID", "202642"))  # Basisconcepten ICT 1 (26/27)
APP_ONLY = {"ui": {"visibility": ["app"]}}
LEES = ToolAnnotations(readOnlyHint=True)


def _html(naam: str) -> str:
    t = (UI_DIR / f"{naam}.html").read_text(encoding="utf-8")
    return (t.replace("/*COMMON_CSS*/", (UI_DIR / "common.css").read_text(encoding="utf-8"))
             .replace("/*COMMON_JS*/", (UI_DIR / "common.js").read_text(encoding="utf-8")))


def _registreer_ui(naam: str, titel: str) -> None:
    def lees() -> str:
        return _html(naam)
    lees.__name__ = f"ui_{naam}"
    mcp.resource(f"ui://windesheim/{naam}.html", name=f"ui_{naam}", title=titel, mime_type=MIME,
                 meta={"ui": {"prefersBorder": True}})(lees)


for _n, _t in (("dashboard", "Datapunten"), ("login", "Inloggen"), ("inleveren", "Inleveren"), ("brightspace", "Brightspace")):
    _registreer_ui(_n, _t)


def _ui(naam: str) -> dict[str, Any]:
    return {"ui": {"resourceUri": f"ui://windesheim/{naam}.html"}}


# ------------------------------------------------------------------ dashboard

@mcp.tool(meta=_ui("dashboard"), annotations=LEES)
async def ans_dashboard(vers: bool = False) -> dict[str, Any]:
    """Overzicht van alle datapunten in Ans (deadlines, status, punten per rubric-criterium) als dashboard.
    In T3 verschijnt een interactief dashboard met tijdlijn; klik op een rij voor de rubric.
    Cache 5 min; vers=true haalt opnieuw op."""
    if not vers and _dash_cache.get("t", 0) > time.time() - 300:
        return _dash_cache["data"]
    try:
        c = await _ans_client()
        items = []
        for o in await c.assignments():
            d = dict(o.__dict__)
            if o.type == "Inleveropdracht" and o.vak:
                r = await c.result(o.id, details=False)
                d["resultaat"] = {"status": r.status, "punten": r.punten, "max": r.max, "percentage": r.percentage,
                                  "ingeleverd_op": r.ingeleverd_op,
                                  "criteria": [{"code": x.code, "titel": x.titel, "score": x.score, "max": x.max} for x in r.criteria]}
            items.append(d)
    except SessionExpired as e:
        await _ans_reset()
        return {"fout": _expired(e), "items": []}
    data = {"opgehaald": dt.datetime.now().isoformat(timespec="seconds"), "items": items}
    _dash_cache.update(t=time.time(), data=data)
    return data


@mcp.tool()
async def vault_sync() -> dict[str, Any]:
    """Zet deadlines, status, cijfers en rubric-feedback uit Ans in de datapunt.md-bestanden van de vault
    (draait _meta/scripts/ans_sync.py). Wijzigt bestanden in de vault."""
    script = VAULT / "_meta/scripts/ans_sync.py"
    if not script.exists():
        return {"ok": False, "samenvatting": f"Script ontbreekt: {script}"}
    await _ans_reset()  # één browser tegelijk op de sessie
    proc = await asyncio.create_subprocess_exec(sys.executable, "-I", str(script), cwd=str(VAULT),
                                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out, _ = await proc.communicate()
    tekst = out.decode(errors="replace")
    regels = [r for r in tekst.splitlines() if "bijgewerkt" in r]
    return {"ok": proc.returncode == 0, "samenvatting": f"{len(regels)} datapunten bijgewerkt" if proc.returncode == 0
            else "Sessie verlopen: log opnieuw in" if proc.returncode == 2 else "Mislukt", "uitvoer": tekst[-3000:]}


# ------------------------------------------------------------------ inleveren

@mcp.tool(meta=_ui("inleveren"), annotations=LEES)
async def ans_inleveren_scherm(assignment_id: int, file_path: str) -> dict[str, Any] | str:
    """Toon het inleverscherm voor een Ans-opdracht met een lokale PDF: voorbeeld van de pagina's, deadline,
    wat er al op Ans staat, en knoppen Uploaden / Definitief inleveren (de gebruiker klikt zelf).
    Gebruik dit in plaats van ans_upload/ans_inleveren wanneer de gebruiker wil inleveren."""
    pad = Path(file_path).expanduser()
    if not pad.is_file():
        return f"Bestand bestaat niet: {pad}"
    try:
        c = await _ans_client()
        opdracht = next((o for o in await c.assignments() if o.id == assignment_id), None)
        if not opdracht:
            return f"Opdracht {assignment_id} niet gevonden in Ans."
        r = await c.result(assignment_id, details=False)
    except SessionExpired as e:
        await _ans_reset()
        return _expired(e)
    paginas = 0
    try:
        info = subprocess.run(["pdfinfo", str(pad)], capture_output=True, text=True, timeout=20).stdout
        paginas = int(next((x.split()[-1] for x in info.splitlines() if x.startswith("Pages:")), "0"))
    except Exception:  # noqa: BLE001
        pass
    return {"opdracht": opdracht.__dict__, "status": r.status,
            "bestand": {"naam": pad.name, "pad": str(pad), "grootte": pad.stat().st_size, "paginas": paginas},
            "op_ans": [f for f in r.bestanden if f.get("naam") and f.get("naam") != "Downloaden"]}


@mcp.tool(meta=APP_ONLY, annotations=LEES)
async def pdf_preview(file_path: str, page: int = 1) -> dict[str, Any]:
    """(UI) PNG-voorbeeld van één PDF-pagina, base64."""
    pad = Path(file_path).expanduser()
    with tempfile.TemporaryDirectory() as tmp:
        uit = Path(tmp) / "p"
        proc = await asyncio.create_subprocess_exec("pdftoppm", "-f", str(page), "-l", str(page), "-scale-to-y", "500",
                                                    "-scale-to-x", "-1", "-png", "-singlefile", str(pad), str(uit))
        await proc.wait()
        png = uit.with_suffix(".png")
        return {"png": base64.b64encode(png.read_bytes()).decode() if png.exists() else ""}


# ------------------------------------------------------------------ brightspace

def _doelen() -> list[dict]:
    uit = []
    if not VAULT.is_dir():
        return uit
    for vak in sorted(p for p in VAULT.iterdir() if p.is_dir() and len(p.name) == 2 and p.name.isupper()):
        for dp in sorted(vak.glob("DP* – *"), key=lambda x: (len(x.name.split(" ")[0]), x.name)):
            uit.append({"label": f"{vak.name} · {dp.name} · opdracht", "pad": str(dp / "opdracht")})
        uit.append({"label": f"{vak.name} · bronnen (Brightspace)", "pad": str(vak / "_bronnen" / "brightspace")})
    return uit


@mcp.tool(meta=_ui("brightspace"), annotations=LEES)
async def bs_browser(ctx: Context, module_id: int | None = None, pad: list[dict] | None = None) -> dict[str, Any] | str:
    """Blader door de Brightspace-cursus (Basisconcepten ICT 1) en sla bestanden op in de juiste vault-map.
    In T3 verschijnt een verkenner; zonder module_id begin je bij de hoofdmodules."""
    app = _get_app(ctx)
    if not app.api:
        return "Niet ingelogd bij Brightspace. Roep login_start aan."

    async def _fetch():
        if module_id is not None:
            return await app.api.get_module_children(COURSE_ID, module_id)
        return await app.api.get_content_root(COURSE_ID)

    res = await _with_auth_retry(app, _fetch)
    if isinstance(res, str):
        return res
    return {"cursus": "Basisconcepten ICT 1 (26/27)", "course_id": COURSE_ID, "pad": pad or [],
            "items": [i.model_dump() for i in res if not i.is_hidden], "doelen": _doelen()}


# ------------------------------------------------------------------ annotaties

_LEES_TOOLS = {"status", "login_wait", "ans_assignments", "ans_result", "ans_results_overview",
               "bs_get_courses", "bs_get_assignments", "bs_get_calendar", "bs_get_course_content",
               "bs_get_assignment_attachments", "bs_get_grades", "bs_get_course_overview", "bs_audit_course"}
for _naam, _tool in mcp._tool_manager._tools.items():
    if _naam in _LEES_TOOLS:
        _tool.annotations = LEES
