"""
Keyword-based estimates for the fields the ML "student" model doesn't predict
(sentiment, emotion, urgency, severity, business_impact, intent, theme). Used
only on ML-sourced rows (see ml_classifier_service.to_classification_result()),
where the alternative is a hardcoded constant that's identical for every row
regardless of what the feedback actually says.

This is deliberately NOT a trained model — no fitting, no accuracy claim, just
static substring matching — because the sentiment experiment (see conversation/
eval history) showed a TF-IDF + Logistic Regression model trained on ~400
GPT-labelled examples barely beat guessing the majority class (52% accuracy at
the same confidence bar that gets category to 83%). A keyword heuristic makes
no stronger claim than "at least related to the text," and callers must keep
treating it as unverified: dashboard_service.py still excludes every one of
these fields from aggregates for ML-sourced rows, and the frontend marks them
as estimates rather than confirmed judgments.
"""

import re

from app.prompts._shared.canonical_themes import CANONICAL_THEMES

POSITIVE_WORDS = [
    "love", "great", "awesome", "amazing", "excellent", "fantastic", "perfect",
    "helpful", "easy", "nice", "good", "happy", "thanks", "thank you",
    "wonderful", "impressive", "smooth", "delight", "works well", "finally makes sense",
]
NEGATIVE_WORDS = [
    "bad", "worst", "hate", "terrible", "awful", "broken", "crash", "bug",
    "slow", "confusing", "annoying", "frustrat", "angry", "furious", "disappoint",
    "fail", "issue", "problem", "can't", "cannot", "unable", "down", "lost",
    "lose", "error", "stuck", "useless", "doesn't work", "won't", "wont",
]

CRITICAL_URGENCY_KEYWORDS = [
    "data loss", "lost all my", "lost my data", "payment fail", "can't log in",
    "cannot log in", "account locked", "account lockout", "crashed", "crash",
]
HIGH_URGENCY_KEYWORDS = [
    "urgent", "asap", "immediately", "right now", "critical", "severe",
    "again", "every time", "every single time", "third time", "repeatedly", "keeps happening",
]

# Ordered severity/business_impact rungs, so a single urgency read maps to a
# consistent severity/impact — mirrors the pairings GPT itself used across
# classifier_prompt.py's few-shot examples (Critical->Blocker->High,
# High->Major->High, Medium->Moderate->Medium, Low->Minor->None).
URGENCY_TO_SEVERITY = {"Critical": "Blocker", "High": "Major", "Medium": "Moderate", "Low": "Minor"}
SEVERITY_TO_BUSINESS_IMPACT = {"Blocker": "High", "Major": "High", "Moderate": "Medium", "Minor": "None"}

CATEGORY_TO_INTENT = {
    "Bug": "Report Issue",
    "Feature Request": "Request Feature",
    "Question": "Ask Question",
    "Complaint": "Express Opinion",
    "Praise": "Express Opinion",
    "Other": "Express Opinion",
}

# Checked in order; first theme whose keyword appears in the text wins. Order puts
# unambiguous, high-signal keywords first (crash/bug, login, security) ahead of
# generic terms that show up as incidental nouns in unrelated reports — e.g. a
# crash report that happens to mention "invoice" should hit Reliability & Bugs,
# not Pricing & Billing just because that keyword list was checked first.
THEME_KEYWORDS: list[tuple[str, list[str]]] = [
    ("Reliability & Bugs", ["crash", "bug", "broken", "error", "glitch", "not working"]),
    ("Login & Authentication", ["login", "log in", "signed in", "sign in", "password", "authenticat", "2fa", "otp", "locked out"]),
    ("Security & Privacy", ["security", "privacy", "data leak", "breach", "gdpr", "encrypt"]),
    ("Performance & Speed", ["slow", "lag", "loading", "load time", "performance", "sluggish", "freeze", "freezing", "hang"]),
    ("Accessibility", ["accessib", "screen reader", "contrast", "aria", "keyboard navigation"]),
    ("Mobile App", ["android", "ios", "mobile app", "iphone", "app store", "play store"]),
    ("Integrations & API", ["api", "integrat", "webhook", "zapier", "third-party"]),
    ("Notifications", ["notification", "email alert", "push alert", "reminder"]),
    ("Search & Discovery", ["search", "filter results", "can't find", "discover"]),
    ("Onboarding", ["onboarding", "signup", "sign up", "getting started", "setup wizard", "tutorial"]),
    ("Customer Support", ["support team", "customer support", "help desk", "support ticket"]),
    ("Documentation & Help", ["documentation", "docs", "help article", "instructions unclear"]),
    ("Account Management", ["delete my account", "account settings", "profile settings", "deactivate account"]),
    ("Collaboration & Sharing", ["share", "collaborat", "invite team", "permissions"]),
    ("Reporting & Analytics", ["analytics", "report", "chart", "metrics"]),
    ("UI/UX & Design", ["ui", "ux", "design", "layout", "interface", "button", "dark mode", "font"]),
    ("Data Export/Import", ["export", "import", "csv", "download report", "upload file"]),
    ("Pricing & Billing", ["price", "pricing", "bill", "invoice", "subscription", "charge", "refund", "payment", "cost"]),
    ("Feature Request", ["please add", "would be nice", "feature request", "wish it had", "can you add"]),
]

