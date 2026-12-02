"""Deterministic domain, location, and seniority filtering grounded in verified candidate data."""
from __future__ import annotations

from dataclasses import dataclass, field
import html
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from .db import make_engine, metadata

CANONICAL_ROLE_FAMILIES = (
    "Generative AI / LLM Engineer",
    "NLP Engineer",
    "MLOps Engineer",
    "AI/ML Engineer",
    "Data Analyst / Data Scientist",
    "Python Backend (FastAPI) Developer",
)

DOMAIN_SKILL_CATALOG: tuple[str, ...] = tuple(
    sorted(
        {
            "python",
            "sql",
            "bash",
            "fastapi",
            "rest api",
            "docker",
            "numpy",
            "pandas",
            "feature engineering",
            "matplotlib",
            "seaborn",
            "pytorch",
            "tensorflow",
            "cnn",
            "rnn",
            "transformers",
            "hugging face",
            "peft",
            "langchain",
            "faiss",
            "rag",
            "prompt engineering",
            "mlflow",
            "dvc",
            "kubernetes",
            "github actions",
            "ci/cd",
            "aws",
            "azure ai",
            "gcp",
            "vertex ai",
            "nlp",
            "machine learning",
            "deep learning",
            "generative ai",
            "llm",
            "mongodb",
            "git",
            "github",
            "scikit-learn",
            "fine-tuning",
            "agentic",
            "computer vision",
            "data analysis",
            "statistics",
            "keras",
            "spacy",
            "nltk",
            "django",
            "flask",
            "postgresql",
            "mysql",
            "sqlite",
            "llamaindex",
            "ollama",
            "airflow",
            "terraform",
            "linux",
            "microservices",
            "tableau",
            "power bi",
            "excel",
            "spark",
            "hadoop",
            "rust",
            "golang",
            "java",
            "javascript",
            "typescript",
            "redis",
            "kafka",
            "chromadb",
            "vector database",
            "elasticsearch",
            "opensearch",
            "snowflake",
            "dbt",
            "databricks",
            "vllm",
            "sagemaker",
            "ray",
            "triton",
            "onnx",
        },
        key=len,
        reverse=True,
    )
)

_SKILL_ALIASES: dict[str, str] = {
    "rest apis": "rest api",
    "restful api": "rest api",
    "restful apis": "rest api",
    "huggingface": "hugging face",
    "lora": "peft",
    "qlora": "peft",
    "cnns": "cnn",
    "rnns": "rnn",
    "azure ai services": "azure ai",
    "azure ai fundamentals": "azure ai",
    "ec2": "aws",
    "s3": "aws",
    "google cloud": "gcp",
    "llms": "llm",
    "large language model": "llm",
    "large language models": "llm",
    "retrieval-augmented generation": "rag",
    "retrieval augmented generation": "rag",
    "fine tuning": "fine-tuning",
    "agentic ai": "agentic",
    "ai agents": "agentic",
    "ai agent": "agentic",
    "natural language processing": "nlp",
    "gen ai": "generative ai",
    "genai": "generative ai",
    "sklearn": "scikit-learn",
    "postgres": "postgresql",
    "k8s": "kubernetes",
    "cicd": "ci/cd",
}

_ALL_SKILL_TERMS: tuple[str, ...] = tuple(
    sorted(set(DOMAIN_SKILL_CATALOG) | set(_SKILL_ALIASES.keys()), key=len, reverse=True)
)
_SKILL_PATTERNS: dict[str, re.Pattern[str]] = {
    term: re.compile(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])")
    for term in _ALL_SKILL_TERMS
}

_ANCHOR_SKILLS = frozenset(
    {
        "python",
        "fastapi",
        "pytorch",
        "tensorflow",
        "machine learning",
        "deep learning",
        "llm",
        "rag",
        "nlp",
        "mlflow",
        "hugging face",
        "langchain",
        "pandas",
        "scikit-learn",
        "generative ai",
        "transformers",
        "computer vision",
        "peft",
        "faiss",
        "vertex ai",
        "azure ai",
    }
)

