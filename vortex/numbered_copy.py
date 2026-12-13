"""X-ready editorial copy for the 32 approved numbered production editions."""
import re
from .telegram_copy import LIMIT, character_count

# Stable edition keys; the graphics retain their original numbers.
TOPICS = {
    "elite": ("ELITE FPL PICKS", "FPLTips", "Compare minutes, fixtures and price before buying."),
    "daily_stats": ("FPL STATS OF THE WEEK", "FPLStats", "Check whether the player started and kept the same role."),
    "form-minutes-targets": ("FORM & MINUTES WATCH", "FPLTransfers", "Prioritise secure minutes before chasing form."),
    "notebook-xg": ("EXPECTED GOALS", "ExpectedGoals", "xG measures chance quality, not guaranteed goals."),
    "notebook-defcon": ("DEFENSIVE CONTRIBUTIONS", "DEFCON", "Check minutes and distance from the points threshold."),
    "notebook-game-state": ("GAME STATE", "FPLStats", "Use game-state context when comparing players."),
    "notebook-opponent-exploit": ("OPPONENT EXPLOIT MATRIX", "FPLTips", "Check opponents and minutes before transferring."),
    "notebook-chip-strategy": ("CHIP STRATEGY", "FPLChips", "Plan around your own squad and the deadline."),
    "wildcard-pitch": ("WILDCARD DRAFT", "Wildcard", "Check your budget and late team news before activating."),
    "free-hit-pitch": ("FREE HIT DRAFT", "FreeHit", "Check team news before locking your one-week squad."),
    "migrated-confirmed-price": ("PRICE CHANGES | LAST 24H", "FPLPriceChanges", "Recheck your transfer budget; don't sell on price alone."),
    "price-prediction": ("PRICE CHANGE WATCH", "FPLPriceChanges", "Threshold progress is not probability."),
    "news-rotation-planner": ("ROTATION PLANNER", "FPLFixtures", "Check home and away fixtures before rotating."),
    "mini-league-buy-hold": ("BUY vs HOLD", "FPLTransfers", "Compare your starter over three games before taking a hit."),
    "wed-fixture-guide": ("FIXTURE GUIDE", "FPLFixtures", "FDR is fixture difficulty, not a points prediction."),
    "wed-most-sold": ("MOST SOLD PLAYERS", "FPLTransfers", "Check injury news before joining the sell-off."),
    "wed-team-desk": ("TEAM DECISION DESK", "FPLTips", "Compare roles and fixtures before investing."),
    "thu-ball-box": ("BALL & BOX ANALYSIS", "FPLMidfielders", "Check box touches per start before chasing a haul."),
    "thu-bonus": ("BONUS MAGNETS", "FPLBonus", "Break close calls on minutes first, then bonus."),
    "thu-goalkeepers": ("GOALKEEPER WATCH", "FPLGoalkeepers", "Check save volume when clean sheets look unlikely."),
    "thu-injuries": ("INJURIES & AVAILABILITY", "FPLTeamNews", "Check confirmed team news before the deadline."),
    "thu-transfer-decisions": ("TRANSFER DECISIONS", "FPLTransfers", "Check how many starts the move could gain."),
    "fri-season-against": ("OPPOSITION ANALYSIS", "FPLStats", "Check if the same attacker still starts in that role."),
    "fri-fh-spotlight": ("FREE HIT SPOTLIGHT", "FreeHit", "Projected points are not guaranteed."),
    "fri-transfer-radar": ("TRANSFER RADAR", "FPLTransfers", "Check minutes and team news before buying."),
    "fri-fixture-run": ("FIXTURE RUN", "FPLFixtures", "FDR and projected points are not guarantees."),
    "fri-keeper-spotlight": ("GOALKEEPER SPOTLIGHT", "FPLGoalkeepers", "Balance save potential with clean-sheet prospects."),
    "confirmed-transfer-desk": ("CONFIRMED TRANSFERS", "FPLTransfers", "Check FPL availability and roles before buying."),
    "deadline-market-forecast": ("DEADLINE MARKET FORECAST", "FPLPredictions", "Market projections are not guaranteed outcomes."),
    "sun-defcon-attack": ("DEFCON & ATTACK", "FPLDefenders", "Compare attacking and defensive routes to points."),
    "sun-suspension-watch": ("SUSPENSION WATCH", "FPLTeamNews", "One booking away is not the same as suspended."),
    "sun-rank-climb": ("RANK CLIMB", "FPLTips", "Save a transfer if the easier run starts later."),
}

