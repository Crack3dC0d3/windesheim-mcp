"""Ans (ans.app) client. Alle verzoeken via Playwright's request-context (zelfde fingerprint als de login),
want Ans ziet losse httpx-verzoeken als 'elders ingelogd'. Parsers zijn pure functies (testbaar op fixtures).
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from .auth import STATE

BASE = "https://ans.app"
# 178 = Windesheim; 716245 = cursus BC1 (Basisconcepten ICT 1, 2026/27). Ander cohort: ANS_COURSE_ID zetten.
UNI = int(os.environ.get("ANS_UNIVERSITY_ID", "178"))
COURSE = int(os.environ.get("ANS_COURSE_ID", "716245"))
COURSE_PATH = f"/universities/{UNI}/courses/{COURSE}"
VAK = {
    "infrastructuur": "IN", "organisatieprocessen": "OP", "software": "SO", "gebruikersinteractie": "GI",
    "persoonlijk leiderschap": "SB", "hardware interfacing": "HI",
}
MAAND = {m: i + 1 for i, m in enumerate(["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"])}
MAAND.update({"mar": 3, "may": 5, "oct": 10})
TITEL_RE = re.compile(r"^(?:Zwolle\s*-\s*)?(?P<vak>[A-Za-z ]+?)\s*-\s*DP\s?(?P<dp>[\d.]+[a-z]?)\s*[-–]\s*(?P<titel>.+)$")
DATUM_RE = re.compile(r"(\d{1,2}) (\w{3}),? (\d{4}),? (\d{1,2}:\d{2})")


class SessionExpired(RuntimeError):
    pass


@dataclass
class Opdracht:
    id: int
    naam: str
    vak: str = ""
    dp: str = ""
    titel: str = ""
    type: str = ""
    status: str = ""
    start: str = ""
    deadline: str = ""


@dataclass
class Niveau:
    naam: str
    punten: str
    omschrijving: str
    gekozen: bool


@dataclass
class Criterium:
    code: str
    titel: str
    score: str
    max: str
    grading_path: str = ""
    niveaus: list[Niveau] = field(default_factory=list)
    feedback: list[str] = field(default_factory=list)


@dataclass
class Resultaat:
    opdracht_id: int
    status: str  # "beoordeeld" | "ingeleverd" | "open" | "onbekend"
    result_id: int | None = None
    titel: str = ""
    ingeleverd_op: str = ""
    punten: str = ""
    max: str = ""
    percentage: str = ""
    criteria: list[Criterium] = field(default_factory=list)
    feedback: list[str] = field(default_factory=list)
    bestanden: list[dict] = field(default_factory=list)

    def dict(self) -> dict:
        return asdict(self)


def _soup(html: str) -> BeautifulSoup:
    s = BeautifulSoup(html, "html.parser")
    for t in s(["script", "style", "svg"]):
        t.decompose()
    return s


def _lines(el: Tag) -> list[str]:
    return [x.strip() for x in el.get_text("\n").splitlines() if x.strip()]


def _datum(m: re.Match) -> str:
    d, mnd, j, t = m.groups()
    return f"{int(j):04d}-{MAAND.get(mnd.lower()[:3], 0):02d}-{int(d):02d} {t}"


def is_login_page(url: str, html: str = "") -> bool:
    return "/users/sign_in" in url or ("sign_in" in url and "Log in" in html)


# ---------------------------------------------------------------- parsers

def parse_assignments(html: str) -> list[Opdracht]:
    s = _soup(html)
    uit: list[Opdracht] = []
    for a in s.find_all("a", href=re.compile(rf"{COURSE_PATH}/assignments/(\d+)/go_to")):
        aid = int(re.search(r"/assignments/(\d+)/go_to", a["href"]).group(1))
        naam_regels = _lines(a)
        if not naam_regels:
            continue
        naam = naam_regels[0]
        blok = a
        for _ in range(6):  # klim naar de kaart die ook type/status/datum bevat
            if blok.parent is None or len(blok.parent.find_all("a", href=re.compile(r"/go_to"))) > 1:
                break
            blok = blok.parent
        regels = _lines(blok)
        regels = regels[regels.index(naam):] if naam in regels else regels
        o = Opdracht(id=aid, naam=naam)
        m = TITEL_RE.match(naam)
        if m and m.group("vak").strip().lower() in VAK:
            o.vak, o.dp, o.titel = VAK[m.group("vak").strip().lower()], m.group("dp"), m.group("titel").strip()
        for r in regels[1:]:
            if r in ("Inleveropdracht", "Digitale toets"):
                o.type = r
            elif r in ("Bezig", "Ingeleverd", "Beoordeeld", "Gepubliceerd", "Nagekeken", "Gepland"):
                o.status = r
            ds = list(DATUM_RE.finditer(r))
            if ds:
                o.start, o.deadline = _datum(ds[0]), _datum(ds[-1])
        uit.append(o)
    return uit


def parse_result(html: str, opdracht_id: int, url: str) -> Resultaat:
    s = _soup(html)
    m = re.search(r"/results/(\d+)", url)
    r = Resultaat(opdracht_id=opdracht_id, status="beoordeeld" if m else "onbekend", result_id=int(m.group(1)) if m else None)
    t = s.find("title")
    r.titel = t.get_text(strip=True).split("·", 1)[-1].strip() if t else ""
    main = s.find("main") or s
    L = _lines(main)
    for i, x in enumerate(L):
        if x == "Ingeleverd op" and i + 1 < len(L):
            r.ingeleverd_op = L[i + 1]
        if x == "Punten" and i + 2 < len(L):
            r.punten, r.max = L[i + 1], L[i + 2].lstrip("/ ").strip()
            if i + 3 < len(L) and L[i + 3].startswith("("):
                r.percentage = L[i + 3].strip("()")
        if x in ("Geen toetsinzage", "Toetsinzage is niet meer beschikbaar"):
            r.feedback.append(x)
    if r.result_id and not r.punten:
        r.status = "ingeleverd"  # wel ingeleverd, (nog) geen cijfer zichtbaar
    # criteria: links "1a", "1b" ... naar grading/view, gevolgd door titel en "x / y"
    for a in main.find_all("a", href=re.compile(r"/grading/view/\d+")):
        code = a.get_text(strip=True)
        if not re.fullmatch(r"\d+[a-z]?", code):
            continue
        blok = a.find_parent(["li", "tr", "div"])
        while blok is not None and len(_lines(blok)) < 4:
            blok = blok.find_parent(["li", "tr", "div"])
        regels = _lines(blok) if blok else []
        regels = regels[regels.index(code) + 1:] if code in regels else regels
        titel_delen, score, mx = [], "", ""
        for j, x in enumerate(regels):
            if x.startswith("/") and j > 0:
                score, mx = regels[j - 1], x.lstrip("/ ").strip()
                titel_delen = [y for y in regels[:j - 1] if y != "Omschrijving"]
                break
        if any(c.code == code for c in r.criteria):
            continue
        r.criteria.append(Criterium(code=code, titel=" ".join(titel_delen), score=score, max=mx,
                                    grading_path=a["href"].split("?")[0]))
    return r


def parse_grading(html: str) -> tuple[list[Niveau], list[str]]:
    """Niveaus van het beoordelingsschema (met gekozen niveau) + overige feedbackteksten van de docent."""
    s = _soup(html)
    niveaus: list[Niveau] = []
    rubric = s.select_one("[id^=criteria_submission_]")
    if rubric:
        for sc in rubric.select(":scope > .score"):
            titel = sc.select_one(".text-title")
            pts = sc.select(".text-title")
            body = sc.select_one("article")
            niveaus.append(Niveau(
                naam=titel.get_text(strip=True) if titel else "",
                punten=pts[-1].get_text(strip=True) if len(pts) > 1 else "",
                omschrijving=body.get_text(" ", strip=True) if body else "",
                gekozen="score--selected" in (sc.get("class") or []),
            ))
    feedback: list[str] = []
    for art in s.find_all("article", class_="redactor-content"):
        if rubric and rubric in art.parents:
            continue
        if art.find_parent(id=re.compile(r"^header_subquestion")) or art.find_parent("li"):
            continue  # vraagkop en leerdoelen, geen feedback
        tekst = art.get_text(" ", strip=True)
        if tekst and tekst not in feedback:
            feedback.append(tekst)
    for el in s.find_all(class_=re.compile(r"(^|-)(comment|feedback)s?($|-)", re.I)):
        tekst = el.get_text(" ", strip=True)
        if tekst and len(tekst) > 3 and tekst not in feedback and not (rubric and rubric in el.parents):
            feedback.append(tekst)
    return niveaus, feedback


def parse_files(html: str) -> list[dict]:
    s = _soup(html)
    uit = []
    main = s.find("main") or s
    for a in main.find_all("a", href=True):
        h = a["href"]
        naam = a.get_text(" ", strip=True)
        if re.search(r"rails/active_storage|/download|/files/\d+|blob", h) and naam:
            uit.append({"naam": naam, "url": urljoin(BASE, h)})
    if not uit:  # terugval: bestandsnamen zonder link
        L = _lines(main)
        for i, x in enumerate(L):
            if x.startswith("Geüpload op") and i > 0:
                uit.append({"naam": L[i - 1], "url": "", "geupload": x.replace("Geüpload op", "").strip()})
    return uit


# ---------------------------------------------------------------- client

class AnsClient:
    """Gebruik: async with AnsClient() as ans: await ans.assignments()"""

    def __init__(self) -> None:
        self._pw = self._browser = self.ctx = None

    async def __aenter__(self) -> AnsClient:
        from playwright.async_api import async_playwright
        if not STATE.exists():
            raise SessionExpired("Nog niet ingelogd.")
        self._pw = await async_playwright().start()
        self._browser = await self._pw.firefox.launch(headless=True)
        self.ctx = await self._browser.new_context(storage_state=str(STATE))
        return self

    async def __aexit__(self, *exc) -> None:
        try:
            if self.ctx:
                await self.ctx.storage_state(path=str(STATE))
                STATE.chmod(0o600)
        finally:
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()

    async def get(self, path: str) -> tuple[str, str]:
        r = await self.ctx.request.get(urljoin(BASE, path))
        html = await r.text()
        if is_login_page(r.url, html):
            raise SessionExpired("Ans-sessie verlopen of elders ingelogd. Roep login aan.")
        return r.url, html

    async def assignments(self) -> list[Opdracht]:
        _, html = await self.get(f"{COURSE_PATH}/assignments")
        return parse_assignments(html)

    async def result(self, opdracht_id: int, details: bool = True) -> Resultaat:
        url, html = await self.get(f"{COURSE_PATH}/assignments/{opdracht_id}/go_to")
        if "/uploads" in url:
            r = Resultaat(opdracht_id=opdracht_id, status="open")
            r.bestanden = [f for f in parse_files(html) if f.get("naam") != "Downloaden"]
            if r.bestanden:
                r.status = "ingeleverd"  # bestand staat op Ans, nog niet beoordeeld
            return r
        r = parse_result(html, opdracht_id, url)
        if details:
            for c in r.criteria:
                _, gh = await self.get(c.grading_path)
                c.niveaus, c.feedback = parse_grading(gh)
            if r.result_id:
                _, fh = await self.get(f"{COURSE_PATH}/assignments/{opdracht_id}/results/{r.result_id}/files")
                r.bestanden = parse_files(fh)
        return r

    async def download(self, url: str, doel: Path) -> Path:
        r = await self.ctx.request.get(url)
        if r.status != 200:
            raise RuntimeError(f"Download mislukt: HTTP {r.status}")
        doel.parent.mkdir(parents=True, exist_ok=True)
        if doel.exists():
            stam, ext, n = doel.stem, doel.suffix, 1
            while (doel.parent / f"{stam} ({n}){ext}").exists():
                n += 1
            doel = doel.parent / f"{stam} ({n}){ext}"
        doel.write_bytes(await r.body())
        return doel