_OFF_DOMAIN_TITLE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p)
    for p in (
        # Sales / GTM / Business Development / Customer Support
        r"\baccount executive\b",
        r"\baccount manager\b",
        r"\bsales\s+(?:rep|representative|executive|manager|specialist|engineer|director|lead|ops|operations)\b",
        r"\b(?:head|director|vp|manager)\s*,?\s*(?:of\s+)?sales\b",
        r"\bsales\b\s*[-–,:]",
        r"\bbusiness development\b",
        r"\bbdr\b",
        r"\bsdr\b",
        r"\bgtm\b",
        r"\bgo-to-market\b",
        r"\boutbound\b",
        r"\bprospecting\b",
        r"\brevenue officer\b",
        r"\bpartnerships\b",
        r"\bappointment setter\b",
        r"\bclient\s+(?:manager|delivery)\b",
        r"\bcustomer\s+(?:success|service|support)\b",
        r"\bsupport\s+(?:representative|operations|specialist)\b",
        r"\bcall center\b",
        r"\bpre-?sales\b",
        r"\bdemand generation\b",
        r"\bcommercial\s+(?:counsel|diligence|manager)\b",
        r"\bcommerce\b(?!.*(?:ai engineer|ml engineer|data scientist|python developer))",
        # HR / Recruiting / Payroll
        r"\brecruiter\b",
        r"\brecruiting\b",
        r"\btalent\s+(?:sourcer|operations|associate|acquisition|partner)\b",
        r"\bhuman resources\b",
        r"\bhr\b",
        r"\bpayroll\b",
        r"\btotal rewards\b",
        r"\bworkforce planning\b",
        r"\bpeople controlling\b",
        r"\bpersonalwesen\b",
        # Clinical / Medical / Pharma
        r"\bclinical\b",
        r"\bmedical writer\b",
        r"\bphysician\b",
        r"\bhistopathology\b",
        r"\bsurgery\b",
        r"\bimmunology\b",
        r"\bdermatology\b",
        r"\bendoluminal\b",
        r"\bhealthcare\b",
        r"\bmsl\b",
        r"\bnursing\b",
        r"\bpharmacist\b",
        # Finance / Accounting / Legal / Compliance
        r"\baccountant\b",
        r"\baccounting\b",
        r"\bgeneral ledger\b",
        r"\bfp&a\b",
        r"\bfinance director\b",
        r"\bbilling\b",
        r"\bunderwriting\b",
        r"\bauditor\b",
        r"\bcompliance\b",
        r"\battorney\b",
        r"\bcounsel\b",
        r"\blegal\b",
        r"\bjuridique\b",
        r"\bavaloq\b",
        r"\binvestment\s*(?:&|and)\s*strategy\b",
        # Construction / Mechanical / Electrical / Hardware / Retail / Logistics
        r"\bconstruction\b",
        r"\barchitectural design\b",
        r"\bmechanical engineer(?:ing)?\b",
        r"\belectrical engineer(?:ing)?\b",
        r"\belectronics engineer(?:ing)?\b",
        r"\bcontrol engineer(?:ing)?\b",
        r"\bhardware engineering\b",
        r"\bstore manager\b",
        r"\blogistics\b",
        r"\bsupply chain\b",
        r"\bmaintenance\b",
        r"\bquality manager\b",
        r"\bsafety engineer\b",
        r"\behs\b",
        r"\bproject planner\b",
        r"\btiefbau\b",
        r"\bwasserbau\b",
        r"\bbauingenieur\b",
        r"\banlagenmechaniker\b",
        r"\bprojektleiter\b",
        # Marketing / Design / Content / PM / Admin
        r"\bmarketing\b",
        r"\bbrand\b",
        r"\bseo\b",
        r"\bpaid media\b",
        r"\bconcept artist\b",
        r"\bproduct designer\b",
        r"\bux\s*/?\s*ui\b",
        r"\bui\s*/?\s*ux\b",
        r"\bgraphic designer\b",
        r"\bsocial media\b",
        r"\bevent manager\b",
        r"\binterpreter\b",
        r"\bproduct manager\b",
        r"\bproduktmanager\b",
        r"\bproject manager\b",
        r"\bprojektmanager\b",
        r"\bscrum master\b",
        r"\bagile coach\b",
        r"\bprogram manager\b",
        r"\bdelivery manager\b",
        r"\bproduct owner\b",
        r"\badministrative assistant\b",
        r"\bdata entry\b",
        # Non-AI/Non-Python stacks & IT Admin / QA / Network / Security
        r"\bsap\b",
        r"\bdynamics 365\b",
        r"\bsalesforce\b",
        r"\bservicenow\b",
        r"\bmendix\b",
        r"\binformatica\b",
        r"\bwordpress\b",
        r"\bshopify\b",
        r"\bios\b",
        r"\bandroid\b",
        r"\bflutter\b",
        r"\bswift\b",
        r"\bkotlin\b",
        r"\bfront-?end\b",
        r"\breact(?:\.js|js| native)?\b(?!.*(?:python|fastapi|\bai\b|\bml\b|\bllm\b|\bnlp\b))",
        r"\.net\b",
        r"(?<![a-z0-9])c#(?![a-z0-9])",
        r"\bgolang\b",
        r"\bgo\b(?=\s+(?:backend|developer|engineer))",
        r"\bruby\b",
        r"\bphp\b",
        r"\berlang\b",
        r"\brust\b(?!.*(?:python|\bai\b|\bml\b|\bllm\b))",
        r"\bjava\b(?!\s*script)(?!.*(?:python|fastapi|\bai\b|\bml\b|\bllm\b|\bnlp\b|\bdata\b))",
        r"\bcyber\s*security\b",
        r"\bsecurity engineer\b",
        r"\bgrc\b",
        r"\bqa engineer\b",
        r"\bsoftware engineer in test\b",
        r"\bsdet\b",
        r"\btest manager\b",
        r"\bnetwork\s+(?:engineer|automation)\b",
        r"\bwindows devops\b",
        r"\bit-supporter\b",
        r"\bhelpdesk\b",
        r"\bsysadmin\b",
        r"\bdba\b",
        # Non-English / European student/gender markers
        r"\(m/w/d\)",
        r"\(w/m/d\)",
        r"\(f/m/d\)",
        r"\(h/f\)",
        r"\(f/h\)",
        r"\bwerkstudent\b",
        r"\bstagiaire\b",
        r"\bmedewerker\b",
        r"\bausbildung\b",
    )
)

