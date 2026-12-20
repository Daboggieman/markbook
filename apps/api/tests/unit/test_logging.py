"""platform/logging.py — direct unit tests (spec §2.10, §8).

The module's contract: every log line carries a request id (and the tenant
context when bound), sensitive keys are scrubbed by denylist, and output is
structured JSON. These tests drive scrub/add_context/configure_logging
directly — the middleware's X-Request-Id echo is pinned separately by
tests/api/test_health.py — and note where reality differs from the
docstring (scrub is a helper with no call site yet; logged fields are
already allowlisted everywhere, so nothing sensitive reaches the logger).
"""

import json

from app.platform.logging import (
    add_context,
    configure_logging,
    get_logger,
    scrub,
    set_request_context,
    actor_id_ctx,
    request_id_ctx,
    school_id_ctx,
)


class TestScrub:
    def test_sensitive_keys_become_scrubbed_scalars(self) -> None:
        assert scrub({"email": "a@b", "name": "R"}) == {
            "email": "[scrubbed]",
            "name": "R",
        }

    def test_recurses_nested_structures(self) -> None:
        out = scrub(
            {
                "user": {"email": "a@b", "name": "R", "address": "x"},
                "phones": [{"number": "555", "label": "home"}, "landline"],
                "token": "abc",
            }
        )
        assert out == {
            "user": {"email": "[scrubbed]", "name": "R", "address": "[scrubbed]"},
            "phones": [{"number": "555", "label": "home"}, "landline"],
            "token": "[scrubbed]",
        }

    def test_key_match_is_case_insensitive(self) -> None:
        assert scrub({"Password": "x", "TOKEN": "y"}) == {
            "Password": "[scrubbed]",
            "TOKEN": "[scrubbed]",
        }

    def test_non_containers_pass_through(self) -> None:
        assert scrub(5) == 5
        assert scrub("plain") == "plain"
        assert scrub(None) is None


class TestAddContext:
    def test_injects_the_three_context_defaults(self) -> None:
        request_id_ctx.set("-")
        school_id_ctx.set("-")
        actor_id_ctx.set("-")
        event = add_context(None, "info", {"event": "e"})
        assert event["request_id"] == "-"
        assert event["school_id"] == "-"
        assert event["actor_id"] == "-"

    def test_injects_bound_values(self) -> None:
        request_id_ctx.set("rid-1")
        school_id_ctx.set("school-2")
        actor_id_ctx.set("user-3")
        event = add_context(None, "info", {"event": "e"})
        assert event["request_id"] == "rid-1"
        assert event["school_id"] == "school-2"
        assert event["actor_id"] == "user-3"


class TestSetRequestContext:
    def test_sets_all_three(self) -> None:
        set_request_context("rid-9", school_id="s", actor_id="u")
        assert request_id_ctx.get() == "rid-9"
        assert school_id_ctx.get() == "s"
        assert actor_id_ctx.get() == "u"

    def test_school_and_actor_default_to_dash(self) -> None:
        set_request_context("rid-8")
        assert request_id_ctx.get() == "rid-8"
        assert school_id_ctx.get() == "-"
        assert actor_id_ctx.get() == "-"


class TestConfigureLogging:
    def test_json_renderer_emits_parseable_json_with_request_id(
        self, capsys
    ) -> None:
        try:
            configure_logging(level="INFO", fmt="json")
            logger = get_logger("test.http")
            request_id_ctx.set("rid-42")
            logger.info("request_started", method="GET", path="/health")
            record = json.loads(capsys.readouterr().out)
            assert record["event"] == "request_started"
            assert record["method"] == "GET"
            assert record["path"] == "/health"
            assert record["request_id"] == "rid-42"
        finally:
            configure_logging(level="INFO", fmt="json")

    def test_console_renderer_path(self, capsys) -> None:
        try:
            configure_logging(level="INFO", fmt="console")
            logger = get_logger("test.console")
            logger.info("console_event")
            assert "console_event" in capsys.readouterr().out
        finally:
            configure_logging(level="INFO", fmt="json")

    def test_configure_is_idempotent(self) -> None:
        configure_logging(level="INFO", fmt="json")
        configure_logging(level="DEBUG", fmt="json")  # no exception
        configure_logging(level="INFO", fmt="json")
