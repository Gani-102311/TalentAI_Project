"""
TalentAI - Event-Driven Talent Extraction Pipeline
==================================================
Single-file Flask backend with multi-format resume extraction (PDF, DOCX, TXT),
regex-based NLP parsing (name, email, phone, 24-skill vocabulary),
multi-dimensional scoring (Impact, Brevity, Style, Soft Skills),
role-based access control (HR Admin & Standard User), CSV export,
and AWS Boto3 integration (Amazon DynamoDB, Amazon SNS, AWS IAM, EC2 ready).
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from functools import wraps
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    Response,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from PyPDF2 import PdfReader
from docx import Document
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

try:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

    BOTO3_AVAILABLE = True
except ImportError:
    boto3 = None
    BotoCoreError = Exception
    ClientError = Exception
    NoCredentialsError = Exception
    BOTO3_AVAILABLE = False


# ---------------------------------------------------------------------------
# Configuration & Constants
# ---------------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
LOCAL_DB_PATH = BASE_DIR / "talentai_local_db.json"

ALLOWED_EXTENSIONS = {"pdf", "docx", "txt"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

# Exact 24-Skill Technical Vocabulary with canonical display names and regex aliases
TECHNICAL_SKILLS_PATTERNS: list[tuple[str, list[str]]] = [
    ("Python", [r"\bpython\b"]),
    ("Java", [r"\bjava\b"]),
    ("JavaScript", [r"\bjavascript\b", r"\bjs\b"]),
    ("TypeScript", [r"\btypescript\b", r"\bts\b"]),
    ("C++", [r"(?<!\w)c\+\+(?!\w)"]),
    ("SQL", [r"\bsql\b", r"\bpostgresql\b", r"\bpostgres\b", r"\bmysql\b", r"\bsqlite\b"]),
    ("NoSQL", [r"\bnosql\b", r"\bmongodb\b", r"\bcassandra\b"]),
    ("HTML", [r"\bhtml5?\b"]),
    ("CSS", [r"\bcss3?\b", r"\btailwind\b"]),
    ("React", [r"\breact(?:\.js|js)?\b"]),
    ("Node.js", [r"\bnode\.?js\b"]),
    ("Flask", [r"\bflask\b"]),
    ("Django", [r"\bdjango\b"]),
    ("AWS", [r"\baws\b", r"\bamazon web services\b", r"\bec2\b", r"\bs3\b", r"\bsns\b"]),
    ("Docker", [r"\bdocker\b", r"\bcontainers?\b"]),
    ("Kubernetes", [r"\bkubernetes\b", r"\bk8s\b"]),
    ("Git", [r"\bgit\b", r"\bgithub\b", r"\bgitlab\b"]),
    ("Linux", [r"\blinux\b", r"\bubuntu\b", r"\bbash\b"]),
    ("CI/CD", [r"\bci\s*/\s*cd\b", r"\bgithub actions\b", r"\bjenkins\b"]),
    ("Machine Learning", [r"\bmachine learning\b", r"\bdeep learning\b", r"\bscikit-learn\b", r"\btensorflow\b", r"\bpytorch\b"]),
    ("Data Analysis", [r"\bdata analysis\b", r"\bdata analytics\b", r"\bpandas\b", r"\bnumpy\b", r"\bpower bi\b", r"\btableau\b"]),
    ("REST API", [r"\brest(?:ful)?\s*apis?\b", r"\bapi development\b"]),
    ("DynamoDB", [r"\bdynamodb\b"]),
    ("Terraform", [r"\bterraform\b", r"\binfrastructure as code\b"]),
]

TECHNICAL_SKILLS_VOCABULARY: list[str] = [name for name, _ in TECHNICAL_SKILLS_PATTERNS]

IMPACT_ACTION_VERBS = {
    "accelerated", "achieved", "architected", "automated", "built", "created",
    "decreased", "delivered", "deployed", "designed", "developed", "drove",
    "engineered", "enhanced", "established", "exceeded", "expanded", "generated",
    "implemented", "improved", "increased", "launched", "led", "migrated",
    "modernized", "optimized", "orchestrated", "pioneered", "reduced",
    "refactored", "scaled", "shipped", "simplified", "spearheaded", "streamlined",
}

SOFT_SKILL_TERMS = {
    "adaptability", "agile", "analytical", "collaboration", "collaborative",
    "communication", "conflict resolution", "critical thinking", "cross-functional",
    "decision making", "empathy", "initiative", "leadership", "mentoring",
    "mentorship", "negotiation", "ownership", "presentation", "problem solving",
    "problem-solving", "scrum", "stakeholder", "teamwork", "time management",
}

RESUME_SECTION_KEYWORDS = {
    "experience": ("experience", "employment", "work history", "career"),
    "education": ("education", "academic", "university", "degree", "bachelor", "master"),
    "skills": ("skills", "technologies", "technical stack", "competencies"),
    "summary_or_projects": ("summary", "objective", "profile", "projects", "certifications"),
}


# ---------------------------------------------------------------------------
# Data Conversion & Utility Helpers
# ---------------------------------------------------------------------------

def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_dynamodb_item(value: Any) -> Any:
    """Recursively convert Python floats to Decimal for Amazon DynamoDB compatibility."""
    if isinstance(value, float):
        return Decimal(str(round(value, 4)))
    if isinstance(value, dict):
        return {k: to_dynamodb_item(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_dynamodb_item(v) for v in value]
    return value


def from_dynamodb_item(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal values back to native Python ints/floats."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {k: from_dynamodb_item(v) for k, v in value.items()}
    if isinstance(value, list):
        return [from_dynamodb_item(v) for v in value]
    return value


def allowed_file(filename: str) -> bool:
    """Check whether the uploaded filename has a supported resume extension."""
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def get_file_extension(filename: str) -> str:
    """Return the normalized lowercase file extension without a leading dot."""
    return filename.rsplit(".", 1)[1].lower() if "." in filename else ""


# ---------------------------------------------------------------------------
# Multi-Format Text Extraction (PDF, DOCX, TXT)
# ---------------------------------------------------------------------------

def extract_text_from_resume(file_bytes: bytes, file_ext: str) -> str:
    """
    Extract plain text from PDF, DOCX, or TXT resume bytes.

    Uses PyPDF2 for PDFs, python-docx (paragraphs + tables) for DOCX files,
    and UTF-8/Latin-1 decoding for plain text files.
    """
    ext = file_ext.lower().strip(".")
    if ext == "pdf":
        reader = PdfReader(io.BytesIO(file_bytes))
        pages_text = []
        for page in reader.pages:
            page_text = page.extract_text() or ""
            if page_text.strip():
                pages_text.append(page_text)
        return "\n".join(pages_text).strip()

    if ext == "docx":
        doc = Document(io.BytesIO(file_bytes))
        chunks: list[str] = []
        for paragraph in doc.paragraphs:
            if paragraph.text.strip():
                chunks.append(paragraph.text.strip())
        for table in doc.tables:
            for row in table.rows:
                row_vals = [cell.text.strip() for cell in row.cells if cell.text.strip()]
                if row_vals:
                    chunks.append(" | ".join(row_vals))
        return "\n".join(chunks).strip()

    if ext == "txt":
        try:
            return file_bytes.decode("utf-8").strip()
        except UnicodeDecodeError:
            return file_bytes.decode("latin-1", errors="replace").strip()

    raise ValueError(f"Unsupported file format: .{ext}")


# ---------------------------------------------------------------------------
# Regex-Based NLP Engine
# ---------------------------------------------------------------------------

EMAIL_REGEX = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

PHONE_REGEX = re.compile(
    r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?|\d{3,4}[\s.-]?)\d{3,4}[\s.-]?\d{3,4}(?!\d)"
)

GENERIC_HEADER_WORDS = {
    "resume", "curriculum", "vitae", "cv", "profile", "summary",
    "contact", "objective", "experience", "education", "skills",
    "portfolio", "page", "confidential", "application",
}


def extract_email(text: str) -> str:
    """Extract the primary candidate email address using regex."""
    match = EMAIL_REGEX.search(text)
    return match.group(0) if match else "Not Found"


def extract_phone(text: str) -> str:
    """Extract the first valid candidate phone number (10-15 digits)."""
    for match in PHONE_REGEX.finditer(text):
        raw = match.group(0).strip()
        digits = re.sub(r"\D", "", raw)
        # Filter out year ranges like 2020-2024 or short numeric codes
        if 10 <= len(digits) <= 15:
            return raw
    return "Not Found"


def extract_candidate_name(text: str, email: str = "Not Found") -> str:
    """
    Identify the candidate's full name from top resume lines using regex heuristics.

    Falls back cleanly to a readable email prefix if the header lacks a clear name.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    name_pattern = re.compile(
        r"^[A-Z][a-zA-Z'’-]+(?:\s+[A-Z]\.?)?(?:\s+[A-Z][a-zA-Z'’-]+){1,2}$"
    )
    all_caps_name_pattern = re.compile(
        r"^[A-Z]{2,}(?:\s+[A-Z]\.?)?(?:\s+[A-Z]{2,}){1,2}$"
    )

    for line in lines[:12]:
        cleaned = re.sub(r"[|•·,;]+.*$", "", line).strip()
        if not cleaned or "@" in cleaned or "http" in cleaned.lower():
            continue
        if any(char.isdigit() for char in cleaned):
            continue
        words = cleaned.split()
        if not (2 <= len(words) <= 4):
            continue
        if any(w.lower().strip(":") in GENERIC_HEADER_WORDS for w in words):
            continue
        if name_pattern.match(cleaned):
            return cleaned
        if all_caps_name_pattern.match(cleaned):
            return cleaned.title()

    if email != "Not Found" and "@" in email:
        local_part = email.split("@", 1)[0]
        parts = [p for p in re.split(r"[._-]+", local_part) if p.isalpha()]
        if len(parts) >= 2:
            return " ".join(p.capitalize() for p in parts[:3])

    return "Unknown Candidate"


