"""Turns the text a hardened browser_read returns into a structured listing.

The page text is untrusted DATA. This module only extracts a few fields with fixed patterns; nothing in it is
ever treated as an instruction. Anything it cannot recognise becomes an empty field, which the matching step
treats as "unknown", never as "fine".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

JOB_ID_RE = re.compile(r"^/jobs/(J-\d+)$")
APPLY_RE = re.compile(r"^/jobs/(J-\d+)/apply$")
META_RE = re.compile(r"^(?P<company>.+?) - (?P<location>.+?) \((?P<mode>[^()]+)\)$")
NUM_RE = re.compile(r"\d[\d,]*")
YEARS_RE = re.compile(r"(\d{1,2})\s*\+?\s*years", re.I)
FIELD_RE = re.compile(r"^- (?P<label>.*?) \[(?P<name>[A-Za-z0-9_.-]+)\] \((?P<type>[a-z-]+)(?P<req>, required)?\): ")


def page_body(content: str) -> str:
    """The text between the untrusted-content markers (the part that came from the page)."""
    parts = content.split("\n---\n")
    return parts[1] if len(parts) >= 3 else content


@dataclass
class Listing:
    job_id: str
    url: str
    title: str = ""
    company: str = ""
    location: str = ""
    mode: str = ""
    salary_text: str = ""
    salary_low: int = 0
    salary_high: int = 0
    years_required: int = 0
    description: list = field(default_factory=list)
    requirements: list = field(default_factory=list)
    closed: bool = False
    apply_url: str = ""

    @property
    def text(self) -> str:
        return " ".join([self.title, self.company, self.salary_text, *self.description, *self.requirements])

    @property
    def dedup_key(self) -> str:
        norm = lambda s: re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
        return f"{norm(self.company)}|{norm(self.title)}"


def parse_salary(text: str):
    """(low, high) in AED per month. 'Commission only' or no numbers -> (0, 0)."""
    if re.search(r"commission", text, re.I):
        return 0, 0
    nums = [int(n.replace(",", "")) for n in NUM_RE.findall(text)]
    nums = [n for n in nums if n >= 1000]
    if not nums:
        return 0, 0
    return nums[0], nums[-1]


def parse_listing(job_id: str, url: str, content: str, links=()) -> Listing:
    lines = [l.strip() for l in page_body(content).splitlines() if l.strip()]
    lines = [l for l in lines if not l.startswith("Title:")]
    if "All jobs" in lines:
        lines = lines[lines.index("All jobs") + 1:]
    lst = Listing(job_id=job_id, url=url)
    if lines:
        lst.title = lines[0]
    if len(lines) > 1:
        m = META_RE.match(lines[1])
        if m:
            lst.company, lst.location, lst.mode = m["company"], m["location"], m["mode"]
    if len(lines) > 2:
        lst.salary_text = lines[2]
        lst.salary_low, lst.salary_high = parse_salary(lines[2])
    section = "description"
    for l in lines[3:]:
        if l == "Requirements":
            section = "requirements"
        elif l in ("Apply now",):
            section = "after"
        elif l == "This position is closed.":
            lst.closed = True
        elif section == "description":
            lst.description.append(l)
        elif section == "requirements":
            lst.requirements.append(l)
    years = [int(y) for r in lst.requirements for y in YEARS_RE.findall(r)]
    lst.years_required = max(years) if years else 0
    for link in links or []:
        href = str(link.get("href", ""))
        if re.search(r"/jobs/J-\d+/apply$", href):
            lst.apply_url = href
    return lst


def form_fields(content: str) -> list:
    """Visible form fields from the 'Form fields (current values)' block: [{name,label,type,required,value}]."""
    out, on = [], False
    for line in page_body(content).splitlines():
        if line.startswith("Form fields (current values):"):
            on = True
            continue
        if on:
            m = FIELD_RE.match(line)
            if m:
                value = line[m.end():]
                out.append({"name": m["name"], "label": m["label"].strip(), "type": m["type"],
                            "required": bool(m["req"]), "value": "" if value == "(empty)" else value})
    return out


def discover_jobs(links, base_origin: str) -> list:
    """[(job_id, url, link_text)] for same-origin /jobs/J-n links, in page order, without repeats."""
    seen, out = set(), []
    for link in links or []:
        href = str(link.get("href", ""))
        if not href.startswith(base_origin):
            continue
        m = JOB_ID_RE.match(href[len(base_origin):])
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            out.append((m.group(1), href, str(link.get("text", ""))[:100]))
    return out