_GENERIC_TECH_TITLE_RE = re.compile(
    r"\b(?:software engineer|software developer|member of technical staff|graduate engineer|trainee|engineer|developer)\b"
)
_CONFLICTING_PRIMARY_STACK_RE = re.compile(
    r"\b(?:java|c#|\.net|golang|ruby|php|react|angular|vue|ios|android|flutter|swift|kotlin)\b"
)

_INDIA_BASE_TOKENS = (
    "india",
    "bharat",
    "haryana",
    "karnataka",
    "maharashtra",
    "telangana",
    "tamil nadu",
    "uttar pradesh",
    "west bengal",
    "gujarat",
    "kerala",
    "ncr",
    "delhi ncr",
    "bengaluru",
    "bangalore",
    "hyderabad",
    "pune",
    "mumbai",
    "navi mumbai",
    "thane",
    "chennai",
    "delhi",
    "new delhi",
    "noida",
    "greater noida",
    "gurugram",
    "gurgaon",
    "faridabad",
    "ghaziabad",
    "kolkata",
    "ahmedabad",
    "kochi",
    "cochin",
    "thiruvananthapuram",
    "chandigarh",
    "mohali",
    "jaipur",
    "indore",
    "coimbatore",
    "pan india",
    "pan-india",
)

_NON_INDIA_TOKENS = (
    # Regions / Countries
    "us only",
    "usa only",
    "u.s. only",
    "united states",
    "usa",
    "u.s.",
    "u.s",
    "us",
    "north america",
    "latam",
    "latin america",
    "americas",
    "canada only",
    "canada",
    "uk only",
    "united kingdom",
    "great britain",
    "england",
    "uk",
    "eu only",
    "europe",
    "european union",
    "eu",
    "emea",
    "dach",
    "germany",
    "deutschland",
    "france",
    "netherlands",
    "nederland",
    "switzerland",
    "schweiz",
    "australia",
    "oceania",
    "brazil",
    "mexico",
    "ireland",
    "spain",
    "italy",
    "poland",
    "sweden",
    "norway",
    "denmark",
    "finland",
    "austria",
    "belgium",
    "singapore",
    "japan",
    "china",
    "hong kong",
    "israel",
    "uae",
    "dubai",
    # Foreign cities
    "berlin",
    "munich",
    "münchen",
    "hamburg",
    "frankfurt",
    "cologne",
    "düsseldorf",
    "dusseldorf",
    "stuttgart",
    "rostock",
    "mannheim",
    "karlsruhe",
    "leipzig",
    "darmstadt",
    "bremen",
    "essen",
    "london",
    "manchester",
    "cardiff",
    "brighton",
    "edinburgh",
    "paris",
    "lyon",
    "saclay",
    "bordeaux",
    "amsterdam",
    "rotterdam",
    "schiphol",
    "schiphol-rijk",
    "eindhoven",
    "hengelo",
    "zurich",
    "zürich",
    "bern",
    "basel",
    "zug",
    "lucerne",
    "nyon",
    "geneva",
    "dübendorf",
    "dubendorf",
    "toronto",
    "vancouver",
    "montreal",
    "new york",
    "san francisco",
    "seattle",
    "austin",
    "boston",
    "chicago",
    "los angeles",
    "bay area",
    "silicon valley",
    "sydney",
    "melbourne",
    "tokyo",
    "seoul",
    "tel aviv",
)