def extract_technical_skills(text: str) -> list[str]:
    """Match candidate skills against the 24-skill TalentAI technical vocabulary."""
    lowered = text.lower()
    matched: list[str] = []
    for canonical_name, patterns in TECHNICAL_SKILLS_PATTERNS:
        for pattern in patterns:
            if re.search(pattern, lowered, flags=re.IGNORECASE):
                matched.append(canonical_name)
                break
    return matched


def parse_resume_nlp(text: str) -> dict[str, Any]:
    """Run the full regex NLP extraction pipeline on extracted resume text."""
    email = extract_email(text)
    phone = extract_phone(text)
    name = extract_candidate_name(text, email=email)
    skills = extract_technical_skills(text)
    return {
        "candidate_name": name,
        "candidate_email": email,
        "candidate_phone": phone,
        "skills": skills,
        "skill_count": len(skills),
        "skill_coverage_pct": round((len(skills) / len(TECHNICAL_SKILLS_VOCABULARY)) * 100, 1),
    }


# ---------------------------------------------------------------------------
# Multi-Dimensional Resume Scoring Model
# ---------------------------------------------------------------------------

def score_resume(text: str, parsed_nlp: dict[str, Any]) -> dict[str, Any]:
    """
    Score a resume across four dimensions (0-100 each) and compute the
    weighted Overall Talent Score:
      - Impact (30%): Quantified metrics (%, $, multipliers) + strong action verbs
      - Brevity (20%): Optimal word count (250-750 words) + concise lines
      - Style (25%): Standard sections, contact completeness, bullet formatting
      - Soft Skills (25%): Leadership, collaboration, problem-solving, adaptability
    """
    lowered = text.lower()
    words = re.findall(r"\b[\w+#.-]+\b", text)
    word_count = len(words)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    # 1. Impact Score (0-100)
    quantified_matches = re.findall(
        r"(?:\$\s?\d[\d,]*(?:\.\d+)?[kKmMbB]?|\b\d+(?:\.\d+)?\s?%|\b\d+x\b|\b\d+\+\s*(?:years|yrs|projects|users|clients|engineers|microservices|endpoints))",
        text,
        flags=re.IGNORECASE,
    )
    verb_hits = {
        verb for verb in IMPACT_ACTION_VERBS if re.search(rf"\b{re.escape(verb)}\b", lowered)
    }
    quant_points = min(50.0, len(quantified_matches) * 10.0)
    verb_points = min(50.0, len(verb_hits) * 6.5)
    impact_score = round(min(100.0, quant_points + verb_points), 1)

    # 2. Brevity Score (0-100)
    if word_count == 0:
        length_score = 0.0
    elif 250 <= word_count <= 750:
        length_score = 75.0
    elif word_count < 250:
        length_score = max(15.0, (word_count / 250.0) * 75.0)
    elif word_count <= 1200:
        length_score = max(35.0, 75.0 - ((word_count - 750) / 450.0) * 40.0)
    else:
        length_score = max(15.0, 35.0 - ((word_count - 1200) / 600.0) * 20.0)

    avg_words_per_line = (word_count / len(lines)) if lines else 0.0
    conciseness_bonus = 25.0 if 4.0 <= avg_words_per_line <= 16.0 else (15.0 if avg_words_per_line <= 24.0 else 8.0)
    brevity_score = round(min(100.0, length_score + conciseness_bonus), 1)

    # 3. Style Score (0-100)
    sections_found = sum(
        1
        for keywords in RESUME_SECTION_KEYWORDS.values()
        if any(re.search(rf"\b{re.escape(kw)}\b", lowered) for kw in keywords)
    )
    section_points = (sections_found / len(RESUME_SECTION_KEYWORDS)) * 45.0

    contact_hits = sum([
        parsed_nlp["candidate_name"] != "Unknown Candidate",
        parsed_nlp["candidate_email"] != "Not Found",
        parsed_nlp["candidate_phone"] != "Not Found",
    ])
    contact_points = (contact_hits / 3.0) * 30.0

    bullet_lines = sum(1 for ln in lines if re.match(r"^(?:[-*•▪◦]|\d+\.)\s+", ln))
    bullet_points = min(25.0, bullet_lines * 4.5)
    style_score = round(min(100.0, section_points + contact_points + bullet_points), 1)

    # 4. Soft Skills Score (0-100)
    matched_soft_skills = sorted({
        term for term in SOFT_SKILL_TERMS if re.search(rf"\b{re.escape(term)}\b", lowered)
    })
    soft_skills_score = round(min(100.0, 15.0 + len(matched_soft_skills) * 14.5) if matched_soft_skills else 15.0, 1)

    # Weighted Overall Talent Score
    overall_score = round(
        0.30 * impact_score
        + 0.20 * brevity_score
        + 0.25 * style_score
        + 0.25 * soft_skills_score,
        1,
    )

    if overall_score >= 80:
        tier = "Top Talent"
    elif overall_score >= 65:
        tier = "Strong Match"
    elif overall_score >= 45:
        tier = "Developing"
    else:
        tier = "Needs Review"

    # Actionable improvement recommendations
    recommendations: list[str] = []
    if impact_score < 70:
        recommendations.append("Add more quantified outcomes (%, $, latency/time savings) and strong action verbs.")
    if brevity_score < 70:
        recommendations.append("Target 250-750 words with concise bullet lines for optimal recruiter readability.")
    if style_score < 75:
        recommendations.append("Ensure clear section headers (Summary, Experience, Skills, Education), contact info, and bullet points.")
    if soft_skills_score < 65:
        recommendations.append("Highlight leadership, cross-functional collaboration, communication, and problem-solving examples.")
    if parsed_nlp["skill_count"] < 5:
        recommendations.append("List core technical tools explicitly so automated ATS/NLP matching captures full stack proficiency.")
    if not recommendations:
        recommendations.append("Well-balanced resume with strong metrics, structure, technical depth, and leadership signals.")

    return {
        "impact_score": impact_score,
        "brevity_score": brevity_score,
        "style_score": style_score,
        "soft_skills_score": soft_skills_score,
        "overall_score": overall_score,
        "tier": tier,
        "word_count": word_count,
        "matched_soft_skills": matched_soft_skills,
        "quantified_metrics_count": len(quantified_matches),
        "action_verbs_count": len(verb_hits),
        "recommendations": recommendations,
    }


