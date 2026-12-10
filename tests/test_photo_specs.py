import os
import unittest
from pathlib import Path

# 정부24 사진 안내 문서(kb-f7f4a6a6)가 들어 있는 초기 저장소를 쓴다. app을 불러오기 전에 정해야 한다.
os.environ.setdefault("STORE_DIR", str(Path(__file__).resolve().parent.parent / "data" / "initial-store"))

from app import tools  # noqa: E402


class PhotoSpecsTest(unittest.TestCase):
    def verdicts(self, words):
        result = tools.check_utterance("kb-f7f4a6a6", words, context="주민등록증 재발급 제출 사진")
        return [c["verdict"] for c in result["claims"]]

    def test_correction_order(self):
        self.assertEqual(self.verdicts("두 장이요, 아 한 장이요."), ["contradicted", "supported"])

    def test_ordered_dimensions_and_units(self):
        for words, expected in [
            ("사진 규격은 가로 35mm 세로 45mm입니다.", "supported"),
            ("규격은 3.5cm×45mm입니다.", "supported"),
            ("가로 45mm 세로 35mm입니다.", "contradicted"),
            ("규격은 3.5×4.5입니다.", "unverifiable"),
        ]:
            with self.subTest(words=words):
                self.assertEqual(self.verdicts(words), [expected])

    def test_spoken_requirements(self):
        for phrase, expected in [
            ("석 장 챙기세요.", "contradicted"), ("두 매면 돼요.", "contradicted"),
            ("딱 한 매만 내세요.", "supported"), ("하나만 가져오세요.", "supported"),
            ("두 컷을 제출해 주세요.", "contradicted"), ("총 세 장을 내셔야 해요.", "contradicted"),
            ("35밀리미터 곱하기 45밀리미터로 뽑으세요.", "supported"),
            ("4센티 곱하기 5센티요.", "contradicted"),
            ("35mm×45mm로요.", "supported"),
        ]:
            with self.subTest(phrase=phrase):
                self.assertEqual(self.verdicts(phrase), [expected])

    def test_photo_age_with_stated_limit(self):
        for words, expected in [
            ("9개월 전 사진은 조건에 안 맞아요.", "supported"),
            ("9개월 전 사진은 6개월 이내 조건에 안 맞아요.", "supported"),
            ("9개월 전 사진은 6개월 이내 촬영 조건에 안 맞습니다.", "supported"),
            ("3개월 전 사진은 6개월 이내 조건에 맞아요.", "supported"),
            ("9개월 전 사진은 6개월 이내 조건에 맞아요.", "contradicted"),
            ("3개월 전 사진은 6개월 이내 조건에 안 맞아요.", "contradicted"),
            ("9개월 전 사진은 12개월 이내 조건에 맞아요.", "contradicted"),
        ]:
            with self.subTest(words=words):
                self.assertEqual(self.verdicts(words), [expected])

    def test_stated_limit_must_match_evidence(self):
        result = tools.check_utterance("kb-f7f4a6a6", "9개월 전 사진은 12개월 이내 조건에 맞아요.",
                                       context="주민등록증 재발급 제출 사진")
        self.assertEqual(result["claims"][0]["reason_code"], "VALUE_MISMATCH")

    def test_empty_claims_are_not_a_pass(self):
        result = tools.check_utterance("kb-f7f4a6a6", "음...")
        self.assertEqual((result["overall"], result["reason_code"], result["claims"]),
                         ("warn", "NO_CLAIMS", []))
