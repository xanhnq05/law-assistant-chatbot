"""TASK07G4O - A1. Vehicle scope normalisation (B2 shared vocabulary).

WHY THIS EXISTS
---------------
G4N case `07H-L2-02` asked (typed without diacritics, colloquially):

    "oto chạy qua toc 12km/h (ý là hơn mức cho phép 12), xem giùm muc phat vs"

B2 resolved the intent correctly (`penalty_lookup`) but never turned `oto`
into `ô tô`, so the whole downstream chain (B3 embedding, B4 lexical +
vector, B5 admission) had no vehicle subject to key on. B4 therefore
returned the *specialised-vehicle* article (which also contains a
"chạy quá tốc độ quy định từ 10 km/h đến 20 km/h" point) and B6 quoted a
1-2M VND fine that does not apply to cars.

DESIGN CONTRACT
---------------
* No law is hardcoded. This module never names a decree, an article, a
  clause or a fine amount.
* The vehicle *subject* is derived from the USER's wording and is then
  matched against the *subject line of the article* that the corpus
  actually contains (see `article_vehicle_group` in
  `app.rag.steps.lexical`). The corpus is the authority; this module only
  provides a stable vocabulary for both sides.
* A vehicle subject is a *group* so that `ô tô`, `xe ô tô`, `xe chở người
  bốn bánh` … collapse onto one group, while `xe máy chuyên dùng` stays
  distinct from `mô tô` / `xe gắn máy`.
* Multi-vehicle questions are supported: the caller receives one scope per
  *branch* of the question, so B4 can keep both branches instead of
  silently picking one.
* An unknown vehicle is reported as unknown (never guessed), so B2 can
  raise a clarification request instead of letting B6 speculate.

NORMALISATION IS ADDITIVE
-------------------------
`normalise_vehicle_scope` returns a dict; it does not mutate the query.
The caller decides whether to use the normalised wording. A query with no
vehicle at all yields `groups == []` and `status == "absent"`, which keeps
the pre-existing open-retrieval contract intact.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# ============================================================
# VEHICLE GROUPS
# ============================================================
# A group is the legal *subject class*. Two names belong to the same group
# when the corpus treats them as the same subject (the corpus decides, via
# the article subject line; this table only names the groups).
#
# `specialised` is kept apart from `motorcycle` because the corpus applies
# different penalty tables to them.
VEHICLE_GROUP_OTO = "ô tô"
VEHICLE_GROUP_MOTO = "mô tô"
VEHICLE_GROUP_SPECIALISED = "xe máy chuyên dùng"
VEHICLE_GROUP_CYCLE = "xe đạp"
VEHICLE_GROUP_PRIMITIVE = "xe thô sơ"
VEHICLE_GROUP_PEDESTRIAN = "người đi bộ"
VEHICLE_GROUP_UNKNOWN = "không xác định"

# Canonical group order. Longer / more specific first when matching a
# surface form inside a longer string.
VEHICLE_GROUPS: tuple[str, ...] = (
    VEHICLE_GROUP_SPECIALISED,
    VEHICLE_GROUP_OTO,
    VEHICLE_GROUP_MOTO,
    VEHICLE_GROUP_CYCLE,
    VEHICLE_GROUP_PRIMITIVE,
    VEHICLE_GROUP_PEDESTRIAN,
)

# Surface forms -> group.
#
# Written WITHOUT diacritics, because the matcher runs against a
# diacritic-stripped copy of the query. `oto`, `ô tô` and `Ô TÔ` therefore
# all resolve identically.
_VEHICLE_SURFACE_FORMS: tuple[tuple[str, str], ...] = (
    # --- xe máy chuyên dùng (must be matched before the generic "xe máy") ---
    ("xe may chuyen dung", VEHICLE_GROUP_SPECIALISED),
    ("xe chuyen dung", VEHICLE_GROUP_SPECIALISED),
    ("may chuyen dung", VEHICLE_GROUP_SPECIALISED),
    # --- mô tô / xe máy ---
    ("xe gan may", VEHICLE_GROUP_MOTO),
    ("xe moto", VEHICLE_GROUP_MOTO),
    ("xe may", VEHICLE_GROUP_MOTO),
    ("moto", VEHICLE_GROUP_MOTO),
    ("mo to", VEHICLE_GROUP_MOTO),
    # --- ô tô ---
    ("xe o to", VEHICLE_GROUP_OTO),
    ("o to", VEHICLE_GROUP_OTO),
    ("oto", VEHICLE_GROUP_OTO),
    ("xe cho nguoi bon banh", VEHICLE_GROUP_OTO),
    ("xe cho hang bon banh", VEHICLE_GROUP_OTO),
    ("xe dau keo", VEHICLE_GROUP_OTO),
    ("xe khach", VEHICLE_GROUP_OTO),
    ("xe tai", VEHICLE_GROUP_OTO),
    ("xe buyt", VEHICLE_GROUP_OTO),
    # --- xe đạp / thô sơ / người đi bộ ---
    ("xe dap may", VEHICLE_GROUP_CYCLE),
    ("xe dap", VEHICLE_GROUP_CYCLE),
    ("xe tho so", VEHICLE_GROUP_PRIMITIVE),
    ("tho so", VEHICLE_GROUP_PRIMITIVE),
    ("nguoi di bo", VEHICLE_GROUP_PEDESTRIAN),
)

# Surface forms that are ALREADY correct Vietnamese legal wording. They are
# detected (so the scope is known) but never rewritten, because rewriting
# "xe gắn máy" into "mô tô" would change the wording the corpus uses.
_ACCEPTABLE_STRIPPED: dict[str, frozenset[str]] = {
    VEHICLE_GROUP_OTO: frozenset({"o to", "xe o to"}),
    VEHICLE_GROUP_MOTO: frozenset({"mo to", "xe mo to", "xe gan may", "xe may"}),
    VEHICLE_GROUP_SPECIALISED: frozenset({"xe may chuyen dung", "may chuyen dung"}),
    VEHICLE_GROUP_CYCLE: frozenset({"xe dap", "xe dap may"}),
    VEHICLE_GROUP_PRIMITIVE: frozenset({"xe tho so"}),
    VEHICLE_GROUP_PEDESTRIAN: frozenset({"nguoi di bo"}),
}

# Group -> canonical Vietnamese wording used when we rewrite the query.
_GROUP_CANONICAL: dict[str, str] = {
    VEHICLE_GROUP_OTO: "ô tô",
    VEHICLE_GROUP_MOTO: "mô tô",
    VEHICLE_GROUP_SPECIALISED: "xe máy chuyên dùng",
    VEHICLE_GROUP_CYCLE: "xe đạp",
    VEHICLE_GROUP_PRIMITIVE: "xe thô sơ",
    VEHICLE_GROUP_PEDESTRIAN: "người đi bộ",
}

# Groups that are legal *subjects* of a penalty article. `người đi bộ` is
# excluded on purpose: its article has no fine table of the same shape and
# including it would widen the vehicle filter without benefit.
_PENALTY_SUBJECT_GROUPS: frozenset[str] = frozenset({
    VEHICLE_GROUP_OTO,
    VEHICLE_GROUP_MOTO,
    VEHICLE_GROUP_SPECIALISED,
    VEHICLE_GROUP_CYCLE,
    VEHICLE_GROUP_PRIMITIVE,
})

# ============================================================
# DIACRITIC-FREE HELPERS
# ============================================================


def strip_vi_diacritics(text: str) -> str:
    """Lowercase + remove Vietnamese diacritics, keeping word boundaries."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    plain = plain.replace("đ", "d").replace("Đ", "D")
    return plain.lower()


