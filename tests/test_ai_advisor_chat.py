"""
Tests for BedrockAIAdvisor.chat() JSON response parsing fix.

검증 대상:
- AI가 JSON을 반환했는데 파싱 실패 시 JSON 문자열이 사용자에게 노출되지 않아야 함
- AI가 JSON을 반환했는데 reply 필드가 비어있을 때 JSON이 노출되지 않아야 함
- 정상 케이스: reply 필드가 있으면 그 값만 반환
- 정상 케이스: 일반 텍스트 응답은 그대로 반환
"""

import json
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from src.ri_sp_planner.ai_advisor import BedrockAIAdvisor
from src.ri_sp_planner.models import (
    AnalysisResult,
    CommitmentTerm,
    CommitmentType,
    ComparisonTable,
    DataSourceType,
    ExpirationTimeline,
    PaymentOption,
    PurchasePlan,
    PurchaseStrategy,
    UserPreferences,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def advisor():
    """Bedrock 클라이언트를 mock한 BedrockAIAdvisor 인스턴스."""
    with patch("boto3.client") as mock_boto:
        mock_boto.return_value = MagicMock()
        adv = BedrockAIAdvisor()
        adv._available = True
        adv._client = MagicMock()
        # 로그 파일 쓰기 비활성화
        adv._write_log = MagicMock()
        return adv


@pytest.fixture
def empty_analysis():
    """최소한의 AnalysisResult."""
    prefs = UserPreferences(
        strategy=PurchaseStrategy.MIXED,
        target_coverage_pct=Decimal("80"),
        term_preference=None,
        payment_preference=None,
        target_regions=["us-east-1"],
    )
    return AnalysisResult(
        coverage={},
        utilization={},
        timeline=ExpirationTimeline(commitments=[], monthly_expirations={}),
        coverage_projections={},
        plans=[],
        comparison=ComparisonTable(plans=[], comparison_metrics=[]),
        preferences=prefs,
        data_source=DataSourceType.FILE_UPLOAD,
        analysis_date=date.today(),
        supplementary_available=False,
    )


@pytest.fixture
def empty_plans():
    return []


def _make_converse_response(text: str) -> dict:
    """Bedrock converse API 응답 형식으로 감싸기."""
    return {
        "output": {"message": {"content": [{"text": text}]}},
        "usage": {"inputTokens": 100, "outputTokens": 50},
    }


# ── 버그 재현 케이스 ──────────────────────────────────────────────────────────

class TestChatJsonNotExposedToUser:
    """JSON이 사용자에게 노출되지 않아야 하는 케이스들."""

    def test_json_parse_failure_does_not_expose_raw_json(
        self, advisor, empty_analysis, empty_plans
    ):
        """AI가 JSON 파싱 불가능한 응답을 반환할 때 JSON이 노출되지 않아야 함."""
        # AI가 JSON 형식이지만 파싱 불가능한 응답 반환 (예: 앞에 설명 텍스트 포함)
        malformed = 'Here is my response: {"needs_regeneration": false, "reply": "some text"}'
        advisor._client.converse.return_value = _make_converse_response(malformed)

        reply, plans = advisor.chat("질문입니다", [], empty_analysis, empty_plans)

        # JSON 문자열이 그대로 노출되면 안 됨
        assert not reply.startswith("{"), f"JSON이 노출됨: {reply[:100]}"
        assert '"needs_regeneration"' not in reply
        assert plans is None

    def test_pure_json_response_without_code_block_does_not_expose_json(
        self, advisor, empty_analysis, empty_plans
    ):
        """AI가 코드블록 없이 순수 JSON만 반환했는데 reply가 비어있을 때."""
        # reply 필드가 없는 JSON
        no_reply_json = json.dumps({"needs_regeneration": False})
        advisor._client.converse.return_value = _make_converse_response(no_reply_json)

        reply, plans = advisor.chat("질문입니다", [], empty_analysis, empty_plans)

        assert not reply.startswith("{"), f"JSON이 노출됨: {reply[:100]}"
        assert plans is None

    def test_json_with_empty_reply_field_does_not_expose_json(
        self, advisor, empty_analysis, empty_plans
    ):
        """reply 필드가 빈 문자열인 JSON이 반환될 때 JSON이 노출되지 않아야 함."""
        empty_reply_json = json.dumps({"needs_regeneration": False, "reply": ""})
        advisor._client.converse.return_value = _make_converse_response(empty_reply_json)

        reply, plans = advisor.chat("질문입니다", [], empty_analysis, empty_plans)

        assert not reply.startswith("{"), f"JSON이 노출됨: {reply[:100]}"
        assert plans is None

    def test_actual_bug_scenario_json_string_as_reply(
        self, advisor, empty_analysis, empty_plans
    ):
        """실제 버그 시나리오: 파싱 실패로 intent_text 전체가 reply로 들어가는 케이스."""
        # 사용자가 보고한 것과 동일한 형태의 응답
        raw_json = json.dumps({
            "needs_regeneration": False,
            "reply": "죄송합니다만, 저는 로컬 파일 시스템에 접근하거나 CUR 데이터 파일을 직접 읽을 수 있는 기능이 없습니다."
        })
        # 이 JSON이 파싱 실패 경로를 타도록 앞에 텍스트 추가
        malformed = "Response: " + raw_json
        advisor._client.converse.return_value = _make_converse_response(malformed)

        reply, plans = advisor.chat("CUR 파일 읽어줘", [], empty_analysis, empty_plans)

        # JSON 전체가 노출되면 안 됨
        assert not reply.startswith("{"), f"JSON이 노출됨: {reply[:100]}"
        assert '"needs_regeneration"' not in reply
        assert plans is None


# ── 정상 케이스 ───────────────────────────────────────────────────────────────

class TestChatNormalCases:
    """정상적으로 동작해야 하는 케이스들."""

    def test_valid_json_with_reply_returns_reply_text(
        self, advisor, empty_analysis, empty_plans
    ):
        """정상 JSON 응답에서 reply 필드 값만 반환해야 함."""
        expected_reply = "i3.large는 일반적으로 데이터 노드로 사용됩니다."
        valid_json = json.dumps({
            "needs_regeneration": False,
            "reply": expected_reply,
        })
        advisor._client.converse.return_value = _make_converse_response(valid_json)

        reply, plans = advisor.chat("i3.large가 뭔가요?", [], empty_analysis, empty_plans)

        assert reply == expected_reply
        assert plans is None

    def test_valid_json_in_code_block_returns_reply_text(
        self, advisor, empty_analysis, empty_plans
    ):
        """```json 코드블록으로 감싼 JSON도 정상 파싱되어야 함."""
        expected_reply = "Compute SP는 EC2, Lambda, Fargate에 적용됩니다."
        valid_json = json.dumps({
            "needs_regeneration": False,
            "reply": expected_reply,
        })
        wrapped = f"```json\n{valid_json}\n```"
        advisor._client.converse.return_value = _make_converse_response(wrapped)

        reply, plans = advisor.chat("SP 설명해줘", [], empty_analysis, empty_plans)

        assert reply == expected_reply
        assert plans is None

    def test_plain_text_response_returned_as_is(
        self, advisor, empty_analysis, empty_plans
    ):
        """일반 텍스트 응답은 그대로 반환되어야 함."""
        plain_text = "안녕하세요! 무엇을 도와드릴까요?"
        advisor._client.converse.return_value = _make_converse_response(plain_text)

        reply, plans = advisor.chat("안녕", [], empty_analysis, empty_plans)

        assert reply == plain_text
        assert plans is None

    def test_reply_does_not_contain_json_keys(
        self, advisor, empty_analysis, empty_plans
    ):
        """반환된 reply에 needs_regeneration, instruction 같은 JSON 키가 없어야 함."""
        expected_reply = "Standard RI는 할인율이 높지만 유연성이 낮습니다."
        valid_json = json.dumps({
            "needs_regeneration": False,
            "reply": expected_reply,
            "instruction": "",
            "trigger": "",
        })
        advisor._client.converse.return_value = _make_converse_response(valid_json)

        reply, plans = advisor.chat("RI 설명", [], empty_analysis, empty_plans)

        assert '"needs_regeneration"' not in reply
        assert '"instruction"' not in reply
        assert reply == expected_reply

    def test_unavailable_advisor_returns_error_message(
        self, empty_analysis, empty_plans
    ):
        """Bedrock 사용 불가 시 에러 메시지 반환."""
        with patch("boto3.client") as mock_boto:
            mock_boto.return_value = MagicMock()
            adv = BedrockAIAdvisor()
            adv._available = False

        reply, plans = adv.chat("질문", [], empty_analysis, empty_plans)

        assert "not available" in reply.lower() or "unavailable" in reply.lower() or "AI advisor" in reply
        assert plans is None


# ── 경계 케이스 ───────────────────────────────────────────────────────────────

class TestChatEdgeCases:
    """경계 케이스 및 추가 방어 로직 검증."""

    def test_json_array_response_does_not_expose_json(
        self, advisor, empty_analysis, empty_plans
    ):
        """JSON 배열로 시작하는 응답도 노출되지 않아야 함."""
        array_json = '[{"needs_regeneration": false}]'
        advisor._client.converse.return_value = _make_converse_response(array_json)

        reply, plans = advisor.chat("질문", [], empty_analysis, empty_plans)

        assert not reply.startswith("["), f"JSON 배열이 노출됨: {reply[:100]}"
        assert plans is None

    def test_whitespace_padded_json_handled_correctly(
        self, advisor, empty_analysis, empty_plans
    ):
        """앞뒤 공백이 있는 JSON도 정상 파싱되어야 함."""
        expected_reply = "정상 응답입니다."
        valid_json = "  \n" + json.dumps({
            "needs_regeneration": False,
            "reply": expected_reply,
        }) + "\n  "
        advisor._client.converse.return_value = _make_converse_response(valid_json)

        reply, plans = advisor.chat("질문", [], empty_analysis, empty_plans)

        assert reply == expected_reply
        assert plans is None

    def test_reply_is_string_not_dict(
        self, advisor, empty_analysis, empty_plans
    ):
        """반환된 reply는 항상 문자열이어야 함."""
        valid_json = json.dumps({
            "needs_regeneration": False,
            "reply": "텍스트 응답",
        })
        advisor._client.converse.return_value = _make_converse_response(valid_json)

        reply, plans = advisor.chat("질문", [], empty_analysis, empty_plans)

        assert isinstance(reply, str)
