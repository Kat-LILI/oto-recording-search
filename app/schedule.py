"""Korean time evidence. Keep cited spans verbatim; do not infer an agreed date."""
import re

from .retrieval import LEAD, normalize, neighbours, requested_fact

# Only broad requests bypass semantic retrieval. Keep questions about the
# owner, place or other specific topics on the normal E5 path.
_TOPIC = r"(?:일정|스케줄|스케쥴|약속|날짜|요일|시각|시간대|시간|날자|미팅|회의일정|회의시간)"
_CHANGE = r"(?:취소된|변경된|변경|취소|연기된|연기|수정|바뀐|바꾼|미뤄진|바뀌었)"
_DUE = r"(?:마감기한|마감일?|기한|제출일|데드라인|제출기한|제출마감일?)"
_TAIL = re.compile(
    r"(?:이랑|하고|이나|무슨|에대해서?|에대한|에관한|랑|거|관련해서|관련된?|대화|내용|발언|대목|언급|얘기|이야기|정리|"
    r"한것들?|부분|표현|들이?|중에서|중에|중|언제까지|언제였지|언제였어|언제|몇일|며칠|어떻게됐어|어떻게돼요|인가요|인가|이야|야|어떻게돼|어떻게되나요|"
    r"모아보기|모아서|모아|보고싶다|보고싶어요|보고싶어|찾고싶어|찾아|보여|알려|말해|"
    r"정리해|주세요|줘요?|공유해|있는|있어|나온|나오는|것들?|다|전부|모두|전체|한번에|"
    r"좀|위주로|들|에|을|를|는|은|이|가|과|와|로|만|해|있나|볼래|보기|싶다|싶어|뭐야|있었어)"
)


def intent(question):
    q = normalize(question)
    if not q or requested_fact(q):
        return None
    q = re.sub(r"^(?:(?:이번|이)?(?:회의|통화|녹음|대화)에서|전체|모든|우리|혹시|내(?=일정|약속|스케줄))", "", q, count=1)
    if q == "취소된회의":
        return "cancel"
    kinds = []
    words = []
    while q:
        for key, pattern in (("due", _DUE), ("change", _CHANGE), ("all", _TOPIC)):
            m = re.match(pattern, q)
            if m:
                kinds.append(key)
                words.append(m.group())
                q = q[m.end():]
                break
        else:
            m = _TAIL.match(q)
            if not m:
                return None
            q = q[m.end():]
    if "change" in kinds:
        if "all" not in kinds and "due" not in kinds:
            return None
        if all(s.startswith("취소") for k, s in zip(kinds, words) if k == "change"):
            return "cancel"
        return "change"
    if "due" in kinds:
        return "due" if all(w in ("시간", "시각", "날짜", "요일") for k,w in zip(kinds, words) if k == "all") else "all"
    return "all" if kinds else None


_WEEK = r"(?:이번|다음|다다음|금|차)\s*주(?:말)?(?!제|문|인|차|식|장|택|요|년|관|변|기|간격)"
_DAY = r"[월화수목금토일]\s*요일"
_DATE = (r"(?<!\d)(?:(?:(?:19|20)\d{2}\s*년\s*)?(?:0?[1-9]|1[0-2])\s*월\s*)?"
         r"(?:0?[1-9]|[12]\d|3[01])\s*일(?!정|째|분|번|원|\s*(?:간|동안|정도|걸|이\s*필요|이면\s*(?:끝|돼|되|충분)|소요|씩|이내))"
         r"|(?<!\d)(?:(?:19|20)\d{2}[./-](?:0?[1-9]|1[0-2])[./-]|(?:0?[1-9]|1[0-2])/)(?:0?[1-9]|[12]\d|3[01])(?![\d/-])")
_PART = r"(?:오전|오후|새벽|아침|점심|저녁|밤)"
_HOUR = r"(?:[01]?\d|2[0-3]|열\s*[한두]|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)"
_CLOCK = (rf"(?:(?:{_PART}\s*)?(?<!\d)(?!두시면\s*(?:됩|되|돼|좋)){_HOUR}\s*시(?!\s*간|작|험|장|청|설|대|절|스템|도|각|연|트|리즈|점|사|시|고|길|기|오|지\s*않|자|켜|킨|세요)"
          r"(?:\s*(?:반|[0-5]?\d\s*분))?|(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)|정오|자정)")
_SPOKEN = r"(?:십[일이]|[일이삼사오육칠팔구십시유])\s*월\s*(?:(?:삼|이)?십[일이삼사오육칠팔구]?|[일이삼사오육칠팔구])\s*일"
_DAYTIME = re.compile(
    rf"(?:(?:{_WEEK}|{_DATE}|{_SPOKEN}|오늘|내일|모레|주말|금일|익일|당일|이번\s*달|다음\s*달)(?:\s*{_DAY})?|{_DAY})"
    rf"(?:\s*(?:{_CLOCK}|{_PART}))?|{_CLOCK}")