def edition_for(identity):
    for prefix, key in (("daily-price-confirmed-", "migrated-confirmed-price"),
                        ("daily-price-warning-", "price-prediction"),
                        ("rotation:", "news-rotation-planner"),
                        ("transfer-desk:", "confirmed-transfer-desk"),
                        ("market-vortex:", "deadline-market-forecast")):
        if identity.startswith(prefix):
            return key
    return next((part for part in identity.split(":") if part in TOPICS), None)

_NUMBER = re.compile(r"^\s*(?:#?\d+/\d+)\s*[•·|:\-–—]?\s*")
_TAG = re.compile(r"(?<![\w/])#[\w]+")
_PROMO = re.compile(r"(?i)\b(?:follow\s+(?:@FPLVORTEXM|FPL\s*VORTEX|https?://(?:www\.)?x\.com/FPLVORTEXM))[^.!?\n]*(?:[.!?]|$)")
_SELF_LINK = re.compile(r"(?i)https?://(?:www\.)?(?:x|twitter)\.com/FPLVORTEXM/?")

def manager_copy(identity, caption, gameweek=None):
    key = edition_for(identity)
    if key is None or key in {"migrated-confirmed-price", "price-prediction", "fri-fh-spotlight"}:
        # Price captions already have dedicated copy; preserve the explicitly
        # approved exact one-off Free Hit caption and unrelated posts.
        return caption
    title, tag, advice = TOPICS[key]
    gw = re.search(r"\bGW\s*(\d{1,2})\b", caption, flags=re.I)
    week = int(gw.group(1)) if gw else gameweek
    heading = (f"GW{week} " if type(week) is int and 1 <= week <= 38 else "") + title
    cleaned = _SELF_LINK.sub("", _PROMO.sub("", caption))
    lines = [_NUMBER.sub("", _TAG.sub("", line)).strip(" |•·") for line in cleaned.splitlines()]
    lines = [line for line in lines if line.strip()]
    # Keep verified source statements, including single-line notebook copy.
    # Remove only a redundant heading with no numeric or sentence-level facts.
    if len(lines) > 1 and len(lines[0]) < 85 and not re.search(r"[.!?]|\b\d+(?:\.\d+)?%", lines[0]):
        first = re.sub(r"[^a-z0-9]", "", lines[0].lower())
        label = re.sub(r"[^a-z0-9]", "", title.lower())
        if label in first:
            lines.pop(0)
    body = " ".join(" ".join(lines).split())
    tags = f"#FPL #{tag} #FantasyPremierLeague"
    full = f"{heading}\n\n{body}\n\n{tags}"
    if character_count(full) <= LIMIT and re.search(r"\b(check|compare|prioriti[sz]e|before|consider|not|could|hold|buy|sell)\b", body, re.I):
        return full
    # Reserve space for the decision prompt. Retain only complete source
    # sentences or complete source lines; never manufacture statistics.
    budget = LIMIT - character_count(f"{heading}\n\n {advice}\n\n{tags}")
    facts = []
    for line in lines:
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            sentence = sentence.strip()
            if not sentence or sentence.endswith("?"):
                continue
            if character_count(" ".join([*facts, sentence])) <= budget:
                facts.append(sentence)
    if not facts:
        # A shorter honest source excerpt is preferable to a fabricated fact.
        # Keep whole words; mark incomplete excerpts explicitly.
        words = []
        for word in body.split():
            if character_count(" ".join([*words, word]) + "…") > budget:
                break
            words.append(word)
        if words:
            facts.append(" ".join(words) + "…")
    return f"{heading}\n\n{' '.join(facts + [advice])}\n\n{tags}"