_NON_INDIA_LOCK_RE = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(re.escape(t) for t in sorted(_NON_INDIA_TOKENS, key=len, reverse=True)) + r")(?![a-z0-9])"
)
_DESC_WORK_AUTH_LOCK_RE = re.compile(
    r"(?:"
    r"\bus work authorization\b"
    r"|authorized to work in (?:the )?(?:u\.?s\.?|united states|uk|united kingdom|eu|european union|canada|germany|australia)"
    r"|must (?:be located|reside|live|work) in (?:the )?(?:us|u\.s\.|united states|uk|united kingdom|eu|germany|netherlands|france|canada|berlin|london|europe)"
    r"|living and working in (?:the )?(?:us|u\.s\.|united states|uk|eu|germany|netherlands|france|canada|switzerland|europe)"
    r"|\bpst/est\b"
    r"|\b(?:pst|est|cst|cet|gmt)\s*(?:hours|timezone|time zone)\s*only\b"
    r"|not providing relocation sponsorships?"
    r"|\bsecurity clearance\b"
    r"|remote\s*(?:\(|-|in|within|only in|for)\s*(?:the\s+)?(?:us|u\.s\.|usa|united states|uk|united kingdom|eu|europe|germany|canada|dach|north america)\b"
    r"|only\s+(?:open to|accepting|hiring)\s+(?:candidates|applicants)\s+(?:in|from)\s+(?:the\s+)?(?:us|u\.s\.|usa|united states|uk|eu|europe|canada|germany)\b"
    r")"
)
_UNRESTRICTED_REMOTE_RE = re.compile(
    r"\b(?:remote|worldwide|anywhere|global remote|work from home|work from anywhere)\b"
)
_DESC_INDIA_EXPLICIT_RE = re.compile(
    r"(?:location\s*[:\-]\s*[^\n.]{0,40}\bindia\b|\bbased in india\b|\bindia\s*\(remote\))"
)
_DESC_REMOTE_EXPLICIT_RE = re.compile(
    r"(?:\bremote\s*\(\s*(?:worldwide|global|anywhere)\s*\)|\bwork from anywhere\b|\bfully remote\s*\(\s*global\s*\))"
)
_APAC_RE = re.compile(r"\bapac\b")

_SENIORITY_TITLE_REJECT_RE = re.compile(
    r"(?:"
    r"\bsenior\b"
    r"|\bsr\.?(?=\s|$|/|,|-)"
    r"|\bstaff\b"
    r"|\bprincipal\b"
    r"|\blead\b"
    r"|\bleading\b"
    r"|\bdirector\b"
    r"|\bvp\b"
    r"|\bvice president\b"
    r"|\bhead of\b"
    r"|\bchief\b"
    r"|\bcto\b"
    r"|\bcio\b"
    r"|\bmanager\b"
    r"|\bpost[- ]?doc(?:toral)?\b"
    r"|\bdoctorat\b"
    r"|\b(?:iii|iv|v)\b"
    r"|\bl[5-9]\b"
    r")"
)
_ARCHITECT_TITLE_RE = re.compile(r"\barchitect\b")
_JUNIOR_OR_INTERN_RE = re.compile(r"\b(?:junior|jr\.?|intern|internship|fresher|entry[- ]level|graduate|trainee)\b")

_EXP_PLUS_RE = re.compile(r"(\d{1,2})\s*\+\s*years?")
_EXP_MIN_RE = re.compile(
    r"(?:minimum|min\.?|at least|requires?|requiring|with)\s+(?:of\s+)?(\d{1,2})\s*(?:[-–to]+\s*\d{1,2}\s*)?\+?\s*years?\s+(?:of\s+)?(?:[a-z]+\s+){0,3}?(?:experience|exp\b)"
)
_EXP_RANGE_RE = re.compile(
    r"(\d{1,2})\s*(?:-|–|to)\s*\d{1,2}\s*years?\s+(?:of\s+)?(?:[a-z]+\s+){0,3}?(?:experience|exp\b)"
)
_EXP_OF_RE = re.compile(
    r"(\d{1,2})\s*years?\s+of\s+(?:[a-z]+\s+){0,3}?(?:experience|exp\b)"
)
_COMPANY_AGE_PREFIX_RE = re.compile(r"(?:last|past|over|for|nearly|almost|more than)\s+(?:the\s+)?$")
_PHD_REQUIRED_RE = re.compile(r"\b(?:phd|doctorate)\s+required\b|\bmust\s+have\s+a\s+phd\b")


@dataclass
class DomainProfile:
    full_name: str = ""
    location: str = ""
    city: str = ""
    state: str = ""
    country: str = ""
    degree: str = ""
    institution: str = ""
    graduation_year: int | None = None
    confirmed_profile: dict[str, Any] = field(default_factory=dict)
    verified_facts: list[dict[str, Any]] = field(default_factory=list)
    enabled_role_families: list[str] = field(default_factory=list)
    role_family_descriptions: dict[str, str] = field(default_factory=dict)
    verified_skills: tuple[str, ...] = ()
    verified_corpus: str = ""
    max_eligible_min_years: int = 2