# category is already a real, ML-predicted signal by the time the theme heuristic
# runs — use it to check the category-aligned theme first, ahead of the static
# order above, so e.g. a Bug report mentioning both "crash" and "invoice" doesn't
# depend on keyword-list ordering to land on Reliability & Bugs.
CATEGORY_THEME_PRIORITY = {"Bug": "Reliability & Bugs", "Feature Request": "Feature Request"}


def _compile(keywords: list[str]) -> re.Pattern:
    """
    Leading-word-boundary match: \\b right before the keyword so a short keyword
    can't fire from the middle of an unrelated longer word (e.g. "hang" inside
    "changes", "ui" inside "guide", "search" inside "research" — all real false
    positives seen from plain substring matching). No trailing \\b, since several
    keywords are deliberately word stems meant to catch multiple forms (e.g.
    "frustrat" -> frustrated/frustrating/frustration, "authenticat" -> authenticate
    /authentication) rather than a single exact word.
    """
    return re.compile(r"\b(?:" + "|".join(re.escape(kw) for kw in keywords) + r")")


def _count_hits(text: str, keywords: list[str]) -> int:
    return len(_compile(keywords).findall(text))


_POSITIVE_PATTERN = _compile(POSITIVE_WORDS)
_NEGATIVE_PATTERN = _compile(NEGATIVE_WORDS)
_CRITICAL_URGENCY_PATTERN = _compile(CRITICAL_URGENCY_KEYWORDS)
_HIGH_URGENCY_PATTERN = _compile(HIGH_URGENCY_KEYWORDS)
_THEME_PATTERNS = [(theme, _compile(keywords)) for theme, keywords in THEME_KEYWORDS]
_THEME_PATTERN_MAP = dict(_THEME_PATTERNS)


def _estimate_sentiment(text: str) -> str:
    pos = len(_POSITIVE_PATTERN.findall(text))
    neg = len(_NEGATIVE_PATTERN.findall(text))
    if pos >= 2 and neg >= 2:
        return "Mixed"
    if neg > pos:
        return "Negative"
    if pos > neg:
        return "Positive"
    return "Neutral"


def _estimate_emotion(text: str, sentiment: str, urgency: str) -> str:
    if sentiment == "Positive":
        return "Delight" if _count_hits(text, ["love", "amazing", "perfect", "fantastic"]) else "Satisfaction"
    if sentiment == "Negative":
        if urgency in ("Critical", "High") or _count_hits(text, ["angry", "furious"]):
            return "Anger"
        if _count_hits(text, ["confus"]):
            return "Confusion"
        if _count_hits(text, ["disappoint", "let down", "expected more"]):
            return "Disappointment"
        return "Frustration"
    return "Neutral"


def _estimate_urgency(text: str, sentiment: str, category: str) -> str:
    if _CRITICAL_URGENCY_PATTERN.search(text):
        return "Critical"
    if _HIGH_URGENCY_PATTERN.search(text):
        return "High"
    if sentiment == "Negative" and category in ("Bug", "Complaint"):
        return "Medium"
    return "Low"


def _estimate_theme(text: str, category: str) -> str:
    priority_theme = CATEGORY_THEME_PRIORITY.get(category)
    if priority_theme and _THEME_PATTERN_MAP[priority_theme].search(text):
        return priority_theme
    for theme, pattern in _THEME_PATTERNS:
        if pattern.search(text):
            return theme
    return "Other"


def estimate_fields(text: str, category: str) -> dict:
    """
    Best-effort, unverified estimate for every field the ML category model
    doesn't predict. Never raises — falls back to the neutral defaults on
    empty/unrecognized input, same as before this module existed.
    """
    normalized = re.sub(r"\s+", " ", (text or "").strip().lower())

    sentiment = _estimate_sentiment(normalized)
    urgency = _estimate_urgency(normalized, sentiment, category)
    emotion = _estimate_emotion(normalized, sentiment, urgency)
    severity = URGENCY_TO_SEVERITY[urgency]
    business_impact = SEVERITY_TO_BUSINESS_IMPACT[severity]
    theme = _estimate_theme(normalized, category)
    intent = CATEGORY_TO_INTENT.get(category, "Other")

    assert theme in CANONICAL_THEMES  # keyword table is a closed set by construction

    return {
        "sentiment": sentiment,
        "emotion": emotion,
        "urgency": urgency,
        "severity": severity,
        "business_impact": business_impact,
        "intent": intent,
        "theme": theme,
    }
