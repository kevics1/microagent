"""Tests for recovery strategy enhancements (P2-11)."""

import time
from unittest.mock import MagicMock, patch

import pytest

from microagent.recovery import (
    RecoveryState, call_llm_with_recovery,
    retry_delay, MAX_RECOVERY_DEPTH,
)
from openai import (
    BadRequestError, RateLimitError, APITimeoutError,
    InternalServerError, APIConnectionError,
)


def _make_error(error_cls, message="test error"):
    """Create an OpenAI error instance."""
    if error_cls == APIConnectionError:
        return error_cls(message=message, request=MagicMock())
    return error_cls(message=message, response=MagicMock(status_code=400), body=None)


class TestDepthLimit:
    def test_depth_limit_constant(self):
        assert MAX_RECOVERY_DEPTH >= 5

    def test_depth_limit_raises(self):
        """Exceeding depth limit raises RuntimeError."""
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = _make_error(RateLimitError)
        state = RecoveryState(max_retries=100)  # high retries so depth limit hits first

        with patch("time.sleep"):  # skip actual sleep
            with pytest.raises(RuntimeError, match="depth limit"):
                call_llm_with_recovery(
                    mock_client, "gpt-4o-mini", [{"role": "user", "content": "hi"}],
                    [], stream=False, state=state, _depth=MAX_RECOVERY_DEPTH + 1,
                )


class TestRetryDelay:
    def test_exponential_backoff(self):
        assert retry_delay(1) == 2
        assert retry_delay(2) == 4
        assert retry_delay(3) == 8

    def test_capped_at_60(self):
        assert retry_delay(10) == 60


class TestInternalServerErrorHandling:
    def test_500_retry(self):
        """InternalServerError should trigger retry with backoff."""
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = [
            _make_error(InternalServerError),
            MagicMock(choices=[MagicMock(message=MagicMock(content="ok"))]),
        ]
        state = RecoveryState(max_retries=3)

        with patch("time.sleep"):
            result = call_llm_with_recovery(
                mock_client, "gpt-4o-mini", [{"role": "user", "content": "hi"}],
                [], stream=False, state=state,
            )
        assert state.retries == 0  # reset after success

    def test_500_exhaust_retries(self):
        """After max retries on 500, should raise."""
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = _make_error(InternalServerError)
        state = RecoveryState(max_retries=2)

        with patch("time.sleep"):
            with pytest.raises(InternalServerError):
                call_llm_with_recovery(
                    mock_client, "gpt-4o-mini", [{"role": "user", "content": "hi"}],
                    [], stream=False, state=state,
                )


class TestAPIConnectionErrorHandling:
    def test_connection_error_retry(self):
        """APIConnectionError should trigger retry."""
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = [
            _make_error(APIConnectionError),
            MagicMock(choices=[MagicMock(message=MagicMock(content="ok"))]),
        ]
        state = RecoveryState(max_retries=3)

        with patch("time.sleep"):
            result = call_llm_with_recovery(
                mock_client, "gpt-4o-mini", [{"role": "user", "content": "hi"}],
                [], stream=False, state=state,
            )


class TestPromptTooLongPrecision:
    def test_prompt_too_long_triggers_compact(self):
        """'prompt is too long' triggers compact, but generic 'prompt' does not."""
        mock_client = MagicMock()
        # First call: prompt too long
        err = BadRequestError(
            message="This model's maximum context length is 128000 tokens. The prompt is too long.",
            response=MagicMock(status_code=400), body=None,
        )
        mock_client.chat.completions.create.side_effect = [
            err,
            MagicMock(choices=[MagicMock(message=MagicMock(content="ok"))]),
        ]

        compact_fn = MagicMock(side_effect=lambda msgs: msgs[-2:])  # keep last 2
        state = RecoveryState()
        messages = [{"role": "user", "content": "hi"}]

        with patch("time.sleep"):
            result = call_llm_with_recovery(
                mock_client, "gpt-4o-mini", messages,
                [], stream=False, state=state, compact_fn=compact_fn,
            )
        compact_fn.assert_called_once()

    def test_generic_bad_request_not_compacted(self):
        """Generic BadRequestError (not prompt too long) should re-raise."""
        mock_client = MagicMock()
        err = BadRequestError(
            message="invalid prompt format",
            response=MagicMock(status_code=400), body=None,
        )
        mock_client.chat.completions.create.side_effect = err

        with pytest.raises(BadRequestError):
            call_llm_with_recovery(
                mock_client, "gpt-4o-mini", [{"role": "user", "content": "hi"}],
                [], stream=False,
            )


class TestSuccessResetsRetries:
    def test_success_resets_retry_count(self):
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = MagicMock(
            choices=[MagicMock(message=MagicMock(content="ok"))]
        )
        state = RecoveryState(retries=3)

        call_llm_with_recovery(
            mock_client, "gpt-4o-mini", [{"role": "user", "content": "hi"}],
            [], stream=False, state=state,
        )
        assert state.retries == 0