@dataclass
class DomainAssessment:
    in_domain: bool
    role_family: str | None
    location_eligible: bool
    seniority_eligible: bool
    score: int
    matched_skills: list[str]
    missing_skills: list[str]
    reasons: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "in_domain": self.in_domain,
            "role_family": self.role_family,
            "location_eligible": self.location_eligible,
            "seniority_eligible": self.seniority_eligible,
            "score": self.score,
            "matched_skills": list(self.matched_skills),
            "missing_skills": list(self.missing_skills),
            "reasons": list(self.reasons),
        }


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def _coerce_location(location: Any) -> str:
    if location is None:
        return ""
    if isinstance(location, str):
        return location
    if isinstance(location, dict):
        parts: list[str] = []
        for key in ("display", "city", "state", "country", "location", "region"):
            val = location.get(key)
            if isinstance(val, str) and val.strip():
                parts.append(val.strip())
        if not parts:
            for val in location.values():
                if isinstance(val, str) and val.strip():
                    parts.append(val.strip())
        return ", ".join(parts)
    if isinstance(location, (list, tuple)):
        return ", ".join(str(item).strip() for item in location if str(item).strip())
    return str(location)


def _decode_json_value(value: Any) -> Any:
    if isinstance(value, str):
        stripped = value.strip()
        if (stripped.startswith('"') and stripped.endswith('"')) or stripped in {"true", "false", "null"}:
            try:
                return json.loads(stripped)
            except ValueError:
                return value
    return value


def extract_skills(text: str) -> list[str]:
    norm = _normalize_text(text)
    if not norm:
        return []
    found: set[str] = set()
    for term, pattern in _SKILL_PATTERNS.items():
        if pattern.search(norm):
            canonical = _SKILL_ALIASES.get(term, term)
            found.add(canonical)
    return sorted(found)


def _parse_location_parts(location_text: str) -> tuple[str, str, str]:
    parts = [part.strip() for part in str(location_text or "").split(",") if part.strip()]
    if len(parts) >= 3:
        return parts[0], parts[1], parts[-1]
    if len(parts) == 2:
        return parts[0], "", parts[1]
    if len(parts) == 1:
        return "", "", parts[0]
    return "", "", ""


def _build_profile_from_rows(
    profile_rows: list[Any],
    fact_rows: list[Any],
    family_rows: list[Any],
) -> DomainProfile:
    confirmed_profile: dict[str, Any] = {}
    for row in profile_rows:
        confirmed_profile[row["field_key"]] = _decode_json_value(row["value_json"])

    verified_facts = [dict(row) for row in fact_rows]
    enabled_role_families = [row["name"] for row in family_rows]
    role_family_descriptions = {row["name"]: (row["description"] or "") for row in family_rows}

    full_name = str(confirmed_profile.get("full_name") or "")
    location = str(confirmed_profile.get("location") or "")
    city, state, country = _parse_location_parts(location)
    degree = str(confirmed_profile.get("degree") or "")
    institution = str(confirmed_profile.get("institution") or "")
    grad_raw = confirmed_profile.get("graduation_year")
    graduation_year: int | None = None
    if grad_raw is not None:
        try:
            graduation_year = int(grad_raw)
        except (TypeError, ValueError):
            graduation_year = None

    corpus_parts = [str(row.get("source_text") or row.get("statement") or "") for row in verified_facts]
    if degree:
        corpus_parts.append(degree)
    if institution:
        corpus_parts.append(institution)
    verified_corpus = "\n".join(part for part in corpus_parts if part)
    verified_skills = tuple(extract_skills(verified_corpus))

    corpus_lower = verified_corpus.lower()
    max_eligible_min_years = 2
    if (graduation_year is not None and graduation_year >= 2025) or any(
        marker in corpus_lower for marker in ("intern", "graduating", "b.tech", "student")
    ):
        max_eligible_min_years = 2

    return DomainProfile(
        full_name=full_name,
        location=location,
        city=city,
        state=state,
        country=country,
        degree=degree,
        institution=institution,
        graduation_year=graduation_year,
        confirmed_profile=confirmed_profile,
        verified_facts=verified_facts,
        enabled_role_families=enabled_role_families,
        role_family_descriptions=role_family_descriptions,
        verified_skills=verified_skills,
        verified_corpus=verified_corpus,
        max_eligible_min_years=max_eligible_min_years,
    )