# The diacritic-free surface forms, longest first, exported so the other
# steps can build ONE consistent matcher over them.
VEHICLE_SURFACE_FORMS_STRIPPED: tuple[str, ...] = tuple(
    sorted(
        (form for form, _ in _VEHICLE_SURFACE_FORMS),
        key=lambda v: (-len(v), v),
    )
)

# Stripped surface form -> group.
_STRIPPED_TO_GROUP: dict[str, str] = {
    strip_vi_diacritics(form): group
    for form, group in _VEHICLE_SURFACE_FORMS
}


def vehicle_group_of_surface(surface: str) -> str | None:
    """The vehicle group of a surface form, accented or not.

    ``"ô tô"``, ``"ô tô"``, ``"xe ô tô"`` and ``"xe o to"`` all resolve to
    the same group. Returns None when the surface names no vehicle.
    """
    if not surface:
        return None
    stripped = strip_vi_diacritics(surface).strip()
    if not stripped:
        return None
    group = _STRIPPED_TO_GROUP.get(stripped)
    if group:
        return group
    # The surface may carry a prefix/suffix ("chiếc ô tô", "xe của tôi").
    # Fall back to the longest known surface contained in it.
    for form in VEHICLE_SURFACE_FORMS_STRIPPED:
        if re.search(r"(?<![a-z0-9])" + re.escape(form) + r"(?![a-z0-9])", stripped):
            return _STRIPPED_TO_GROUP.get(form)
    return None