# ---------------------------------------------------------------------------
# AWS Integration Layer (DynamoDB + SNS + IAM/STS) with Local Fallback
# ---------------------------------------------------------------------------

class TalentAIStorage:
    """
    Persistence & Event Dispatcher backed by Amazon DynamoDB, Amazon SNS, and AWS IAM/STS.
    Automatically supports local JSON persistence when AWS credentials or Boto3 are
    not configured in development/offline environments.
    """

    def __init__(self) -> None:
        self.aws_mode_config = os.getenv("AWS_MODE", "auto").strip().lower()
        self.region = os.getenv("AWS_REGION", "us-east-1").strip()
        self.users_table_name = os.getenv("DYNAMODB_USERS_TABLE", "TalentAI_Users").strip()
        self.candidates_table_name = os.getenv("DYNAMODB_CANDIDATES_TABLE", "TalentAI_Candidates").strip()
        self.logs_table_name = os.getenv("DYNAMODB_LOGS_TABLE", "TalentAI_ActivityLogs").strip()
        self.sns_topic_arn = os.getenv("SNS_TOPIC_ARN", "").strip()
        self.high_score_threshold = float(os.getenv("HIGH_SCORE_THRESHOLD", "75"))

        self.use_aws = False
        self.aws_status_message = "Local JSON Fallback Mode"
        self.iam_identity: dict[str, Any] = {"available": False, "arn": "Local Mode (No IAM Identity)"}
        self.dynamodb = None
        self.users_table = None
        self.candidates_table = None
        self.logs_table = None
        self.sns_client = None

        self._init_backend()
        self.ensure_demo_users()

    def _init_backend(self) -> None:
        """Initialize AWS Boto3 DynamoDB, SNS, and STS clients if enabled and reachable."""
        if self.aws_mode_config == "local":
            self.aws_status_message = "Local JSON Mode (AWS_MODE=local)"
            self._ensure_local_db()
            return

        if not BOTO3_AVAILABLE:
            if self.aws_mode_config == "aws":
                raise RuntimeError("AWS_MODE=aws requires boto3 to be installed.")
            self.aws_status_message = "Local JSON Fallback (boto3 not installed)"
            self._ensure_local_db()
            return

        try:
            sts_client = boto3.client("sts", region_name=self.region)
            identity = sts_client.get_caller_identity()
            self.iam_identity = {
                "available": True,
                "account": identity.get("Account", ""),
                "arn": identity.get("Arn", ""),
                "user_id": identity.get("UserId", ""),
            }

            self.dynamodb = boto3.resource("dynamodb", region_name=self.region)
            self.users_table = self.dynamodb.Table(self.users_table_name)
            self.candidates_table = self.dynamodb.Table(self.candidates_table_name)
            self.logs_table = self.dynamodb.Table(self.logs_table_name)

            # Verify DynamoDB tables exist
            self.users_table.load()
            self.candidates_table.load()
            self.logs_table.load()

            self.sns_client = boto3.client("sns", region_name=self.region)
            self.use_aws = True
            self.aws_status_message = f"Connected to AWS DynamoDB & SNS ({self.region})"
        except (NoCredentialsError, ClientError, BotoCoreError, Exception) as exc:
            if self.aws_mode_config == "aws":
                raise RuntimeError(f"Failed to connect to AWS services in AWS_MODE=aws: {exc}") from exc
            self.use_aws = False
            self.aws_status_message = f"Local JSON Fallback (AWS unavailable: {type(exc).__name__})"
            self._ensure_local_db()

    def _ensure_local_db(self) -> None:
        """Create local JSON file storage if it does not already exist."""
        if not LOCAL_DB_PATH.exists():
            initial = {"users": [], "candidates": [], "logs": []}
            LOCAL_DB_PATH.write_text(json.dumps(initial, indent=2), encoding="utf-8")

    def _read_local_db(self) -> dict[str, list[dict[str, Any]]]:
        self._ensure_local_db()
        try:
            return json.loads(LOCAL_DB_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"users": [], "candidates": [], "logs": []}

    def _write_local_db(self, data: dict[str, list[dict[str, Any]]]) -> None:
        LOCAL_DB_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # -- Users CRUD --

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        normalized = email.strip().lower()
        if self.use_aws:
            resp = self.users_table.scan(
                FilterExpression="email = :e",
                ExpressionAttributeValues={":e": normalized},
            )
            items = resp.get("Items", [])
            return from_dynamodb_item(items[0]) if items else None

        db = self._read_local_db()
        for user in db["users"]:
            if user.get("email", "").lower() == normalized:
                return user
        return None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        if self.use_aws:
            resp = self.users_table.get_item(Key={"user_id": user_id})
            item = resp.get("Item")
            return from_dynamodb_item(item) if item else None

        db = self._read_local_db()
        for user in db["users"]:
            if user.get("user_id") == user_id:
                return user
        return None

    def create_user(self, full_name: str, email: str, password: str, role: str = "user") -> dict[str, Any]:
        user_item = {
            "user_id": f"usr_{uuid.uuid4().hex[:12]}",
            "full_name": full_name.strip(),
            "email": email.strip().lower(),
            "password_hash": generate_password_hash(password),
            "role": role if role in {"admin", "user"} else "user",
            "created_at": utc_now_iso(),
        }
        if self.use_aws:
            self.users_table.put_item(Item=to_dynamodb_item(user_item))
        else:
            db = self._read_local_db()
            db["users"].append(user_item)
            self._write_local_db(db)
        return user_item

    def ensure_demo_users(self) -> None:
        """Seed beginner-friendly HR Admin and Standard User accounts if absent."""
        if not self.get_user_by_email("admin@talentai.io"):
            self.create_user("HR Admin", "admin@talentai.io", "Admin@123", role="admin")
        if not self.get_user_by_email("recruiter@talentai.io"):
            self.create_user("Standard User", "recruiter@talentai.io", "User@123", role="user")

    # -- Candidates CRUD --

    def save_candidate(self, candidate: dict[str, Any]) -> dict[str, Any]:
        if self.use_aws:
            self.candidates_table.put_item(Item=to_dynamodb_item(candidate))
        else:
            db = self._read_local_db()
            db["candidates"].append(candidate)
            self._write_local_db(db)
        return candidate

    def list_candidates(self, user_id: str | None = None, role: str = "user") -> list[dict[str, Any]]:
        if self.use_aws:
            items: list[dict[str, Any]] = []
            resp = self.candidates_table.scan()
            items.extend(resp.get("Items", []))
            while "LastEvaluatedKey" in resp:
                resp = self.candidates_table.scan(ExclusiveStartKey=resp["LastEvaluatedKey"])
                items.extend(resp.get("Items", []))
            candidates = [from_dynamodb_item(i) for i in items]
        else:
            candidates = list(self._read_local_db()["candidates"])

        if role != "admin" and user_id:
            candidates = [c for c in candidates if c.get("uploaded_by") == user_id]

        candidates.sort(key=lambda c: c.get("created_at", ""), reverse=True)
        return candidates

    def get_candidate(self, candidate_id: str) -> dict[str, Any] | None:
        if self.use_aws:
            resp = self.candidates_table.get_item(Key={"candidate_id": candidate_id})
            item = resp.get("Item")
            return from_dynamodb_item(item) if item else None

        for item in self._read_local_db()["candidates"]:
            if item.get("candidate_id") == candidate_id:
                return item
        return None

    def delete_candidate(self, candidate_id: str) -> bool:
        if self.use_aws:
            self.candidates_table.delete_item(Key={"candidate_id": candidate_id})
            return True

        db = self._read_local_db()
        before = len(db["candidates"])
        db["candidates"] = [c for c in db["candidates"] if c.get("candidate_id") != candidate_id]
        if len(db["candidates"]) < before:
            self._write_local_db(db)
            return True
        return False

    # -- Event Logging & Amazon SNS Notifications --

    def publish_sns_event(self, subject: str, payload: dict[str, Any]) -> str:
        """Publish a pipeline event to Amazon SNS when configured; return message ID."""
        if self.use_aws and self.sns_client and self.sns_topic_arn and "123456789012" not in self.sns_topic_arn:
            try:
                response = self.sns_client.publish(
                    TopicArn=self.sns_topic_arn,
                    Subject=subject[:100],
                    Message=json.dumps(payload, indent=2),
                )
                return response.get("MessageId", "sns-published")
            except (ClientError, BotoCoreError) as exc:
                return f"sns-error:{type(exc).__name__}"
        return f"local-sns-{uuid.uuid4().hex[:8]}"

    def log_event(
        self,
        event_type: str,
        user_id: str,
        user_email: str,
        details: str,
        candidate_id: str = "",
        sns_message_id: str = "",
    ) -> dict[str, Any]:
        log_item = {
            "log_id": f"log_{uuid.uuid4().hex[:12]}",
            "event_type": event_type,
            "candidate_id": candidate_id,
            "user_id": user_id,
            "user_email": user_email,
            "details": details,
            "sns_message_id": sns_message_id,
            "timestamp": utc_now_iso(),
        }
        if self.use_aws:
            self.logs_table.put_item(Item=to_dynamodb_item(log_item))
        else:
            db = self._read_local_db()
            db["logs"].append(log_item)
            self._write_local_db(db)
        return log_item

    def list_logs(self, user_id: str | None = None, role: str = "user", limit: int = 50) -> list[dict[str, Any]]:
        if self.use_aws:
            resp = self.logs_table.scan()
            logs = [from_dynamodb_item(i) for i in resp.get("Items", [])]
        else:
            logs = list(self._read_local_db()["logs"])

        if role != "admin" and user_id:
            logs = [lg for lg in logs if lg.get("user_id") == user_id]

        logs.sort(key=lambda lg: lg.get("timestamp", ""), reverse=True)
        return logs[:limit]