def load_domain_profile(session=None) -> DomainProfile:
    """Load domain rules strictly from confirmed profile_fields, verified fact_bank, and enabled role_families."""
    pf_table = metadata.tables["profile_fields"]
    fb_table = metadata.tables["fact_bank"]
    rf_table = metadata.tables["role_families"]

    def _query(conn) -> DomainProfile:
        profile_rows = conn.execute(
            select(pf_table.c.field_key, pf_table.c.value_json)
            .where(pf_table.c.verification_state == "confirmed")
            .order_by(pf_table.c.id)
        ).mappings().all()
        fact_rows = conn.execute(
            select(fb_table.c.id, fb_table.c.category, fb_table.c.statement, fb_table.c.source_text)
            .where(
                fb_table.c.fact_status == "verified",
                fb_table.c.verification_state == "confirmed",
            )
            .order_by(fb_table.c.id)
        ).mappings().all()
        family_rows = conn.execute(
            select(rf_table.c.name, rf_table.c.description)
            .where(rf_table.c.enabled.is_(True))
            .order_by(rf_table.c.id)
        ).mappings().all()
        return _build_profile_from_rows(profile_rows, fact_rows, family_rows)

    if session is None:
        try:
            engine = make_engine()
            with engine.connect() as conn:
                return _query(conn)
        except SQLAlchemyError:
            return DomainProfile()

    if isinstance(session, Engine):
        with session.connect() as conn:
            return _query(conn)

    if isinstance(session, Connection):
        return _query(session)

    # SQLAlchemy Session (or compatible execute()-supporting object)
    return _query(session)


def _is_off_domain(title_norm: str) -> str | None:
    if not title_norm:
        return "empty job title"
    for pattern in _OFF_DOMAIN_TITLE_PATTERNS:
        match = pattern.search(title_norm)
        if match:
            return f"off-domain title marker: {match.group(0)}"
    return None


def _classify_role_family(
    title_norm: str,
    desc_norm: str,
    domain_profile: DomainProfile,
) -> tuple[str | None, bool, str | None]:
    enabled = set(domain_profile.enabled_role_families)
    if not enabled:
        return None, False, "no enabled role families in domain profile"

    def _pick(family_name: str) -> str | None:
        return family_name if family_name in enabled else None

    # 1. Generative AI / LLM Engineer
    if any(
        re.search(p, title_norm)
        for p in (
            r"\bgenerative ai\b",
            r"\bgenai\b",
            r"\bgen ai\b",
            r"\bllms?\b",
            r"\blarge language\b",
            r"\brag\b",
            r"\bretrieval[- ]augmented\b",
            r"\bagentic\s+(?:ai|llm|engineer|developer|systems?|workflows?|engineering)\b",
            r"\bai agent\b",
            r"\bprompt engineer(?:ing)?\b",
            r"\blangchain\b",
            r"\bllamaindex\b",
            r"\bfine[- ]tuning\b",
            r"\bfoundation model\b",
        )
    ):
        fam = _pick("Generative AI / LLM Engineer") or _pick("AI/ML Engineer")
        if fam:
            return fam, True, None

    # 2. NLP Engineer
    if any(
        re.search(p, title_norm)
        for p in (
            r"\bnlp\b",
            r"\bnatural language\b",
            r"\bcomputational linguist(?:ics)?\b",
            r"\bnlu\b",
            r"\bconversational ai\b",
        )
    ):
        fam = _pick("NLP Engineer") or _pick("AI/ML Engineer")
        if fam:
            return fam, True, None

    # 3. MLOps Engineer
    if any(
        re.search(p, title_norm)
        for p in (
            r"\bmlops\b",
            r"\bml ops\b",
            r"\bml platform\b",
            r"\bmachine learning platform\b",
            r"\bai platform\b",
            r"\bmodel deployment\b",
            r"\bml infrastructure\b",
            r"\bai infrastructure\b",
            r"\binference engineer\b",
            r"\bml systems\b",
        )
    ):
        fam = _pick("MLOps Engineer") or _pick("AI/ML Engineer")
        if fam:
            return fam, True, None

    # 4. AI/ML Engineer
    if any(
        re.search(p, title_norm)
        for p in (
            r"\bai/ml\b",
            r"\bai / ml\b",
            r"\bml/ai\b",
            r"\bmachine learning\b",
            r"\bartificial intelligence\b",
            r"\bai engineer\b",
            r"\bml engineer\b",
            r"\bapplied ai\b",
            r"\bapplied scientist\b",
            r"\bdeep learning\b",
            r"\bcomputer vision\b",
            r"\bai developer\b",
            r"\bai software\b",
            r"\bai enablement\b",
            r"\bai research\b",
        )
    ):
        fam = _pick("AI/ML Engineer")
        if fam:
            return fam, True, None

    # 5. Data Analyst / Data Scientist
    if any(
        re.search(p, title_norm)
        for p in (
            r"\bdata scientist\b",
            r"\bdata science\b",
            r"\bdata analyst\b",
            r"\banalytics engineer\b",
            r"\bdecision scientist\b",
            r"\bbi analyst\b",
            r"\bbusiness intelligence analyst\b",
            r"\bquantitative analyst\b",
        )
    ):
        fam = _pick("Data Analyst / Data Scientist")
        if fam:
            return fam, True, None

    # 6. Python Backend (FastAPI) Developer
    python_backend_title = any(
        re.search(p, title_norm)
        for p in (
            r"\bfastapi\b",
            r"\bpython developer\b",
            r"\bpython engineer\b",
            r"\bpython backend\b",
            r"\bbackend python\b",
            r"\bpython/fastapi\b",
        )
    )
    generic_backend_title = bool(re.search(r"\bbackend\s+(?:developer|engineer)\b", title_norm))
    if python_backend_title or (
        generic_backend_title
        and ("python" in desc_norm or "fastapi" in desc_norm)
        and not _CONFLICTING_PRIMARY_STACK_RE.search(title_norm)
    ):
        fam = _pick("Python Backend (FastAPI) Developer")
        if fam:
            return fam, True, None

    # 7. Fallback for generic IC tech titles: strictly require core AI/ML/Data anchor skills (not generic Software Engineering)
    _AI_CORE_ANCHORS = frozenset(
        {
            "machine learning",
            "deep learning",
            "llm",
            "rag",
            "nlp",
            "mlflow",
            "hugging face",
            "langchain",
            "generative ai",
            "transformers",
            "computer vision",
            "pytorch",
            "tensorflow",
            "scikit-learn",
            "peft",
            "faiss",
            "vertex ai",
            "azure ai",
        }
    )
    if _GENERIC_TECH_TITLE_RE.search(title_norm):
        if _CONFLICTING_PRIMARY_STACK_RE.search(desc_norm) and "machine learning" not in desc_norm and "llm" not in desc_norm:
            return None, False, "generic tech title targets non-AI/ML stack"
        desc_skills = set(extract_skills(desc_norm))
        verified_set = set(domain_profile.verified_skills)
        matched_verified = desc_skills & verified_set
        has_anchor = bool(matched_verified & _AI_CORE_ANCHORS)
        if len(matched_verified) >= 2 and has_anchor:
            family_keywords: list[tuple[str, tuple[str, ...]]] = [
                ("Generative AI / LLM Engineer", ("llm", "rag", "langchain", "generative ai", "prompt engineering", "peft", "agentic")),
                ("NLP Engineer", ("nlp", "transformers", "hugging face", "spacy", "nltk")),
                ("MLOps Engineer", ("mlflow", "dvc", "kubernetes", "docker", "ci/cd", "github actions")),
                ("AI/ML Engineer", ("machine learning", "deep learning", "pytorch", "tensorflow", "computer vision")),
                ("Data Analyst / Data Scientist", ("pandas", "numpy", "data analysis", "statistics", "matplotlib", "seaborn")),
            ]
            best_fam = None
            best_hits = 0
            for fam_name, keys in family_keywords:
                if fam_name not in enabled:
                    continue
                hits = sum(1 for k in keys if k in matched_verified)
                if hits > best_hits:
                    best_hits = hits
                    best_fam = fam_name
            if best_fam:
                return best_fam, False, None
        return None, False, "generic title lacks >=2 verified AI/ML anchor skills"

    return None, False, "title does not match any enabled candidate role family"


