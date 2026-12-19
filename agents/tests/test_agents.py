"""P1 test suite. Runs fully offline:  python -m pytest agents/tests -q"""
from __future__ import annotations

import json
import os

import pytest

os.environ.pop("LLM_API_KEY", None)
os.environ.pop("LLM_PROVIDER", None)

from shared.contracts import Action, Observation, PersonaResult, Step  # noqa: E402
from agents import llm  # noqa: E402
from agents.brain import _filter_observation, decide  # noqa: E402
from agents.diagnose import diagnose  # noqa: E402
from agents.evals.run_evals import run as run_evals  # noqa: E402
from agents.llm import Usage, extract_json  # noqa: E402
from agents.mock_runner import run_persona  # noqa: E402
from agents.personas import PERSONA_NAMES as PERSONAS, system_prompt  # noqa: E402
from agents.score import score, score_breakdown  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_mock():
    llm.set_mock_handler(None)
    yield
    llm.set_mock_handler(None)


def obs(persona="blind", step=0, tree='[e1] button "Add to cart"', shot=None):
    return Observation(persona=persona, step=step, url="https://x.test/p", page_title="Shop",
                       a11y_tree=tree, screenshot_b64=shot, last_action_result="")


# ---------------------------------------------------------------- llm helpers

def test_extract_json_handles_fences_and_chatter():
    assert extract_json('```json\n{"type": "done"}\n```') == {"type": "done"}
    assert extract_json('Sure! {"a": {"b": "}"}} hope that helps') == {"a": {"b": "}"}}
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_provider_defaults_to_mock_without_key():
    assert llm.provider() == "mock"


def test_usage_accumulates():
    u = Usage()
    u.add(llm.LLMResponse(text="", input_tokens=100, output_tokens=20, cost_usd=0.01))
    u.add(llm.LLMResponse(text="", input_tokens=50, output_tokens=10, cost_usd=0.005))
    assert u.tokens == 180 and u.calls == 2 and abs(u.cost_usd - 0.015) < 1e-9


# ---------------------------------------------------------------- personas

def test_all_personas_have_prompts():
    for name in PERSONAS:
        p = system_prompt(name)
        assert "JSON" in p and len(p) > 500


def test_persona_perception_is_enforced():
    o = Observation(persona="blind", step=0, url="u", page_title="", a11y_tree="t", screenshot_b64="img",
                    last_action_result="")
    assert _filter_observation(o).screenshot_b64 is None
    o = Observation(persona="low_vision", step=0, url="u", page_title="", a11y_tree="t", screenshot_b64="img",
                    last_action_result="")
    f = _filter_observation(o)
    assert f.a11y_tree is None and f.screenshot_b64 == "img"


# ---------------------------------------------------------------- brain

def test_decide_parses_model_reply():
    llm.set_mock_handler(lambda s, m, i, c: '{"type":"click","ref":"e1","thought":"t","reason":"r"}')
    a = decide(obs(), "buy it", [])
    assert a.type == "click" and a.ref == "e1"


def test_decide_reasks_once_on_invalid_json():
    calls = []

    def handler(s, m, i, c):
        calls.append(c.get("retry", False))
        return "oops not json" if len(calls) == 1 else '{"type":"done","thought":"t","reason":"r"}'

    llm.set_mock_handler(handler)
    a = decide(obs(), "buy it", [])
    assert a.type == "done" and calls == [False, True]


def test_decide_gives_up_after_two_invalid_replies():
    llm.set_mock_handler(lambda s, m, i, c: "still not json")
    a = decide(obs(), "buy it", [])
    assert a.type == "give_up" and "invalid" in a.reason


def test_click_without_ref_is_invalid():
    llm.set_mock_handler(lambda s, m, i, c: '{"type":"click","ref":null,"thought":"t","reason":"r"}')
    assert decide(obs(), "buy it", []).type == "give_up"


def test_loop_guard_triggers_on_third_repeat():
    llm.set_mock_handler(lambda s, m, i, c: '{"type":"click","ref":"e1","thought":"t","reason":"r"}')
    same = Action(type="click", ref="e1", thought="t", reason="r")
    history = [Step(n=1, action=same), Step(n=2, action=same)]
    a = decide(obs(step=2), "buy it", history)
    assert a.type == "give_up" and "loop" in a.reason.lower()


def test_step_limit():
    filler = [Step(n=i + 1, action=Action(type="scroll", text="down", thought="t", reason=f"r{i}"))
              for i in range(20)]
    a = decide(obs(step=20), "buy it", filler)
    assert a.type == "give_up" and "limit" in a.reason


def test_provider_error_becomes_give_up():
    def boom(*_):
        raise RuntimeError("network down")

    llm.set_mock_handler(boom)
    assert decide(obs(), "buy it", []).type == "give_up"


def test_screenshot_is_passed_as_image_for_visual_persona():
    seen = {}

    def handler(s, m, images, c):
        seen["images"] = images
        return '{"type":"scroll","text":"down","thought":"t","reason":"r"}'

    llm.set_mock_handler(handler)
    decide(obs(persona="low_vision", tree=None, shot="AAAA"), "buy it", [])
    assert seen["images"] == ["AAAA"]