_ROUGH = re.compile(_PART + r"(?:에|쯤|부터|까지|으로|로|엔|은|이|어때)")
_DUE_WORD = re.compile(r"마감|제출|기한|데드라인|납기|언제까지|몇\s*시까지|며칠까지")
_CANCEL = re.compile(r"취소|철회|안\s*(?:하|잡|보기|만나)기로")
_MOVE = re.compile(r"변경|미뤄|미루|미뤘|미룰|미룬|미룹|밀렸|앞당|뒤로\s*밀|연기하|연기해|연기했|연기할|연기합|연기됐|연기되|연기된|바꾸|바꿔|바뀌|바뀐|바꿀|바꿨|바꾼|바꿉|대신|말고")
_DENY = re.compile(r"안\s*(?:되|돼|될)|어려울|어려워|불가능|힘들|못\s*(?:가|해|만나|와|올)|곤란")
_HOLD = re.compile(r"미정|보류|아직.{0,8}(?:확정|결정|모르)|(?:확정|결정).{0,5}(?:아니|안|말고)|확인해\s*(?:볼|보)|모르겠")
_PROPOSE = re.compile(r"어때|어떨|할까|볼까|만날까|괜찮|가능할|될까|일까|갈까|[?？]")
_EVENT = re.compile(r"일정|약속|회의|모임|회식|미팅|시간(?!이? 걸)|만나|만날|모이|모일|잡자|보기로|예약|행사|마감|제출|기한|예정|출발|방문|연습|수업|납기|면접|출장|경기|대회|발표|리허설|시연|공연|강의|출근|퇴근|통화|여행")
_POINT = re.compile(r"그\s*(?:날|시간|때|일정|약속)|다른\s*날|날짜|몇\s*시|언제|하루\s*뒤|한\s*시간\s*뒤")
_OPENING = re.compile(r"시작하겠|시작할게|소개하겠|일정을?\s*(?:정해\s*볼|알아볼|논의하|이야기하)")
_OTHER = re.compile(r"영상|분량|디자인|색상|색깔|글꼴|폰트|비용|가격|예산|주문|결제|인원|수량|비밀번호|파일\s*(?:명|이름)|제목|순서|그림|사진\s*편집|프린터|화면|글자|자막")
_DURATION = re.compile(r"\d+\s*(?:시간|분|초|일)\s*(?:이내|동안|짜리|정도|간|분량|걸)")
# Cancelled? / not cancelled / don't cancel are not evidence of cancellation.
_UNCHANGED = re.compile(
    r"(?:취소|연기|변경|철회|바꾸|바뀌|미루|미룰)(?:는|가|를|은|이|을)?\s*(?:하지\s*(?:마|말|않)|지\s*(?:마|말|않)|안|없|없이|아니|아냐|못|말고|"
    r"(?:된|한|되는|하는|할|될)\s*(?:게|것이?|건|거|것은|적이?)?\s*(?:아니|아냐|없)|되?지\s*않)|"
    r"(?:안|못)\s*(?:바꾸|미루|미룰|바꿔|취소|연기|변경)")
_TENTATIVE = re.compile(r"[?？]|(?:취소|변경|연기|철회)\s*(?:할까|될까|됐나|인지|할지|되나|될지|됐어\s*요?\s*맞|(?:한|된)\s*(?:거야|건가|겁니까|거지|건지|거예요|거에요))")
_REPLY = re.compile(r"^(?:음|어|아|아니|응|네|근데|그런데|그럼|그러면|저는|전|나는|난|좀|그건|안타깝지만|미안한데|아쉽지만|갈수|저도|너무|다들|일단|그게|못)*(?:안돼|안되|안될|못가|못해|못와|못올|어려|힘들|곤란|불가능|바꿔|바꾸|미뤄|미루|미룰|미룬|연기|취소|뒤로밀|앞당|아직|확정|보류|확인해|미정|모르겠)")
# A bare N일 beside "how long?" can be duration, including a mistranscribed noun.
_ELAPSED = re.compile(r"얼마나\s*(?:걸|소요|필요)|며칠\s*(?:걸|소요)|소요\s*시간|걸리(?:나|나요|는지)")
# After an immediately rejected proposal, "그럼 <another day>로" suggests
# an alternative. Keep the actual text (including ASR errors) untouched.
_ALTERNATIVE = re.compile(r"^\s*(?:그러면|그럼|그렇다면|대신)[, ]*")
_WINDOW = 18.0
_GAP = 7.0


def around(rows, i):
    """Two turns per side, without jumping a long silence."""
    adjacent = []
    for direction in (-1, 1):
        for distance in (1, 2):
            j = i + direction * distance
            if j < 0 or j >= len(rows):
                break
            left = min(j, j-direction)
            if (rows[left+1]["start"] - rows[left]["end"] > _GAP or
                    abs(rows[j]["start"]-rows[i]["start"]) > _WINDOW):
                break
            adjacent.append(j)
    return sorted(adjacent)