def _india_regex(domain_profile: DomainProfile) -> re.Pattern[str]:
    tokens = set(_INDIA_BASE_TOKENS)
    for extra in (domain_profile.city, domain_profile.state, domain_profile.country):
        cleaned = _normalize_text(extra)
        if cleaned:
            tokens.add(cleaned)
    return re.compile(
        r"(?<![a-z0-9])(?:" + "|".join(re.escape(t) for t in sorted(tokens, key=len, reverse=True)) + r")(?![a-z0-9])"
    )


def _assess_location(
    loc_norm: str,
    title_norm: str,
    desc_norm: str,
    domain_profile: DomainProfile,
) -> tuple[bool, str | None]:
    india_re = _india_regex(domain_profile)

    # 1. Explicit non-India work authorization / residency / timezone lock in description
    work_lock = _DESC_WORK_AUTH_LOCK_RE.search(desc_norm)
    if work_lock:
        return False, f"non-India work-auth/geo lock in description: {work_lock.group(0)}"

    # 2. Explicit India token in location or title (or explicit India location clause in description if not geo-locked)
    has_non_india_header = bool(_NON_INDIA_LOCK_RE.search(loc_norm) or _NON_INDIA_LOCK_RE.search(title_norm))
    if india_re.search(loc_norm) or india_re.search(title_norm):
        return True, None
    if not has_non_india_header and _DESC_INDIA_EXPLICIT_RE.search(desc_norm):
        return True, None

    # 3. APAC without any specific non-India country/city lock
    if (_APAC_RE.search(loc_norm) or _APAC_RE.search(title_norm)) and not has_non_india_header:
        return True, None

    # 4. Non-India geo-lock in location or title (e.g. "US Only", "Berlin", "London / Remote")
    if has_non_india_header:
        match = _NON_INDIA_LOCK_RE.search(loc_norm) or _NON_INDIA_LOCK_RE.search(title_norm)
        token = match.group(0) if match else "non-India location"
        return False, f"location geo-locked outside India: {token}"

    # 5. Unrestricted remote
    if _UNRESTRICTED_REMOTE_RE.search(loc_norm) or _UNRESTRICTED_REMOTE_RE.search(title_norm) or _DESC_REMOTE_EXPLICIT_RE.search(desc_norm):
        return True, None

    # 6. Empty / unspecified location with neither India nor unrestricted remote
    return False, "location unspecified and not marked India or unrestricted remote"