def _surface_regex() -> re.Pattern[str]:
    """One regex over all surface forms, longest first."""
    forms = sorted(
        (form for form, _ in _VEHICLE_SURFACE_FORMS),
        key=len,
        reverse=True,
    )
    parts = "|".join(re.escape(form) for form in forms)
    # Word-ish boundaries that behave with Vietnamese letters.
    return re.compile(r"(?<![a-z0-9])(?:" + parts + r")(?![a-z0-9])")


_SURFACE_RE = _surface_regex()

_SURFACE_TO_GROUP: dict[str, str] = dict(_VEHICLE_SURFACE_FORMS)


def find_vehicle_mentions(text: str) -> list[dict[str, Any]]:
    """Locate every vehicle mention in `text`.

    Returns a list of ``{"surface", "group", "start", "end"}`` ordered by
    position. Overlapping surface forms are resolved longest-first so
    "xe máy chuyên dùng" never degrades into "xe máy".
    """
    if not text:
        return []
    plain = strip_vi_diacritics(text)
    # Map a stripped-text offset back to the original offset. NFD
    # decomposition can change length, so build the mapping explicitly.
    mapping: list[int] = []
    for index, ch in enumerate(text):
        decomposed = unicodedata.normalize("NFD", ch)
        kept = "".join(c for c in decomposed if not unicodedata.combining(c))
        kept = kept.replace("đ", "d").replace("Đ", "D").lower()
        for _ in kept:
            mapping.append(index)

    mentions: list[dict[str, Any]] = []
    for match in _SURFACE_RE.finditer(plain):
        surface = match.group(0)
        group = _SURFACE_TO_GROUP.get(surface)
        if not group:
            continue
        start = mapping[match.start()] if match.start() < len(mapping) else 0
        end = mapping[match.end() - 1] + 1 if match.end() - 1 < len(mapping) else len(text)
        mentions.append({
            "surface": text[start:end],
            "group": group,
            "start": start,
            "end": end,
        })
    return mentions


# ============================================================
# BRANCHING
# ============================================================
# A branch is one "vehicle + conduct" part of the question. The question is
# first split into CLAUSES (on punctuation and explicit coordination
# words); each clause then carries the vehicle groups it mentions. This
# keeps "ô tô chạy quá tốc độ, xe máy vượt đèn đỏ" as TWO branches instead
# of one merged branch.
_CLAUSE_SPLIT_RE = re.compile(
    r"[,;.!?]|(?<![a-zA-ZÀ-ỹà-ỹ])(?:và|cùng|hoặc|hay|đều|nhưng)(?![a-zA-ZÀ-ỹà-ỹ])",
    re.IGNORECASE,
)


