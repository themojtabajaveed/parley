import re

from google.genai import types

from docsdue_voice.tools.declarations import declarations, tools

FORBIDDEN = re.compile(r"send|email|smtp|whatsapp|approve|upload", re.I)


def test_exactly_five_tools_all_explicitly_blocking():
    decls = declarations()
    assert [d.name for d in decls] == [
        "get_checklist", "propose_action", "confirm_action", "cancel_action", "undo_action",
    ]  # fmt: skip
    assert all(d.behavior == types.Behavior.BLOCKING for d in decls)


def test_names_and_descriptions_clean_and_short():
    for d in declarations():
        assert not FORBIDDEN.search(d.name) and not FORBIDDEN.search(d.description)
        assert len(d.description) <= 300


def test_params_enums_exact_and_no_identity_args():
    by = {d.name: d for d in declarations()}
    assert by["get_checklist"].parameters is None  # identity comes from the handshake
    prop = by["propose_action"].parameters
    assert prop.properties["kind"].enum == [
        "record_receipt", "record_promise", "record_client_says_none",
        "record_client_no_update"]  # fmt: skip
    assert set(prop.required) == {"kind", "item_id", "summary"}
    # required for record_promise; the router checks
    assert {"promised_for", "client_said"} <= set(prop.properties)
    for d in declarations():
        names = set(d.parameters.properties) if d.parameters else set()
        assert not names & {"client_id", "period", "client", "session_id"}


def test_sdk_serialisable():
    cfg = types.LiveConnectConfig(tools=tools())
    dumped = cfg.model_dump(exclude_none=True, mode="json")
    assert len(dumped["tools"][0]["function_declarations"]) == 5
    assert types.LiveConnectConfig.model_validate(dumped).tools[0].function_declarations[0].behavior


def test_fallback_declarations_have_no_live_only_behavior():
    decls = declarations(live=False)
    assert [d.name for d in decls] == [d.name for d in declarations()]
    assert all(d.behavior is None for d in decls)
