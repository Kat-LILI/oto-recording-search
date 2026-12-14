"""Schedule and neighbouring audio regressions. Pure transcript tests."""
import unittest
from app.schedule import intent, timeline, around, add_context
from app.retrieval import rank


def rows(*parts):
    return [dict(id=i, start=3*i, end=3*i+2, text=p) for i,p in enumerate(parts)]


class ScheduleTest(unittest.TestCase):
    def test_broad_and_specific(self):
        for q in ("일정", "일정 모아보기", "약속", "요일 시간 날짜", "일정에 대해서 보고싶다",
                  "일정 관련된 대화 전부 찾아줘", "시간에 관련된 것들", "일정 알려주세요"):
            self.assertEqual(intent(q),"all",q)
        self.assertEqual(intent("마감일이 언제야?"),"due")
        self.assertEqual(intent("일정 변경"),"change")
        self.assertEqual(intent("취소된 약속"),"cancel")
        for q in ("발표 자료 최종본은 언제까지 내야 해?", "몇 시야?", "시간표는 누가 보내?",
                  "미팅 장소가 어디야?", "시연 영상은 몇 분?", "일정은 누가 잡았지?", "마감일을 정한 사람"):
            self.assertIsNone(intent(q),q)

    def test_date_and_clock(self):
        for text,expected in [("다음 주 화요일 오후 세 시 반에 만나자","다음 주 화요일 오후 세 시 반"),
                              ("12월 18일 오후 6시 30분","12월 18일 오후 6시 30분"),
                              ("금요일 밤까지","금요일 밤"), ("내일 오전 10시","내일 오전 10시"),
                              ("오후에 만나자","오후에"), ("모레 정오에 봐","모레 정오"),
                              ("십이월 십팔일에 봐요","십이월 십팔일"), ("17:30 도착","17:30"),
                              ("2026-12-18 회의","2026-12-18")]:
            self.assertEqual(timeline(rows(text),"all")[0]["cue"],expected,text)

    def test_duration_and_unrelated_edits(self):
        for text in ("시연 영상은 3분 이내로 만들자", "세 시간짜리 영상", "두 시간 동안 걸었어", "이번 주제는 음악이야",
                     "오늘은 발표 준비 일정을 정해 볼게요.", "그날은 안 돼","색상을 바꾸자","그렇게 하자",
                     "이번 주 팀 회의를 시작하겠습니다.", "3일 동안 쉬었어", "파일명만 변경해"):
            self.assertEqual(timeline(rows(text),"all"),[],text)

    def test_short_replies_and_no_inferred_agreement(self):
        r=rows("월요일에 볼까?", "그날은 안 돼.", "그럼 화요일은?", "아직 확정하지 말자.")
        hits=timeline(r,"all")
        self.assertEqual([h["segment_id"] for h in hits],[0,2])
        self.assertEqual([b["label"] for b in hits[1]["nearby"]],["제안 단서","불가 단서","미확정 단서"])
        self.assertEqual(hits[1]["nearby"][0]["playback_start"],0)
        self.assertEqual(hits[1]["nearby"][1]["playback_start"],2.7)
        self.assertEqual([h["segment_id"] for h in timeline(r,"change")],[1])
        self.assertEqual(timeline(r,"cancel"),[])

    def test_cancellation_and_deadline_split(self):
        r=rows("제출 기한은 언제죠?", "수요일 밤이에요.", "다음 회의는 취소됐어요.", "다시 정할까요?")
        self.assertEqual([h["segment_id"] for h in timeline(r,"due")],[1])
        self.assertEqual([h["segment_id"] for h in timeline(r,"cancel")],[2])

    def test_no_crossing_silence_or_long_distance(self):
        r=rows("화요일에 볼까요?", "그날은 안 돼요.", "오후 5시에 봐요.")
        r[1].update(start=14,end=15)
        r[2].update(start=16,end=17)
        self.assertEqual(around(r,0),[])
        self.assertEqual(around(r,2),[1])
        self.assertEqual(timeline(r,"all")[0]["nearby"],[])
        self.assertEqual(around([dict(start=0,end=15),dict(start=20,end=22)],0),[])

    def test_time_order_and_repeated_stamps(self):
        r=rows("토요일에 봐", "월요일에 봐","금요일 저녁이요","모레 오후 세 시","토요일에 봐")
        hits=timeline(r,"all")
        self.assertEqual([h["segment_id"] for h in hits],list(range(5)))
        self.assertTrue(all(len(h["nearby"])<=4 for h in hits))

    def test_semantic_ranking_unchanged(self):
        r=rows("담당자가 누구지?", "그 일은 제가 맡겠습니다.", "이따 알려줄게.")
        hits=rank(r,"담당자는 누가 해?",[.75,.93,.71,.8,.92,.71])
        self.assertEqual(add_context(r,hits)[0]["segment_id"],1)
        self.assertEqual([a["segment_id"] for a in hits[0]["nearby"]],[0,2])

    def test_offer_and_replacement_both_visible(self):
        hit, = timeline(rows("화요일 말고 목요일 오후 네 시로 바꿀게요."), "change")
        self.assertEqual(hit["cues"], ["화요일", "목요일 오후 네 시"])
        self.assertEqual(hit["text"], "화요일 말고 목요일 오후 네 시로 바꿀게요.")
        for text in ("금요일로 미룰게요.", "다음 주로 미룬다고 했어.", "화요일로 연기했습니다."):
            self.assertEqual(timeline(rows(text), "change")[0]["schedule_label"], "변경 단서")

    def test_negative_or_question_is_not_a_cancellation(self):
        for text in ("사진관 예약은 취소하지 마.", "회의는 취소된 게 아니에요.",
                     "금요일 공연이 취소된 건가요", "예약을 취소하지 않았습니다.",
                     "월요일에 수업이 취소된 거야?", "예약을 변경 없이 진행해요."):
            self.assertEqual(timeline(rows(text), "cancel"), [], text)
            self.assertEqual(timeline(rows(text), "change"), [], text)
        self.assertEqual(len(timeline(rows("수요일 연습은 취소됐어요."), "cancel")), 1)

    def test_speech_confusions(self):
        for text in ("가방은 의자 뒤쪽에 두시면 됩니다.", "작업에 2일이 필요해요.", "조립은 3일이면 끝나요."):
            self.assertEqual(timeline(rows(text), "all"), [], text)
        for text in ("오후 두 시면 될까요?", "화요일 오후 3시는 어때요?", "두 시는 어때?"):
            self.assertIn("시", timeline(rows(text), "all")[0]["cue"])

    def test_topic_change_does_not_borrow_a_date(self):
        r = rows("내일 오후 세 시에 보자.", "그럼 파일 이름을 바꿔 줘.", "프린터가 안 돼.")
        self.assertEqual(timeline(r, "change"), [])
        self.assertEqual(timeline(rows("화요일 오전에 봐.", "그날은 못 가."), "change")[0]["segment_id"], 1)

    def test_destination_is_not_a_deadline(self):
        r = rows("내일 학교까지 가요.", "수요일에 역까지 데려다줘.", "목요일 밤까지 보내 주세요.")
        self.assertEqual([h["segment_id"] for h in timeline(r, "due")], [2])
        r = rows("영상은 언제까지 제출해야 해요?", "다음 주 수요일요.")
        self.assertEqual([h["segment_id"] for h in timeline(r, "due")], [1])

    def test_schedule_type_for_filters(self):
        for q, mode in (("일정", "all"), ("마감 시간", "due"), ("일정 변경", "change"),
                        ("일정 중 취소된 것", "cancel"), ("취소된 일정", "cancel"),
                        ("일정 관련해서 나온 얘기 정리해 줘", "all")):
            self.assertEqual(intent(q), mode)

    def test_an_alternative_after_refusal(self):
        r = rows("토요일에 만날까요?", "그건 안 될 것 같아요.", "그러면 일요일로 할게요.")
        self.assertEqual([h["schedule_label"] for h in timeline(r, "change")], ["불가 단서","대안 단서"])
        self.assertEqual(timeline(r[2:], "change"), [])
        r[2].update(start=23, end=25)
        self.assertEqual([h["segment_id"] for h in timeline(r, "change")], [1])

    def test_elapsed_question_is_not_a_calendar_day(self):
        self.assertFalse(timeline(rows("준비에 5일만 써도 얼마나 걸릴까요?"), "all"))
        self.assertEqual(timeline(rows("7월 5일 출발하면 얼마나 걸리나요?"), "all")[0]["cue"], "7월 5일")
