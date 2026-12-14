"""Rank spoken evidence, preserving the utterance that contains the requested value."""
import json
from pathlib import Path
import re
import unicodedata

RULES = json.loads(Path(__file__).with_name("search.json").read_text("utf-8"))
LEAD = .30


def neighbours(rows, i):
    row = rows[i]
    left = rows[i-1]["text"] if i and row["start"] - rows[i-1]["end"] <= 2.5 else ""
    right = rows[i+1]["text"] if i+1 < len(rows) and rows[i+1]["start"] - row["end"] <= 2.5 else ""
    return left, right


def normalize(s):
    return "".join(re.findall(r"[가-힣a-z0-9]", unicodedata.normalize("NFKC", s).lower()))


def grams(s):
    text = normalize(s)
    return {text[i:i+2] for i in range(len(text)-1)}


# Limit rules to units commonly requested in meetings. "언제" and "얼마나 오래"
# alone need not be answered with digits. The question may itself contain a value.
UNIT_QUERIES = (
    ("people", r"몇명|몇사람|몇분(?:께|이(?:오|가|참석|계)|이나참석|을초대)|총인원|인원(?:은|이)?얼마|인원수(?:가|는)?(?:얼마|알려)"),
    ("clock", r"몇시(?!간)|정확한시각"),
    ("hours", r"몇시간"),
    ("minutes", r"몇분|분단위로얼마"),
    ("times", r"몇번(?!째|버스|방|출구|페이지)|몇회(?!차)|횟수(?:가|는)?얼마"),
    ("pages", r"몇장(?!소)|몇페이지|몇쪽"),
    ("floor", r"몇층"),
    ("money", r"몇원|얼마에|얼마였|얼마야|얼마로|얼마를|얼마지|얼마인|얼마할|"
              r"(?:가격|금액|예산|비용|요금|경비|대금|돈|료|비).{0,7}(?:얼마|알려|정도|말해)|"
              r"(?:가격|금액|비용|요금|예산)(?:이|은|는)?(?:뭐|어떻게|얼마|$)|얼마$"),
)

LABELS = {"people": "인원", "clock": "시각", "hours": "시간", "minutes": "분 단위 시간",
          "times": "횟수", "pages": "분량", "floor": "층수", "money": "금액"}
KOR = r"(?:한두|두세|서너|너댓|대여섯|[한두세네]|다섯|여섯|일곱|여덟|아홉|열|스무|서른|마흔|쉰)"
NUM = r"(?:\d+(?:[.,]\d+)*|[일이삼사오육칠팔구십백천만억]+|(?:열|스물|서른|마흔)?" + KOR + r")"
NUMBER = r"(?:(?<![가-힣])" + NUM + r"|\d+(?:[.,]\d+)*)\s*"
UNITS = {
    "people": NUMBER + r"(?:명|사람|인(?!터|데|가|지|원|상|증)|분(?=이\s*(?:오|참석|계)|께))",
    "hours": NUMBER + r"시간|반\s*시간",
    "minutes": NUMBER + r"분(?!야|석|류|들|께|배|위기|리|이\s*(?:오|참석|계))|반\s*시간",
    "times": NUMBER + r"(?:번(?!째|역|지|호)|회(?!의|사|원|장|계|복))",
    "pages": NUMBER + r"(?:장(?!소|비|점)|쪽|페이지)",
    "floor": NUMBER + r"층",
    "clock": r"(?:(?:오전|오후|저녁|아침|밤)\s*)?" + NUMBER + r"시(?!간|작|험|설|키|장|스템)"
             r"(?:\s*(?:반|\d{1,2}\s*분))?|\b\d{1,2}:\d\d|정오|자정",
    "money": NUMBER + r"(?:[천만억]\s*)?(?:원|달러|엔(?!진)|유로|불)|\d+\s*(?:천|만|억)(?=\s|에|이|원|$)|"
             r"무료|공짜|무상|(?:돈|비용|요금|비가)\s*(?:안\s*들|들지\s*않|없)",
}
PATTERNS = {k: re.compile(v) for k, v in UNITS.items()}
CALENDAR = re.compile(r"(?:[월화수목금토일]\s*요일|(?:\d{1,2}\s*월\s*)?\d{1,2}\s*일(?!간)|"
                      r"내일|모레|오늘|이번\s*주|다음\s*주)(?:\s*(?:오전|오후|저녁|아침|밤))?")
PERSON = re.compile(r"제가|내가|저희|그분|친구|동료|가족|어머니|아버지|부모|선배|후배|사람들|분들|"
                    r"담당자|선생|교수|실장|팀장|조장|학생|조교|대표|매니저|직원|[가-힣]{2,5}\s*(?:님|씨)")


def requested_fact(query):
    q = normalize(query)
    for kind, rule in UNIT_QUERIES:
        if re.search(rule, q):
            return kind
    return None


def cue(text, kind):
    match = PATTERNS[kind].search(text) if kind else CALENDAR.search(text)
    return match.group(0).strip() if match else ""


def has_fact(text, kind):
    return not kind or bool(cue(text, kind))


def rank(rows, query, scores, rules=RULES):
    n = len(rows)
    q = grams(query)
    person = re.search(r"누가|누구|어떤분", normalize(query))
    fact = requested_fact(query)
    candidates = []
    for i, row in enumerate(rows):
        text = row["text"]
        evidence = cue(text, fact)
        if fact and not evidence:
            continue
        weight = rules["context"]
        overlap = len(grams(text) & q) / max(1, len(q))
        score = (1-weight)*float(scores[i]) + weight*float(scores[n+i]) + rules["lexical"]*overlap
        if fact:
            # Do not turn a weak, unrelated number into an answer. A short response
            # can inherit limited support from a preceding spoken question.
            if i and len(normalize(text)) <= 12 and neighbours(rows, i)[0]:
                score = max(score, .57*score + .43*float(scores[i-1]))
            if score < rules["value_floor"]:
                continue
            score += rules["fact_bonus"]
        if text.rstrip().endswith(("?", "？")):
            score -= rules["question_penalty"]
        if person and not PERSON.search(text):
            score -= rules["person_penalty"]
        if len(normalize(text)) < 3 and not fact:
            score -= .04
        candidates.append((score, i, evidence))
    chosen = []
    for score, i, evidence in sorted(candidates, reverse=True):
        if score < rules["threshold"] or (chosen and chosen[0]["score"] - score > rules["margin"]):
            break
        r = rows[i]
        if any(normalize(x["text"]) == normalize(r["text"]) for x in chosen):
            continue
        left, right = neighbours(rows, i)
        chosen.append(dict(segment_id=r["id"], start=r["start"], end=r["end"], text=r["text"],
                           playback_start=round(max(0, r["start"]-LEAD), 3), cue=evidence,
                           context_before=left, context_after=right, score=round(score, 5)))
        if len(chosen) == 3:
            break
    return chosen