def times(text):
    """Return non-overlapping phrases in speech order, including both sides of a correction."""
    found = []
    for m in _DAYTIME.finditer(text):
        span = m.group()
        if _OPENING.search(text) and not re.search(r"요일|\d|까지|오전|오후|저녁", text):
            continue
        if span in ("오늘", "이번 주", "이번주", "금일", "당일", "이번 달") and not (
                _EVENT.search(text) or _DUE_WORD.search(text) or _POINT.search(text)
                or re.match(r"\s*(?:부터|까지|저녁|오후|오전)", text[m.end():])):
            continue
        if re.fullmatch(r"\d+\s*일", span) and _ELAPSED.search(text):
            continue
        found.append(span)
    if not found and _EVENT.search(text):
        found = [m.group() for m in _ROUGH.finditer(text)]
    return found


def deadline(text, spans):
    # The postposition '까지' also marks a destination, e.g. '역까지'.
    if _DUE_WORD.search(text):
        return True
    return any(re.search(re.escape(span) + r"\s*(?:전|이전|안|내)?\s*까지", text)
               or span.endswith("까지") for span in spans)


def clue(text, due, unrelated):
    if _UNCHANGED.search(text):
        return "유지·부정 표현"
    if _HOLD.search(text):
        return "미확정 단서"
    if not unrelated:
        if _CANCEL.search(text):
            return "취소 여부 질문" if _TENTATIVE.search(text) else "취소 단서"
        if _DENY.search(text):
            return "불가 단서"
        if _MOVE.search(text):
            return "변경 여부 질문" if _TENTATIVE.search(text) else "변경 단서"
    if due:
        return "마감 단서"
    if _PROPOSE.search(text):
        return "제안 단서"
    return ""


_ACTIONS = {"불가 단서", "취소 단서", "변경 단서"}


def analyze(rows):
    """Find source evidence, then resolve only short replies close to a time reference."""
    info = []
    for r in rows:
        text = r["text"]
        spans = times(text)
        due = deadline(text, spans)
        unrelated = bool(_OTHER.search(text) or _DURATION.search(text))
        tag = clue(text, due, unrelated)
        explicit = bool(_EVENT.search(text) and tag in _ACTIONS and not unrelated)
        info.append(dict(cue=spans[0] if spans else "", cues=spans, tag=tag, action=tag in _ACTIONS,
                         explicit=explicit, due=due, unrelated=unrelated, label=""))
    for i, (r, f) in enumerate(zip(rows, info)):
        text = r["text"]
        short = normalize(text)
        if f["cue"]:
            if (not f["tag"] and not f["unrelated"] and i and i-1 in around(rows, i)
                    and info[i-1]["label"] == "불가 단서" and _ALTERNATIVE.search(text)
                    and re.search(re.escape(f["cue"]) + r"\s*(?:으?로|은|는)", text)):
                f["tag"], f["action"] = "대안 단서", True
            if not f["due"] and len(short) <= 16 and i > 0 and i-1 in around(rows, i):
                prior = rows[i-1]["text"]
                if _DUE_WORD.search(prior) and not info[i-1]["cue"] and (
                        re.search(r"기한|마감|언제|며칠|몇\s*시|[?？]", prior)):
                    f["due"] = True
            f["label"] = f["tag"] or ("마감 단서" if f["due"] else "날짜·시간")
        elif f["explicit"]:
            f["label"] = f["tag"]
        elif not f["unrelated"] and (f["action"] or f["tag"] in
                {"미확정 단서", "유지·부정 표현", "취소 여부 질문", "변경 여부 질문"}):
            # Nearby dates alone must not turn an unrelated edit or refusal into a schedule change.
            if _POINT.search(text) or _EVENT.search(text) or (len(short) <= 24 and _REPLY.search(short)):
                if any(info[j]["cue"] for j in around(rows, i)):
                    f["label"] = f["tag"]
    return info


def line(row, label):
    return dict(segment_id=row["id"], start=row["start"], end=row["end"],
                playback_start=round(max(0, row["start"]-LEAD),3), text=row["text"], label=label)


def add_context(rows, hits, info=None):
    by_id = {r["id"]:i for i,r in enumerate(rows)}
    for hit in hits:
        i = by_id[hit["segment_id"]]
        hit["schedule_label"] = info[i]["label"] if info else ""
        hit["nearby"] = [line(rows[j], info[j]["label"] if info else "") for j in around(rows, i)]
    return hits


def timeline(rows, kind):
    info = analyze(rows)
    hits = []
    for i, (row, f) in enumerate(zip(rows, info)):
        if not f["label"]:
            continue
        if kind == "cancel" and f["tag"] != "취소 단서":
            continue
        if kind == "due" and not (f["cue"] and f["due"]):
            continue
        if kind == "change" and not f["action"]:
            continue
        if kind == "all" and not f["cue"]:
            # Short replies stay under their dated anchor unless they stand alone.
            if not f["explicit"]:
                continue
        left, right = neighbours(rows, i)
        hit = line(row, f["label"])
        hit.pop("label")
        hit.update(cue=f["cue"], cues=f["cues"], context_before=left, context_after=right, score=None)
        hits.append(hit)
    return add_context(rows, hits, info)