# ---------------------------------------------------------------- diagnose

def test_diagnose_unlabeled_div_for_blind():
    steps = [Step(n=1, action=Action(type="give_up", thought="t", reason="I can't find an 'Add to cart' button."))]
    f = diagnose("blind", "buy", steps, element_html='<div class="add" onclick="add()"><svg>…</svg></div>')
    assert f.wcag_ref.startswith("4.1.2") and "<button" in f.fix_code and "BEFORE" in f.fix_code
    assert "Add to cart" in f.reason


def test_diagnose_contrast_for_low_vision():
    steps = [Step(n=2, action=Action(type="give_up", thought="t", reason="faint grey bar"))]
    f = diagnose("low_vision", "buy", steps, element_html="<button>Proceed to fulfilment</button>")
    assert f.wcag_ref.startswith("1.4.3") and f.step == 2


def test_diagnose_jargon_for_elderly():
    steps = [Step(n=3, action=Action(type="give_up", thought="t", reason="confused: I don't understand it"))]
    f = diagnose("elderly_tamil", "buy", steps, element_html="<button>Proceed to fulfilment</button>")
    assert "3.1.5" in f.wcag_ref and "fulfilment" in f.reason


# ---------------------------------------------------------------- score

def test_score_formula():
    res = [PersonaResult(audit_id="a", persona=p, status=s)
           for p, s in [("blind", "success"), ("low_vision", "gave_up"), ("elderly_tamil", "success")]]
    axe = [{"id": "x", "impact": "critical"}, {"id": "y", "impact": "minor"}]
    b = score_breakdown(res, axe)
    assert b["task_score"] == 50.0 and b["rules_score"] == 19.5 and b["score"] == 70


def test_score_bounds():
    res = [PersonaResult(audit_id="a", persona="blind", status="failed")]
    assert score(res, [{"impact": "critical"}] * 20) == 0
    assert score([PersonaResult(audit_id="a", persona="blind", status="success")], []) == 100


# ---------------------------------------------------------------- end to end (offline demo shop)

@pytest.mark.parametrize("persona,wcag", [("blind", "4.1.2"), ("low_vision", "1.4.3"), ("elderly_tamil", "3.1.5")])
def test_each_persona_fails_on_its_planted_bug(persona, wcag):
    r = run_persona(persona, fixed=False, verbose=False)
    assert r.status == "gave_up" and r.failure is not None and wcag in r.failure.wcag_ref


@pytest.mark.parametrize("persona", list(PERSONAS))
def test_each_persona_passes_on_fixed_shop(persona):
    r = run_persona(persona, fixed=True, verbose=False)
    assert r.status == "success" and r.failure is None


def test_result_is_valid_contract_json():
    r = run_persona("blind", fixed=False, verbose=False)
    again = PersonaResult.model_validate(json.loads(r.model_dump_json()))
    assert again.failure.wcag_ref == r.failure.wcag_ref


def test_eval_set_all_pass_in_mock():
    res = run_evals()
    assert res["total"] == 10 and res["passed"] == 10


# ---------------------------------------------------------------- real-provider request shapes (no network)

class _FakeResp:
    def __init__(self, data):
        self.status_code, self._data, self.text = 200, data, ""

    def json(self):
        return self._data


REPLIES = {
    "anthropic": {"content": [{"type": "text", "text": '{"type":"done","thought":"t","reason":"r"}'}],
                  "usage": {"input_tokens": 1000, "output_tokens": 50}},
    "openai": {"choices": [{"message": {"content": '{"type":"done","thought":"t","reason":"r"}'}}],
               "usage": {"prompt_tokens": 1000, "completion_tokens": 50}},
    "gemini": {"candidates": [{"content": {"parts": [{"text": '{"type":"done","thought":"t","reason":"r"}'}]}}],
               "usageMetadata": {"promptTokenCount": 1000, "candidatesTokenCount": 50}},
}


@pytest.mark.parametrize("prov,model", [("anthropic", "claude-x"), ("openai", "gpt-x"), ("gemini", "gemini-x")])
def test_real_provider_payloads(monkeypatch, prov, model):
    sent = {}

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, body=json)
        return _FakeResp(REPLIES[prov])

    monkeypatch.setenv("LLM_MODEL", model)
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_PRICE_IN", "3")
    monkeypatch.setenv("LLM_PRICE_OUT", "15")
    monkeypatch.setattr(llm.httpx, "post", fake_post)
    assert llm.provider() == prov
    u = Usage()
    a = decide(obs(persona="low_vision", tree=None, shot="IMGDATA"), "buy it", [], usage=u)
    assert a.type == "done"
    assert u.tokens == 1050 and abs(u.cost_usd - (1000 * 3 + 50 * 15) / 1e6) < 1e-9
    assert "IMGDATA" in json.dumps(sent["body"])  # screenshot attached
    assert "Rajan" in json.dumps(sent["body"])  # persona system prompt sent