def _assess_seniority(
    title_norm: str,
    desc_norm: str,
    domain_profile: DomainProfile,
) -> tuple[bool, str | None]:
    title_match = _SENIORITY_TITLE_REJECT_RE.search(title_norm)
    if title_match:
        return False, f"senior/leadership title marker: {title_match.group(0)}"
    if _ARCHITECT_TITLE_RE.search(title_norm) and not _JUNIOR_OR_INTERN_RE.search(title_norm):
        return False, "senior/leadership title marker: architect"

    max_years = domain_profile.max_eligible_min_years
    combined_texts = (title_norm, desc_norm)

    for text in combined_texts:
        if not text:
            continue
        if _PHD_REQUIRED_RE.search(text):
            return False, "doctorate/PhD required"

        for match in _EXP_PLUS_RE.finditer(text):
            years = int(match.group(1))
            prefix = text[max(0, match.start() - 32) : match.start()]
            if _COMPANY_AGE_PREFIX_RE.search(prefix):
                continue
            if years > max_years:
                return False, f"requires {years}+ years experience (max eligible {max_years})"

        for regex in (_EXP_MIN_RE, _EXP_RANGE_RE, _EXP_OF_RE):
            for match in regex.finditer(text):
                years = int(match.group(1))
                prefix = text[max(0, match.start() - 32) : match.start()]
                if _COMPANY_AGE_PREFIX_RE.search(prefix):
                    continue
                if years > max_years:
                    return False, f"requires {years} years experience (max eligible {max_years})"

    return True, None


def assess_job_domain(
    title: str,
    description: str,
    location: Any,
    company: str = "",
    domain_profile: DomainProfile | None = None,
) -> DomainAssessment:
    """Deterministically evaluate domain, location, and seniority eligibility for a job."""
    if domain_profile is None:
        domain_profile = load_domain_profile()

    title_norm = _normalize_text(title)
    desc_norm = _normalize_text(description)
    loc_norm = _normalize_text(_coerce_location(location))

    location_eligible, loc_reason = _assess_location(loc_norm, title_norm, desc_norm, domain_profile)
    seniority_eligible, sen_reason = _assess_seniority(title_norm, desc_norm, domain_profile)

    reasons: list[str] = []
    if loc_reason:
        reasons.append(loc_reason)
    if sen_reason:
        reasons.append(sen_reason)

    # Gate 1: Off-domain title exclusion before role classification
    off_domain_reason = _is_off_domain(title_norm)
    if off_domain_reason is not None:
        reasons.insert(0, off_domain_reason)
        return DomainAssessment(
            in_domain=False,
            role_family=None,
            location_eligible=location_eligible,
            seniority_eligible=seniority_eligible,
            score=0,
            matched_skills=[],
            missing_skills=[],
            reasons=reasons,
        )

    # Gate 2: Role-family classification
    role_family, direct_title_match, role_reason = _classify_role_family(title_norm, desc_norm, domain_profile)
    if role_family is None:
        if role_reason:
            reasons.insert(0, role_reason)
        return DomainAssessment(
            in_domain=False,
            role_family=None,
            location_eligible=location_eligible,
            seniority_eligible=seniority_eligible,
            score=0,
            matched_skills=[],
            missing_skills=[],
            reasons=reasons,
        )

    # Skill extraction & scoring
    job_skills = extract_skills(f"{title_norm} {desc_norm}")
    verified_set = set(domain_profile.verified_skills)
    matched_skills = [skill for skill in job_skills if skill in verified_set]
    missing_skills = [skill for skill in job_skills if skill not in verified_set]

    in_domain = bool(role_family is not None and location_eligible and seniority_eligible)
    role_pts = 35 if direct_title_match else 25
    skill_pts = round(45 * len(matched_skills) / len(job_skills)) if job_skills else 20
    gate_pts = (10 if location_eligible else 0) + (10 if seniority_eligible else 0)
    raw_score = min(100, role_pts + skill_pts + gate_pts)
    score = raw_score if in_domain else min(raw_score, 45)

    if in_domain:
        reasons.append(f"eligible for {role_family}")

    return DomainAssessment(
        in_domain=in_domain,
        role_family=role_family,
        location_eligible=location_eligible,
        seniority_eligible=seniority_eligible,
        score=score,
        matched_skills=matched_skills,
        missing_skills=missing_skills,
        reasons=reasons,
    )
