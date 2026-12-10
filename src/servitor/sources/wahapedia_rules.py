"""Wahapedia rules pages adapter (personal use only; keep snapshots out of git).

The CSV export has no core rules text, so this module reads the HTML rule pages
(``config.WAHAPEDIA_RULES_PAGES``). Wahapedia keeps them in line with errata and shows
the official FAQ next to each rule, which the official PDF doesn't.

Page structure this parser relies on (inside ``#wahMainContent``):
  * a numbered rule starts at an element holding a ``span.h_number`` ("03.03"):
    an ``h2``/``h3`` heading, an action card (``.str11HeadBlock``, e.g. NORMAL MOVE) or a
    core ability box (``.abName``, sometimes with two numbers: "LEADER 24.22 / SUPPORT 24.34");
    chapter headings carry ``div.h_number_red``/``h_number_red2`` ("07") instead;
    unnumbered plain ``h3`` headings ("Rotating a Model") are sub-headings of a numbered
    rule above; on unnumbered pages (missions) each ``h3`` with an id is its own entry;
  * mission cards (``.cgCardCA7``: ``.ca7Name``, ``.ca7Type``) are entries whose kind is the
    card type; scoring lines are ``.caPmScore`` (condition + ``.caPmVP``, flagged ``.caPmPlus``
    / ``.caPmOr``, ``.caPmCumul`` = CUMULATIVE / FIXED / TACTICAL), and the force disposition
    chart (``.caFdRow``) pairs player/opponent icons with a primary mission;
  * the interactive Mission Generator section is skipped, but its script holds the
    tournament terrain layouts (``WEC_Layouts`` / ``CA7_Layouts``: disposition pair ->
    A/B/C images), which
    become ``layout`` entries;
  * ``.faqErrataSpoiler`` blocks (or bare ``div.faq`` lists) hold FAQ (``tr.faq_Q_line`` + answer row) and errata
    (``.errata_H`` + ``.errata``) for the rule they follow;
  * illustrations are ``.img-opa`` blocks: an ``img``, a ``.h_img11`` caption, and an
    explanation in the following ``.Corner36`` box;
  * ``.tooltip_templates`` repeat rules from other pages and are skipped.

Faction front pages (``factions/<slug>/``, ``faction=True``) use the same parser with:
  * section headings (``h2.outline_header``): "Army Rules", "FAQ", and one per detachment;
    Crusade Rules (narrative play) are skipped; a detachment heading carries its cost (``.dpPts``: "3DP", force disposition icons) and
    is preceded by its unique tag (``.H2Unique``: "UNIQUE: DYNASTY");
  * inside a detachment, its sub-headings (Detachment Rule / Enhancements / Stratagems and
    the rule's name) stay in the detachment entry, while each enhancement
    (``ul.EnhancementsPts``: name + points) and stratagem (``.str11Wrap`` with ``.str11CP``)
    is an entry of its own; every entry records its ``section`` (the detachment);
  * a "Detachments" overview entry lists every detachment's cost, force dispositions and
    unique tag (built from the detachment headings: the page's filter menu misses some and
    spells others differently); keywords, legendary proxies, the filter menu and Boarding
    Actions detachments are skipped.

Usage:
    folder = fetch_rules()                 # data/snapshots/wahapedia_rules/<date>/
    import_rules(conn, folder)             # fills rules, rule_faqs, rule_errata, rule_images
    folder = fetch_factions(conn)          # data/snapshots/wahapedia_factions/<date>/
    import_factions(conn, folder)
"""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from .. import config, db, history
from .wahapedia import USER_AGENT

SOURCE = "wahapedia"
SNAPSHOT_NAME = "wahapedia_rules"
FACTIONS_SNAPSHOT_NAME = "wahapedia_factions"
FACTIONS_URL = config.WAHAPEDIA_BASE_URL + "factions/"
SITE = "https://wahapedia.ru"

_SKIP_CLASSES = {"tooltip_templates", "contentsWrap", "page_breaker_ads", "ShowFluff",
                 "tooltipSelectionWarning"}