# ---------------------------------------------------------------------------
# Flask Application Setup & Decorators
# ---------------------------------------------------------------------------

app = Flask(__name__, template_folder="templates")
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = os.getenv("SECRET_KEY", "talentai-dev-secret-key-change-in-prod")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES

storage = TalentAIStorage()


def current_user() -> dict[str, Any] | None:
    """Return the logged-in user dictionary from session, or None."""
    if "user_id" not in session:
        return None
    return {
        "user_id": session["user_id"],
        "email": session.get("email", ""),
        "full_name": session.get("full_name", "User"),
        "role": session.get("role", "user"),
    }


def login_required(view_func):
    """Require an authenticated session for protected routes."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if not current_user():
            flash("Please sign in to access TalentAI.", "warning")
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)

    return wrapped


def admin_required(view_func):
    """Restrict access strictly to HR Admin users."""

    @wraps(view_func)
    def wrapped(*args, **kwargs):
        user = current_user()
        if not user:
            flash("Please sign in to continue.", "warning")
            return redirect(url_for("login"))
        if user["role"] != "admin":
            abort(403)
        return view_func(*args, **kwargs)

    return wrapped


@app.context_processor
def inject_globals() -> dict[str, Any]:
    """Expose user session and AWS pipeline mode to all Jinja templates."""
    return {
        "user": current_user(),
        "aws_status": storage.aws_status_message,
        "use_aws": storage.use_aws,
        "skills_vocabulary": TECHNICAL_SKILLS_VOCABULARY,
    }


@app.errorhandler(403)
def forbidden_error(_error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Access denied: insufficient role permissions."}), 403
    return render_template(
        "error.html",
        code=403,
        title="Access Restricted (403)",
        message="Your current role does not have permission to view this resource or export pipeline records.",
    ), 403


@app.errorhandler(404)
def not_found_error(_error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Resource not found."}), 404
    return render_template(
        "error.html",
        code=404,
        title="Record Not Found (404)",
        message="The requested candidate profile or page could not be located.",
    ), 404


# ---------------------------------------------------------------------------
# Event-Driven Resume Processing Pipeline Orchestrator
# ---------------------------------------------------------------------------

def run_talent_extraction_pipeline(
    filename: str,
    file_bytes: bytes,
    uploader: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """
    Execute the end-to-end event-driven resume processing pipeline:
      1. RESUME_UPLOADED   -> Validate file & generate candidate_id
      2. TEXT_EXTRACTED    -> PyPDF2 / python-docx / plain-text extraction
      3. NLP_PARSED        -> Regex extraction (Name, Email, Phone, 24 skills)
      4. CANDIDATE_SCORED  -> Impact, Brevity, Style, Soft Skills + Overall Score
      5. RECORD_PERSISTED  -> Save structured profile to DynamoDB / local store
      6. SNS_NOTIFIED      -> Publish event to Amazon SNS & write audit log
    """
    start_time = time.perf_counter()
    safe_name = secure_filename(filename) or f"resume.{get_file_extension(filename)}"
    file_ext = get_file_extension(safe_name)
    candidate_id = f"cand_{uuid.uuid4().hex[:12]}"
    events_trace: list[dict[str, str]] = []

    # Step 1: Validate Upload
    events_trace.append({
        "stage": "RESUME_UPLOADED",
        "detail": f"Accepted {safe_name} ({len(file_bytes):,} bytes)",
    })

    # Step 2: Multi-Format Text Extraction
    raw_text = extract_text_from_resume(file_bytes, file_ext)
    if not raw_text or len(raw_text.strip()) < 20:
        raise ValueError("Could not extract readable text from this file (minimum 20 characters required).")
    events_trace.append({
        "stage": "TEXT_EXTRACTED",
        "detail": f"Extracted {len(raw_text):,} characters via {file_ext.upper()} parser",
    })

    # Step 3: Regex NLP Parsing
    nlp_data = parse_resume_nlp(raw_text)
    events_trace.append({
        "stage": "NLP_PARSED",
        "detail": f"Identified {nlp_data['candidate_name']} with {nlp_data['skill_count']}/24 technical skills",
    })

    # Step 4: Multi-Dimensional Scoring
    scoring = score_resume(raw_text, nlp_data)
    events_trace.append({
        "stage": "CANDIDATE_SCORED",
        "detail": f"Overall Score: {scoring['overall_score']}/100 ({scoring['tier']})",
    })

    processing_ms = round((time.perf_counter() - start_time) * 1000, 2)

    candidate_record = {
        "candidate_id": candidate_id,
        "uploaded_by": uploader["user_id"],
        "uploader_name": uploader["full_name"],
        "uploader_email": uploader["email"],
        "filename": safe_name,
        "file_type": file_ext.upper(),
        "candidate_name": nlp_data["candidate_name"],
        "candidate_email": nlp_data["candidate_email"],
        "candidate_phone": nlp_data["candidate_phone"],
        "skills": nlp_data["skills"],
        "skill_count": nlp_data["skill_count"],
        "skill_coverage_pct": nlp_data["skill_coverage_pct"],
        "impact_score": scoring["impact_score"],
        "brevity_score": scoring["brevity_score"],
        "style_score": scoring["style_score"],
        "soft_skills_score": scoring["soft_skills_score"],
        "overall_score": scoring["overall_score"],
        "tier": scoring["tier"],
        "word_count": scoring["word_count"],
        "matched_soft_skills": scoring["matched_soft_skills"],
        "quantified_metrics_count": scoring["quantified_metrics_count"],
        "action_verbs_count": scoring["action_verbs_count"],
        "recommendations": scoring["recommendations"],
        "raw_text_preview": raw_text[:2500],
        "processing_ms": processing_ms,
        "pipeline_events": events_trace,
        "status": "PROCESSED",
        "created_at": utc_now_iso(),
    }

    # Step 5: Persist to DynamoDB (or local JSON fallback)
    storage.save_candidate(candidate_record)
    events_trace.append({
        "stage": "RECORD_PERSISTED",
        "detail": f"Saved {candidate_id} to {'DynamoDB' if storage.use_aws else 'Local Store'}",
    })

    # Step 6: Amazon SNS Event Notification + Activity Log
    is_high_score = scoring["overall_score"] >= storage.high_score_threshold
    sns_subject = (
        f"TalentAI High-Score Candidate Alert: {nlp_data['candidate_name']} ({scoring['overall_score']})"
        if is_high_score
        else f"TalentAI Resume Processed: {nlp_data['candidate_name']}"
    )
    sns_payload = {
        "event": "HIGH_SCORE_CANDIDATE" if is_high_score else "RESUME_PROCESSED",
        "candidate_id": candidate_id,
        "candidate_name": nlp_data["candidate_name"],
        "candidate_email": nlp_data["candidate_email"],
        "overall_score": scoring["overall_score"],
        "tier": scoring["tier"],
        "skills": nlp_data["skills"],
        "uploaded_by": uploader["email"],
        "timestamp": candidate_record["created_at"],
    }
    sns_message_id = storage.publish_sns_event(sns_subject, sns_payload)
    events_trace.append({
        "stage": "SNS_NOTIFICATION_SENT",
        "detail": f"Dispatched event ({sns_message_id}) in {processing_ms} ms",
    })

    storage.log_event(
        event_type="HIGH_SCORE_ALERT" if is_high_score else "RESUME_PROCESSED",
        candidate_id=candidate_id,
        user_id=uploader["user_id"],
        user_email=uploader["email"],
        details=f"Processed '{safe_name}' -> {nlp_data['candidate_name']} | Score: {scoring['overall_score']}/100 | Skills: {nlp_data['skill_count']}/24",
        sns_message_id=sns_message_id,
    )

    return candidate_record, events_trace


# ---------------------------------------------------------------------------
# Authentication Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    if current_user():
        return redirect(url_for("dashboard"))
    return redirect(url_for("login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user():
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = storage.get_user_by_email(email)

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["user_id"]
            session["email"] = user["email"]
            session["full_name"] = user["full_name"]
            session["role"] = user["role"]
            storage.log_event(
                event_type="USER_LOGIN",
                user_id=user["user_id"],
                user_email=user["email"],
                details=f"Signed in with role '{user['role']}'",
            )
            flash(f"Welcome back, {user['full_name']}!", "success")
            return redirect(url_for("dashboard"))

        flash("Invalid email or password. Please try again.", "error")

    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user():
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not full_name or not email or not password:
            flash("All fields are required.", "error")
            return render_template("register.html")

        if password != confirm_password:
            flash("Passwords do not match.", "error")
            return render_template("register.html")

        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "error")
            return render_template("register.html")

        if storage.get_user_by_email(email):
            flash("An account with that email already exists.", "error")
            return render_template("register.html")

        new_user = storage.create_user(full_name=full_name, email=email, password=password, role="user")
        storage.log_event(
            event_type="USER_REGISTERED",
            user_id=new_user["user_id"],
            user_email=new_user["email"],
            details="New standard user account registered.",
        )
        flash("Account created successfully! Please sign in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/logout")
def logout():
    user = current_user()
    if user:
        storage.log_event(
            event_type="USER_LOGOUT",
            user_id=user["user_id"],
            user_email=user["email"],
            details="User signed out.",
        )
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Dashboard, Upload, Candidate Detail, Architecture & CSV Export Routes
# ---------------------------------------------------------------------------

@app.route("/dashboard")
@login_required
def dashboard():
    user = current_user()
    candidates = storage.list_candidates(user_id=user["user_id"], role=user["role"])
    logs = storage.list_logs(user_id=user["user_id"], role=user["role"], limit=20)

    # Filter support via query params
    search_q = request.args.get("q", "").strip().lower()
    skill_filter = request.args.get("skill", "").strip()
    min_score_raw = request.args.get("min_score", "").strip()

    filtered = candidates
    if search_q:
        filtered = [
            c for c in filtered
            if search_q in c.get("candidate_name", "").lower()
            or search_q in c.get("candidate_email", "").lower()
            or search_q in c.get("filename", "").lower()
            or any(search_q in s.lower() for s in c.get("skills", []))
        ]
    if skill_filter:
        filtered = [c for c in filtered if skill_filter in c.get("skills", [])]
    if min_score_raw:
        try:
            min_score = float(min_score_raw)
            filtered = [c for c in filtered if float(c.get("overall_score", 0)) >= min_score]
        except ValueError:
            pass

    total_count = len(candidates)
    avg_score = round(sum(c["overall_score"] for c in candidates) / total_count, 1) if total_count else 0.0
    top_talent_count = sum(1 for c in candidates if c["overall_score"] >= 80)

    # Top skill frequency across visible candidates
    skill_freq: dict[str, int] = {}
    for c in candidates:
        for sk in c.get("skills", []):
            skill_freq[sk] = skill_freq.get(sk, 0) + 1
    top_skills = sorted(skill_freq.items(), key=lambda x: x[1], reverse=True)[:8]

    return render_template(
        "dashboard.html",
        candidates=filtered,
        total_count=total_count,
        filtered_count=len(filtered),
        avg_score=avg_score,
        top_talent_count=top_talent_count,
        top_skills=top_skills,
        logs=logs,
        search_q=search_q,
        skill_filter=skill_filter,
        min_score_raw=min_score_raw,
    )


@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload_resume():
    user = current_user()
    if request.method == "GET":
        return render_template("upload.html")

    wants_json = "application/json" in request.headers.get("Accept", "") or request.headers.get("X-Requested-With") == "XMLHttpRequest"

    if "resume" not in request.files:
        msg = "No resume file was provided."
        if wants_json:
            return jsonify({"error": msg}), 400
        flash(msg, "error")
        return redirect(url_for("upload_resume"))

    uploaded_file = request.files["resume"]
    if not uploaded_file.filename:
        msg = "Please select a PDF, DOCX, or TXT file before uploading."
        if wants_json:
            return jsonify({"error": msg}), 400
        flash(msg, "error")
        return redirect(url_for("upload_resume"))

    if not allowed_file(uploaded_file.filename):
        msg = "Unsupported file type. Allowed formats: PDF, DOCX, TXT."
        if wants_json:
            return jsonify({"error": msg}), 400
        flash(msg, "error")
        return redirect(url_for("upload_resume"))

    file_bytes = uploaded_file.read()
    if not file_bytes:
        msg = "The uploaded file is empty."
        if wants_json:
            return jsonify({"error": msg}), 400
        flash(msg, "error")
        return redirect(url_for("upload_resume"))

    try:
        candidate, events_trace = run_talent_extraction_pipeline(
            filename=uploaded_file.filename,
            file_bytes=file_bytes,
            uploader=user,
        )
    except Exception as exc:
        msg = f"Extraction pipeline error: {exc}"
        if wants_json:
            return jsonify({"error": msg}), 400
        flash(msg, "error")
        return redirect(url_for("upload_resume"))

    if wants_json:
        return jsonify({
            "message": "Resume processed successfully.",
            "candidate": candidate,
            "events": events_trace,
            "redirect_url": url_for("candidate_detail", candidate_id=candidate["candidate_id"]),
        }), 201

    flash(f"Successfully extracted & scored {candidate['candidate_name']} ({candidate['overall_score']}/100).", "success")
    return redirect(url_for("candidate_detail", candidate_id=candidate["candidate_id"]))


@app.route("/candidates/<candidate_id>")
@login_required
def candidate_detail(candidate_id: str):
    user = current_user()
    candidate = storage.get_candidate(candidate_id)
    if not candidate:
        abort(404)

    if user["role"] != "admin" and candidate.get("uploaded_by") != user["user_id"]:
        abort(403)

    all_logs = storage.list_logs(user_id=user["user_id"], role=user["role"], limit=50)
    candidate_logs = [lg for lg in all_logs if lg.get("candidate_id") == candidate_id]
    return render_template("candidate_detail.html", candidate=candidate, candidate_logs=candidate_logs)


@app.route("/candidates/<candidate_id>/delete", methods=["POST"])
@login_required
def delete_candidate(candidate_id: str):
    user = current_user()
    candidate = storage.get_candidate(candidate_id)
    if not candidate:
        abort(404)

    if user["role"] != "admin" and candidate.get("uploaded_by") != user["user_id"]:
        abort(403)

    storage.delete_candidate(candidate_id)
    storage.log_event(
        event_type="CANDIDATE_DELETED",
        candidate_id=candidate_id,
        user_id=user["user_id"],
        user_email=user["email"],
        details=f"Deleted candidate record '{candidate.get('candidate_name')}' ({candidate.get('filename')})",
    )
    flash("Candidate record deleted.", "info")
    return redirect(url_for("dashboard"))


@app.route("/export/csv")
@admin_required
def export_csv():
    """Export all extracted candidate records & scores as CSV (HR Admin only)."""
    user = current_user()
    candidates = storage.list_candidates(role="admin")

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Candidate ID",
        "Candidate Name",
        "Email",
        "Phone",
        "Overall Score",
        "Tier",
        "Impact Score",
        "Brevity Score",
        "Style Score",
        "Soft Skills Score",
        "Skill Count (of 24)",
        "Matched Technical Skills",
        "Word Count",
        "File Type",
        "Filename",
        "Uploaded By",
        "Processing Time (ms)",
        "Processed At (UTC)",
    ])

    for c in candidates:
        writer.writerow([
            c.get("candidate_id", ""),
            c.get("candidate_name", ""),
            c.get("candidate_email", ""),
            c.get("candidate_phone", ""),
            c.get("overall_score", 0),
            c.get("tier", ""),
            c.get("impact_score", 0),
            c.get("brevity_score", 0),
            c.get("style_score", 0),
            c.get("soft_skills_score", 0),
            c.get("skill_count", 0),
            "; ".join(c.get("skills", [])),
            c.get("word_count", 0),
            c.get("file_type", ""),
            c.get("filename", ""),
            c.get("uploader_email", ""),
            c.get("processing_ms", 0),
            c.get("created_at", ""),
        ])

    storage.log_event(
        event_type="CSV_EXPORTED",
        user_id=user["user_id"],
        user_email=user["email"],
        details=f"HR Admin exported {len(candidates)} candidate rows to CSV.",
    )

    csv_bytes = output.getvalue()
    filename = f"talentai_candidates_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}.csv"
    return Response(
        csv_bytes,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/architecture")
@login_required
def architecture():
    """Interactive overview of the Event-Driven Pipeline, DynamoDB Schema, IAM, and SNS."""
    aws_config = {
        "region": storage.region,
        "use_aws": storage.use_aws,
        "status_message": storage.aws_status_message,
        "iam_identity": storage.iam_identity,
        "tables": [
            {
                "name": storage.users_table_name,
                "partition_key": "user_id (String)",
                "purpose": "Stores user credentials, full names, and RBAC roles (admin / user).",
            },
            {
                "name": storage.candidates_table_name,
                "partition_key": "candidate_id (String)",
                "purpose": "Stores extracted resume contact info, 24-skill matches, and 4-dimension scores.",
            },
            {
                "name": storage.logs_table_name,
                "partition_key": "log_id (String)",
                "purpose": "Stores event-driven pipeline audit logs, timestamps, and SNS MessageIds.",
            },
        ],
        "sns_topic_arn": storage.sns_topic_arn or "Not Configured (Local Simulation)",
        "high_score_threshold": storage.high_score_threshold,
    }
    return render_template("architecture.html", aws_config=aws_config)


@app.route("/health")
def health():
    """Health check endpoint for Amazon EC2 / ALB / Nginx monitoring."""
    return jsonify({
        "status": "healthy",
        "service": "TalentAI Event-Driven Extraction Pipeline",
        "storage_backend": "dynamodb" if storage.use_aws else "local_json",
        "aws_status": storage.aws_status_message,
        "boto3_installed": BOTO3_AVAILABLE,
        "timestamp": utc_now_iso(),
    }), 200


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug_mode = os.getenv("FLASK_ENV", "development") == "development"
    app.run(host="0.0.0.0", port=port, debug=debug_mode)