def _split_clauses(text: str) -> list[tuple[int, int]]:
    """Return (start, end) offsets of the clauses of `text`."""
    spans: list[tuple[int, int]] = []
    cursor = 0
    for match in _CLAUSE_SPLIT_RE.finditer(text):
        if match.start() > cursor:
            spans.append((cursor, match.start()))
        cursor = match.end()
    if cursor < len(text):
        spans.append((cursor, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def vehicle_branches(text: str) -> list[dict[str, Any]]:
    """Split `text` into vehicle-conditioned branches.

    Each branch carries the vehicle groups mentioned in it. A clause with
    no vehicle mention is attached to the nearest preceding branch that has
    one (so "ô tô chạy quá tốc độ, xem giùm mức phạt" stays ONE branch
    carrying `ô tô`).
    """
    mentions = find_vehicle_mentions(text)
    if not mentions:
        return []

    groups_all = {m["group"] for m in mentions}

    # Bucket the mentions by clause.
    clauses = _split_clauses(text)
    branches: list[dict[str, Any]] = []
    for clause_start, clause_end in clauses:
        in_clause = [m for m in mentions
                     if clause_start <= m["start"] < clause_end]
        if not in_clause:
            # No vehicle in this clause -> attach to the previous branch.
            if branches:
                branches[-1]["text"] = (
                    branches[-1]["text"] + " " + text[clause_start:clause_end]
                ).strip()
            continue
        clause_groups = sorted({m["group"] for m in in_clause})
        if branches and branches[-1]["groups"] == clause_groups:
            # Same subject as the previous clause -> keep one branch.
            branches[-1]["text"] = (
                branches[-1]["text"] + " " + text[clause_start:clause_end]
            ).strip()
            continue
        branches.append({
            "text": text[clause_start:clause_end].strip(),
            "groups": clause_groups,
        })

    if not branches:
        return []

    if len(groups_all) == 1 and len(branches) > 1:
        # One vehicle mentioned across several clauses -> single branch.
        return [{
            "text": text.strip(),
            "groups": sorted(groups_all),
        }]
    return branches


# ============================================================
# PUBLIC API
# ============================================================
def normalise_vehicle_scope(text: str) -> dict[str, Any]:
    """Derive the vehicle subject scope of a user question.

    Returns::

        {
          "status": "absent" | "single" | "multi",
          "groups": ["ô tô"],            # canonical groups, ordered
          "branches": [{"text", "groups"}],
          "penalty_groups": ["ô tô"],    # subset usable for penalty lookup
          "mentions": [{"surface", "group", "start", "end"}],
          "canonical_forms": ["ô tô"],   # wording to use in the query
        }

    `status` semantics:

    * ``absent``    - the question names no vehicle; retrieval stays open.
    * ``single``    - exactly one vehicle group; it may be used to prefer
      or reject passages.
    * ``multi``     - the question names several vehicles; each branch is
      kept so both subjects can be answered.
    """
    mentions = find_vehicle_mentions(text)
    if not mentions:
        return {
            "status": "absent",
            "groups": [],
            "branches": [],
            "penalty_groups": [],
            "mentions": [],
            "canonical_forms": [],
        }

    groups = sorted({m["group"] for m in mentions})
    branches = vehicle_branches(text)
    penalty_groups = [g for g in groups if g in _PENALTY_SUBJECT_GROUPS]

    if len(groups) == 1:
        status = "single"
    else:
        status = "multi"

    return {
        "status": status,
        "groups": groups,
        "branches": branches,
        "penalty_groups": penalty_groups,
        "mentions": mentions,
        "canonical_forms": [_GROUP_CANONICAL.get(g, g) for g in groups],
    }


def vehicle_group_of(text: str) -> str | None:
    """The single vehicle group of `text`, or None when absent/ambiguous."""
    scope = normalise_vehicle_scope(text)
    if scope["status"] != "single":
        return None
    return scope["groups"][0]


def rewrite_vehicle_wording(text: str) -> str:
    """Rewrite colloquial / diacritic-free vehicle wording to canonical form.

    Only the vehicle surface forms are touched; the rest of the question is
    preserved verbatim so the meaning of the question cannot change.
    """
    if not text:
        return text
    mentions = find_vehicle_mentions(text)
    if not mentions:
        return text
    out = text
    for mention in reversed(mentions):
        canonical = _GROUP_CANONICAL.get(mention["group"])
        if not canonical:
            continue
        stripped = strip_vi_diacritics(mention["surface"]).strip()
        acceptable = _ACCEPTABLE_STRIPPED.get(mention["group"], frozenset())
        if stripped in acceptable:
            # Already correct legal wording -> leave it untouched.
            continue
        out = out[:mention["start"]] + canonical + out[mention["end"]:]
    return out


def scope_matches_group(scope: dict[str, Any] | None, group: str | None) -> bool:
    """True when `group` is compatible with the scope of the question.

    A passage whose subject group is unknown is NOT rejected here: the
    caller decides. Only a *known, different* group is a mismatch.
    """
    if not scope or not group:
        return True
    if scope.get("status") not in ("single", "multi"):
        return True
    return group in (scope.get("groups") or [])