_BLOCKS = {"div", "p", "ul", "ol", "li", "table", "tr", "h1", "h2", "h3", "h4", "h5"}
_NUMBER = re.compile(r"^\d{2}(\.\d{2})*$")
_NUMBER_CLASS = re.compile(r"^h_number")  # h_number, h_number_red, h_number_red2
_MAJOR_HEADINGS = {"outline_header", "super_header"}
_SKIP_SECTIONS = {"Mission-Generator", "Keywords"}  # tools / lists, no rules text
_FACTION_SKIP_CLASSES = {"sLegendary", "sShowBoardingActions", "H2Unique", "itc", "author",
                         "FiltersMultiOuter"}
_FACTION_SKIP_SECTIONS = {"Crusade Rules"}  # narrative play; Boarding Actions skipped by class
_SECTION_HEADINGS = {"outline_header", "outline_header_book"}
_CARD_KINDS = {  # .ca7Type text -> rules.kind
    "primary mission": "primary_mission",
    "secondary mission": "secondary_mission",
    "deployment card": "deployment",
    "twist": "twist",
    "force disposition cards": "force_disposition",
}
_LAYOUTS = re.compile(r"var (?:WEC|CA7)_Layouts\s*=\s*(\{.*?\});", re.S)


@dataclass
class Rule:
    page: str
    number: str | None
    aliases: list[str]
    kind: str
    title: str
    anchor: str | None
    section: str | None = None  # faction pages: "Army Rules", "FAQ" or the detachment
    meta: dict[str, str] = field(default_factory=dict)  # detachments: cost, dispositions, unique
    parts: list[str] = field(default_factory=list)
    faqs: list[tuple[str, str]] = field(default_factory=list)
    errata: list[tuple[str, str]] = field(default_factory=list)
    images: list[dict[str, str]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return _tidy("".join(self.parts))

    @property
    def parent_number(self) -> str | None:
        if not self.number or "." not in self.number:
            return None
        return self.number.rsplit(".", 1)[0]


def _tidy(text: str) -> str:
    text = text.replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    while out and (not out[-1] or out[-1].isdigit()):  # e.g. the next step's number "11"
        out.pop()
    text = "\n".join(out).strip()
    return re.sub(r"\( ", "(", re.sub(r" ([.,;:?!)])", r"\1", text))


def _inline(tag: Tag) -> str:
    return _tidy(tag.get_text(" ")).replace("\n", " ")


def _classes(tag: Tag) -> set[str]:
    return set(tag.get("class") or [])


def _numbers(tag: Tag) -> list[str]:
    """Rule numbers carried directly by an anchor element."""
    nums = [n.get_text(strip=True) for n in tag.find_all(class_=_NUMBER_CLASS)]
    return [n for n in nums if _NUMBER.match(n)]


def _disposition(key: str) -> str:
    """'PurgeTheFoe' -> 'Purge the Foe'."""
    words = re.findall(r"[A-Z][a-z]*", key)
    return " ".join(w.lower() if i and w in ("The", "And") else w for i, w in enumerate(words))


def _same_detachment(errata_title: str, section: str | None) -> bool:
    """False when an erratum names a detachment ("X Detachment, ...") clearly other than
    ``section``; typos and apostrophes in errata titles ("Dreadtalons") still match."""
    m = re.match(r"(.+?) Detachment(?:,| -|$)", errata_title)  # not "X Detachment Rule"
    if not m or not section:
        return True
    key = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    return difflib.SequenceMatcher(None, key(m.group(1)), key(section)).ratio() >= 0.8


def _title(tag: Tag) -> str:
    tag = BeautifulSoup(str(tag), "html.parser")
    for n in tag.find_all(class_=_NUMBER_CLASS):
        n.replace_with(" / ")
    return re.sub(r"(\s*/\s*)+", " / ", _inline(tag)).strip(" /")


class _PageParser:
    def __init__(self, page: str, faction: bool = False):
        self.page = page
        self.faction = faction
        self.section: str | None = None
        self.detachment: Rule | None = None  # current detachment entry (faction pages)
        self.skip_section = False  # inside a _FACTION_SKIP_SECTIONS section
        self.rules: list[Rule] = []
        self.current: Rule | None = None
        self.skip: set[int] = set()  # id() of tags consumed elsewhere (image explanations)
        self.last_anchor: str | None = None  # core abilities and cards have no anchor
        self.skipping = False  # inside a _SKIP_SECTIONS section

    def anchor_kind(self, tag: Tag) -> str | None:
        """Return the rule kind if ``tag`` starts a new rule, else None."""
        cls = _classes(tag)
        if "str11HeadBlock" in cls:
            wrap = tag.find_parent(class_="str11Wrap")
            return "stratagem" if wrap and wrap.find(class_="str11CP") else "action"
        if "abName" in cls:
            return "ability"
        if tag.name in ("h2", "h3") and (tag.get("id") or _numbers(tag)):
            if (tag.name == "h3" and not _numbers(tag) and not cls & _MAJOR_HEADINGS
                    and self.current is not None and self.current.number):
                return None  # sub-heading inside the current numbered rule
            return "heading"
        return None

    def emit(self, text: str) -> None:
        if self.current is not None:
            self.current.parts.append(text)

    def start(self, tag: Tag, kind: str) -> None:
        nums = _numbers(tag)
        if self.faction and kind == "heading" and self.section == "Army Rules":
            kind = "army_rule"
        self.new_rule(
            number=nums[0] if nums else None,
            aliases=nums[1:],
            kind=kind,
            title=_title(tag),
            anchor=tag.get("id") or self.last_anchor,
        )

    def new_rule(self, **fields) -> Rule:
        self.current = Rule(page=self.page, section=self.section, **fields)
        self.rules.append(self.current)
        return self.current

    def section_heading(self, tag: Tag) -> None:
        """Faction page section: Army Rules, FAQ, or a detachment (with its DP cost)."""
        head = BeautifulSoup(str(tag), "html.parser")
        dp = head.find(class_="dpPts")
        fds = [i.get("title", "").split(":")[-1].strip() for i in head.select(".dpPts img")]
        cost = dp.get_text(strip=True) if dp else ""
        if dp:
            dp.decompose()
        self.section = _inline(head)
        if self.section in _FACTION_SKIP_SECTIONS:
            self.skip_section = True
            self.detachment = self.current = None
            return
        if not dp:
            self.detachment = None
            self.new_rule(number=None, aliases=[], kind="heading", title=self.section,
                          anchor=tag.get("id"))
            return
        self.detachment = self.new_rule(number=None, aliases=[], kind="detachment",
                                        title=self.section, anchor=tag.get("id"))
        unique = tag.find_previous_sibling(class_="H2Unique")
        meta = self.detachment.meta
        if unique is not None:
            meta["unique"] = _inline(unique).split(":", 1)[-1].strip()
            self.emit(f"UNIQUE: {meta['unique']}\n")
        if cost:
            meta["cost"] = cost
            self.emit(f"Cost: {cost}\n")
        if fds:
            meta["dispositions"] = ", ".join(fds)
            self.emit(f"Force dispositions: {meta['dispositions']}\n")

    def enhancement(self, tag: Tag) -> None:
        """``ul.EnhancementsPts``: "<name> <points>"; the description follows it."""
        spans = tag.find("li").find_all("span", recursive=False) if tag.find("li") else []
        if not spans:
            return
        self.new_rule(number=None, aliases=[], kind="enhancement", title=_inline(spans[0]),
                      anchor=self.last_anchor)
        if len(spans) > 1:
            self.emit(f"Cost: {_inline(spans[1])}\n")

    def faq_errata(self, tag: Tag) -> None:
        if self.current is None:
            return
        for q_line in tag.find_all("tr", class_="faq_Q_line"):
            q_cells = q_line.find_all("td")
            a_line = q_line.find_next_sibling("tr")
            a_cells = a_line.find_all("td") if a_line else []
            if len(q_cells) > 1 and len(a_cells) > 1:
                self.current.faqs.append((_inline(q_cells[1]), _tidy(a_cells[1].get_text(" "))))
        for head in tag.find_all(class_="errata_H"):
            title = _inline(head)
            if not _same_detachment(title, self.current.section):
                continue  # Wahapedia shows another faction's erratum under a same-named entry
            body = head.find_next_sibling(class_="errata")
            self.current.errata.append((title, _tidy(body.get_text(" ")) if body else ""))

    def image(self, tag: Tag) -> None:
        img = tag.find("img")
        if self.current is None or img is None or not img.get("src"):
            return
        caption = tag.find(class_="h_img11")
        if caption is None and tag.parent is not None:
            # Legend style (deployment card key): the label is the text next to the image.
            label = _inline(tag.parent)
            caption_text = label if len(label) < 80 else ""
        else:
            caption_text = _inline(caption) if caption else ""
        explain = tag.find_next_sibling(class_="Corner36")
        if explain is not None:
            self.skip.add(id(explain))
        self.current.images.append({
            "url": urljoin(SITE, img["src"]),
            "caption": caption_text,
            "description": _tidy(explain.get_text(" ")) if explain else "",
        })

    def card(self, tag: Tag) -> None:
        """A mission card: one entry, kind from its type, text from its body."""
        name = tag.find(class_="ca7Name")
        type_tag = tag.find(class_="ca7TypeSolo") or tag.find(class_="ca7Type")
        card_type = _inline(type_tag).lower() if type_tag else ""
        self.current = Rule(
            page=self.page,
            number=None,
            aliases=[],
            kind=_CARD_KINDS.get(card_type, "card"),
            title=_inline(name) if name else "?",
            anchor=self.last_anchor,
        )
        self.rules.append(self.current)
        if tag.find(class_="ca7Fixed"):
            self.emit("Can be selected as a Fixed Mission.\n")
        for child in tag.children:
            if isinstance(child, Tag) and "ca7Head" in _classes(child):
                continue
            self.walk(child)
        for img in tag.select(".ca7Pic img[src]"):
            self.current.images.append({"url": urljoin(SITE, img["src"]),
                                        "caption": self.current.title, "description": ""})

    def score(self, tag: Tag) -> None:
        """One scoring line: '- [+ / OR] condition -> 3VP (CUMULATIVE)'."""
        prefix, cond, vps = "", [], []
        for part in tag.find_all(recursive=False):
            cls = _classes(part)
            if "caPmPlus" in cls:
                prefix = "+ "
            elif "caPmOr" in cls:
                prefix = "OR "
            elif cls & {"caPmVP", "caPmVPCol", "caPmVPPair"}:
                for col in part.find_all(class_="caPmVPCol") or [part]:
                    vp = col if "caPmVP" in _classes(col) else col.find(class_="caPmVP")
                    note = col.find(class_="caPmCumul")
                    vps.append(_inline(vp) + (f" ({_inline(note)})" if note else ""))
            else:
                cond.append(_inline(part))
        self.emit(f"\n- {prefix}{' '.join(cond)} -> {' / '.join(vps)}\n")

    def disposition_chart(self, tag: Tag) -> None:
        """Force disposition card: opponent's disposition -> your primary mission."""
        for row in tag.find_all(class_="caFdRow"):
            icons = [i.get("title", "").split(":")[-1].strip()
                     for i in row.select(".caFdIcons > div")]
            mission = row.find(class_="caFdMissionName")
            if len(icons) == 2 and mission:
                self.emit(f"\n- {icons[0]} vs opponent {icons[1]}: {_inline(mission)}\n")

    def card_dispositions(self, tag: Tag) -> None:
        """Footer of a primary mission card: which disposition pair gives this mission."""
        player = tag.select_one(".ca7FdPlayer [data-fd]")
        opp = tag.select_one(".ca7FdOpp [data-fd]")
        if player and opp:
            self.emit(f"\nForce dispositions: yours {_disposition(player['data-fd'])}, "
                      f"opponent's {_disposition(opp['data-fd'])}.\n")

    def walk(self, node) -> None:
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            self.emit(str(node))
            return
        if not isinstance(node, Tag) or id(node) in self.skip:
            return
        cls = _classes(node)
        if node.name in ("script", "style", "noscript") or cls & _SKIP_CLASSES:
            return
        if self.skipping:
            # A skipped section ends at the next major heading (a sibling: no need to recurse).
            if node.name in ("h2", "h3") and (cls & _MAJOR_HEADINGS or node.name == "h2"):
                self.skipping = False
            else:
                return
        if node.get("id") in _SKIP_SECTIONS:
            self.skipping = True
            return
        if self.faction:
            if self.skip_section:
                if node.name == "h2" and cls & _SECTION_HEADINGS:
                    self.skip_section = False
                else:
                    if node.name not in ("h2", "h3"):
                        for child in node.children:  # the next section heading may be nested
                            self.walk(child)
                    return
            if cls & _FACTION_SKIP_CLASSES:
                return
            if node.name == "h2" and cls & _SECTION_HEADINGS:
                self.section_heading(node)
                return
            if self.detachment is not None and node.name in ("h2", "h3"):
                # "Detachment Rule" / "Enhancements" / "Stratagems" / the rule's name.
                self.current = self.detachment
                if node.name == "h3":
                    self.emit(f"\n{_inline(node)}\n")
                return
            if node.name == "ul" and "EnhancementsPts" in cls:
                self.enhancement(node)
                return
        if "cgCardCA7" in cls:
            self.card(node)
            return
        if "caPmScore" in cls:
            self.score(node)
            return
        if "caFdChart" in cls:
            self.disposition_chart(node)
            return
        if "ca7Fd" in cls:
            self.card_dispositions(node)
            return
        kind = self.anchor_kind(node)
        if kind:
            self.start(node, kind)
            return
        if "faqErrataSpoiler" in cls or "faq" in cls:
            self.faq_errata(node)
            return
        if "img-opa" in cls:
            self.image(node)
            return
        if node.name == "a" and node.get("name"):
            self.last_anchor = node["name"]
        if node.name == "br":
            self.emit("\n")
            return
        if node.name in ("td", "th") and node.find_previous_sibling(["td", "th"]):
            self.emit(" | ")
        block = node.name in _BLOCKS
        if block:
            self.emit("\n")
        if node.name == "li":
            self.emit("- ")
        for child in node.children:
            self.walk(child)
        if block:
            self.emit("\n")


def parse_page(html: str, page: str, faction: bool = False) -> tuple[list[Rule], str | None]:
    """Split one rules page into rules. Returns (rules, page version or None)."""
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find(id="wahMainContent") or soup.body or soup
    if faction and soup.body is not None:
        # Faction pages' markup is unbalanced: html.parser closes #wahMainContent early and
        # later detachments end up as siblings, so walk the whole body.
        main = soup.body

    # The "Books" table gives the rulebook's last update; drop it from the rules text.
    version = None
    books = main.find(id="Books")
    if books is not None:
        table = books.find_next("table")
        if table is not None:
            # "Last update" is each row's last cell (a link on some rows, plain text on others).
            version = _latest_date(tr.find_all("td")[-1].get_text(strip=True)
                                   for tr in table.find_all("tr") if tr.find_all("td"))
            table.decompose()
        books.decompose()

    parser = _PageParser(page, faction)
    parser.walk(main)
    # Unnumbered headings with nothing under them are navigation only (e.g. "BASIC RULES").
    rules = [r for r in parser.rules if r.number or r.text or r.faqs or r.errata or r.images]
    overview = _detachments_overview(rules, page)
    return ([overview] if overview else []) + rules + _layouts(html, page), version


def _detachments_overview(rules: list[Rule], page: str) -> Rule | None:
    """One line per detachment: cost, force dispositions, unique tag."""
    lines = []
    for r in rules:
        if r.kind != "detachment":
            continue
        m = r.meta
        lines.append(
            f"- {r.title}: {m.get('cost', '?')}"
            + (f"; force dispositions: {m['dispositions']}" if m.get("dispositions") else "")
            + (f"; unique: {m['unique']}" if m.get("unique") else "")
        )
    if not lines:
        return None
    return Rule(
        page=page, number=None, aliases=[], kind="detachments_overview", title="Detachments",
        anchor="Army-Rules", section="Detachments",
        parts=["Detachment points (DP) cost, force dispositions and unique keyword "
               "(only one detachment per unique keyword):\n" + "\n".join(lines)],
    )


def _latest_date(texts) -> str | None:
    """Most recent 'October 2026'-style date (faction pages list one per book)."""
    dated = []
    for t in texts:
        try:
            dated.append((datetime.strptime(t, "%B %Y"), t))
        except ValueError:
            continue
    return max(dated)[1] if dated else None


def _layouts(html: str, page: str) -> list[Rule]:
    """Terrain layouts from the Mission Generator script, one entry per image."""
    m = _LAYOUTS.search(html)
    if not m:
        return []
    out = []
    for pair, letters in sorted(json.loads(m.group(1)).items()):
        a, b = (_disposition(k) for k in pair.split("|"))
        for letter, src in sorted(letters.items()):
            out.append(Rule(
                page=page, number=None, aliases=[], kind="layout",
                title=f"{a} vs {b}: Layout {letter}",
                anchor="Mission-Generator",
                parts=[f"Recommended terrain layout {letter} when the two players' force "
                       f"dispositions are {a} and {b}. The image shows deployment zones, "
                       f"objectives and terrain (dense/light) with measurements."],
                images=[{"url": urljoin(SITE, src), "caption": f"Layout {letter}",
                         "description": f"{a} vs {b}"}],
            ))
    return out


def page_url(page: str, anchor: str | None = None, base_url: str | None = None) -> str:
    url = f"{base_url or config.WAHAPEDIA_RULES_URL}{page}/"
    return f"{url}#{anchor}" if anchor else url


def _download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def fetch_rules(
    dest_root: Path | None = None,
    pages: list[str] | None = None,
    images: bool = True,
    delay_s: float = 1.0,
) -> Path:
    """Download the rules pages (and their illustrations) into a dated folder."""
    dest = (dest_root or config.SNAPSHOT_DIR / SNAPSHOT_NAME) / date.today().isoformat()
    dest.mkdir(parents=True, exist_ok=True)
    for page in pages or config.WAHAPEDIA_RULES_PAGES:
        data = _download(page_url(page))
        (dest / f"{page}.html").write_bytes(data)
        print(f"  got  {page}.html ({len(data):,} bytes)")
        time.sleep(delay_s)  # be polite to a volunteer-run site
        if not images:
            continue
        rules, _ = parse_page(data.decode("utf-8", errors="replace"), page)
        for img in (i for r in rules for i in r.images):
            target = dest / "img" / Path(img["url"]).name
            if target.exists():
                continue
            target.parent.mkdir(exist_ok=True)
            try:
                target.write_bytes(_download(img["url"]))
            except urllib.error.HTTPError as e:
                print(f"  skip {img['url']} ({e.code})")
                continue
            time.sleep(delay_s)
    return dest


def fetch_factions(
    conn: sqlite3.Connection,
    dest_root: Path | None = None,
    delay_s: float = 1.0,
) -> Path:
    """Download each faction's front page (links from the imported ``wh_factions`` table)."""
    if not db.has_table(conn, "wh_factions"):
        raise LookupError("Table wh_factions not found. Run `servitor fetch --import` first.")
    dest = (dest_root or config.SNAPSHOT_DIR / FACTIONS_SNAPSHOT_NAME) / date.today().isoformat()
    dest.mkdir(parents=True, exist_ok=True)
    for (link,) in conn.execute("SELECT link FROM wh_factions WHERE link <> '' ORDER BY link"):
        slug = link.rstrip("/").rsplit("/", 1)[-1]
        try:
            data = _download(f"{FACTIONS_URL}{slug}/")
        except urllib.error.HTTPError as e:
            print(f"  skip {slug} ({e.code})")
            continue
        (dest / f"{slug}.html").write_bytes(data)
        print(f"  got  {slug}.html ({len(data):,} bytes)")
        time.sleep(delay_s)  # be polite to a volunteer-run site
    return dest


def import_factions(conn: sqlite3.Connection, folder: Path) -> dict[str, int]:
    """Import faction front pages; ``page`` is the faction slug (e.g. 'necrons')."""
    return import_rules(conn, folder, base_url=FACTIONS_URL, faction=True,
                        snapshot_name=FACTIONS_SNAPSHOT_NAME)


def rule_keys(page: str, rules: list[Rule]) -> list[str]:
    """Stable key per entry: page|kind|section|number|title, '#2', '#3'... for repeats."""
    keys, seen = [], {}
    for r in rules:
        base = "|".join([page, r.kind, r.section or "", r.number or "", r.title])
        seen[base] = seen.get(base, 0) + 1
        keys.append(base if seen[base] == 1 else f"{base}#{seen[base]}")
    return keys


def snapshot_day(folder: Path) -> str:
    """The snapshot folder's date (folders are named YYYY-MM-DD), else today."""
    try:
        return date.fromisoformat(folder.name).isoformat()
    except ValueError:
        return date.today().isoformat()


def import_rules(
    conn: sqlite3.Connection,
    folder: Path,
    base_url: str | None = None,
    faction: bool = False,
    snapshot_name: str = SNAPSHOT_NAME,
) -> dict[str, int]:
    """Parse every ``<page>.html`` in ``folder`` into the rules tables. Returns {page: rules}.

    The current entries replace the page's previous ones; ``rules_history`` keeps every
    version, dated by the snapshot folder's date.
    """
    folder = Path(folder)
    day = snapshot_day(folder)
    html_files = sorted(folder.glob("*.html"))
    if not html_files:
        raise FileNotFoundError(f"No HTML pages in {folder}")

    parsed = {}
    for path in html_files:
        html = path.read_text(encoding="utf-8", errors="replace")
        parsed[path.stem] = parse_page(html, path.stem, faction)
    version = "; ".join(f"{p}: {v}" for p, (_, v) in parsed.items() if v) or None

    counts: dict[str, int] = {}
    with conn:  # one transaction for the whole snapshot
        snapshot_id = db.record_snapshot(conn, snapshot_name, folder, version)
        old = "SELECT id FROM rules WHERE source = ? AND page = ?"
        for page, (rules, _) in parsed.items():
            for table in ("rule_faqs", "rule_errata", "rule_images", "rules_fts"):
                key = "rowid" if table == "rules_fts" else "rule_id"
                conn.execute(f"DELETE FROM {table} WHERE {key} IN ({old})", (SOURCE, page))
            conn.execute("DELETE FROM rules WHERE source = ? AND page = ?", (SOURCE, page))

            keys = rule_keys(page, rules)
            versions = {}
            for key, r in zip(keys, rules):
                faqs = json.dumps(r.faqs, ensure_ascii=False)
                errata = json.dumps(r.errata, ensure_ascii=False)
                versions[key] = {
                    "page": page, "kind": r.kind, "section": r.section, "number": r.number,
                    "title": r.title, "text": r.text, "faqs": faqs, "errata": errata,
                    "content_hash": history.content_hash(r.text, faqs, errata),
                    "snapshot_id": snapshot_id,
                }
            synced = history.sync(conn, "rules_history", versions, day, "page = ?", (page,))
            if synced.skipped:
                print(f"  {page}: snapshot {day} is older than its rules history; "
                      "history left unchanged")

            for ord_, (key, r) in enumerate(zip(keys, rules)):
                cur = conn.execute(
                    "INSERT INTO rules (source, page, ord, number, aliases, parent_number, kind, "
                    "section, key, title, text, url, snapshot_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (SOURCE, page, ord_, r.number, " ".join(r.aliases), r.parent_number, r.kind,
                     r.section, key, r.title, r.text, page_url(page, r.anchor, base_url),
                     snapshot_id),
                )
                rule_id = cur.lastrowid
                conn.executemany(
                    "INSERT INTO rule_faqs VALUES (?, ?, ?, ?)",
                    [(rule_id, i, q, a) for i, (q, a) in enumerate(r.faqs)],
                )
                conn.executemany(
                    "INSERT INTO rule_errata VALUES (?, ?, ?, ?)",
                    [(rule_id, i, t, x) for i, (t, x) in enumerate(r.errata)],
                )
                img_rows = []
                for i, img in enumerate(r.images):
                    local = folder / "img" / Path(img["url"]).name
                    img_rows.append((rule_id, i, img["url"], str(local) if local.exists() else None,
                                     img["caption"], img["description"]))
                conn.executemany("INSERT INTO rule_images VALUES (?, ?, ?, ?, ?, ?)", img_rows)

                body = "\n".join(
                    [r.section or "", r.text]
                    + [f"Q: {q}\nA: {a}" for q, a in r.faqs]
                    + [f"Errata: {t}\n{x}" for t, x in r.errata]
                    + [f"{i['caption']}: {i['description']}" for i in r.images]
                )
                conn.execute(
                    "INSERT INTO rules_fts (rowid, number, title, body) VALUES (?, ?, ?, ?)",
                    (rule_id, " ".join(filter(None, [r.number, *r.aliases])), r.title, body),
                )
            counts[page] = len(rules)
    return counts
