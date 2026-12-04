"""Agreement templates: placeholders, filling and saving as a template — CAG-1.3 (#6977).

Also checks the five built-in templates of apiome-db V482: each parses as a template and
instantiates to a valid agreement with its required placeholders filled.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pytest
from pydantic import ValidationError

from app.agreement_model import AgreementContent, content_hash
from app.agreement_template_model import (
    AgreementInstantiateBody,
    AgreementTemplateContent,
    AgreementTemplateCreateBody,
    TemplateVariableError,
    declared_placeholders,
    fill,
    instantiate,
    placeholder_names,
    template_from_agreement,
)

UPTIME = {
    "type": "uptime",
    "title": "Uptime for {{consumer_name}}",
    "metric": "uptime_percent",
    "target": 99.9,
    "window": "monthly",
    "breach_consequence": {"type": "credit", "credit_percent": 10},
    "exclusions": "Maintenance announced by {{provider_name}}",
}


def _template(**overrides: Any) -> AgreementTemplateContent:
    data: Dict[str, Any] = {
        "title": "{{provider_name}} ↔ {{consumer_name}} API Agreement",
        "description": "Access to {{api_name}}.",
        "parties": [
            {"name": "{{provider_name}}", "role": "provider"},
            {"name": "{{consumer_name}}", "role": "consumer", "organization": "{{ consumer_domain }}"},
        ],
        "terms": [UPTIME],
        "legal_text": "1. {{provider_name}} serves {{consumer_name}}.\n\n2. Governed by {{governing_law}}.",
        "placeholders": [
            {"name": "provider_name", "label": "Provider name"},
            {"name": "consumer_name", "label": "Consumer name"},
            {"name": "api_name", "label": "API name", "default": "the API"},
            {"name": "governing_law", "label": "Governing law", "default": "Delaware law"},
            {"name": "consumer_domain", "label": "Consumer domain", "default": "globex.example"},
        ],
    }
    data.update(overrides)
    return AgreementTemplateContent.model_validate(data)


# ------------------------------------------------------------------------------------ placeholders


def test_placeholder_names_are_found_once_in_order_with_or_without_spaces() -> None:
    assert placeholder_names(["{{ b }} and {{a}}", None, "{{b}} {{c_2}}"]) == ["b", "a", "c_2"]


def test_placeholder_names_ignore_what_is_not_a_placeholder() -> None:
    assert placeholder_names(["{{Upper}} {{1x}} {single} {{}} {{a-b}}"]) == []


def test_fill_replaces_known_names_and_keeps_the_rest() -> None:
    assert fill("{{a}} / {{ b }} / {{c}}", {"a": "A", "b": "B"}) == "A / B / {{c}}"
    assert fill(None, {"a": "A"}) is None


def test_undeclared_placeholders_are_declared_with_a_label_from_their_name() -> None:
    content = _template(placeholders=[{"name": "provider_name", "label": "Provider"}])
    names = [p.name for p in declared_placeholders(content)]
    assert names[0] == "provider_name"
    assert set(names) == {"provider_name", "consumer_name", "api_name", "consumer_domain", "governing_law"}
    labels = {p.name: p.label for p in declared_placeholders(content)}
    assert labels["consumer_domain"] == "Consumer domain"
    assert labels["provider_name"] == "Provider"


def test_a_template_needs_a_provider_and_a_consumer() -> None:
    with pytest.raises(ValidationError, match="provider and one consumer"):
        _template(parties=[{"name": "A", "role": "provider"}, {"name": "B", "role": "observer"}])


def test_placeholder_names_are_unique_and_well_formed() -> None:
    with pytest.raises(ValidationError, match="unique"):
        _template(placeholders=[{"name": "a", "label": "A"}, {"name": "a", "label": "Again"}])
    with pytest.raises(ValidationError):
        _template(placeholders=[{"name": "Bad-Name", "label": "Bad"}])


# --------------------------------------------------------------------------------------- instantiate


def test_instantiate_fills_every_text_and_uses_defaults() -> None:
    body = AgreementInstantiateBody(variables={"provider_name": "Acme", "consumer_name": "Globex"})
    agreement = instantiate(_template(), body)
    assert agreement.title == "Acme ↔ Globex API Agreement"
    assert agreement.description == "Access to the API."
    assert [p.name for p in agreement.parties] == ["Acme", "Globex"]
    assert agreement.parties[1].organization == "globex.example"
    assert agreement.terms[0].title == "Uptime for Globex"
    assert agreement.terms[0].exclusions == "Maintenance announced by Acme"
    assert agreement.terms[0].target == 99.9
    assert agreement.legal_text == "1. Acme serves Globex.\n\n2. Governed by Delaware law."


def test_instantiate_takes_a_title_and_dates() -> None:
    body = AgreementInstantiateBody(
        variables={"provider_name": "Acme", "consumer_name": "Globex", "api_name": "Orders"},
        title="Orders SLA 2027",
        effective_start="2027-01-01",
        effective_end="2027-12-31",
    )
    agreement = instantiate(_template(), body)
    assert agreement.title == "Orders SLA 2027"
    assert agreement.description == "Access to Orders."
    assert str(agreement.effective_start) == "2027-01-01"


def test_instantiate_names_the_missing_placeholders() -> None:
    with pytest.raises(TemplateVariableError) as caught:
        instantiate(_template(), AgreementInstantiateBody(variables={"provider_name": "Acme", "consumer_name": "  "}))
    assert caught.value.code == "missing_variables"
    assert caught.value.names == ["consumer_name"]
    assert "Consumer name" in str(caught.value)


def test_instantiate_refuses_a_variable_the_template_does_not_have() -> None:
    with pytest.raises(TemplateVariableError) as caught:
        instantiate(
            _template(), AgreementInstantiateBody(variables={"provider_name": "A", "consumer_name": "B", "nope": "x"})
        )
    assert caught.value.code == "unknown_variables"
    assert caught.value.names == ["nope"]


def test_instantiate_refuses_a_value_holding_a_placeholder_or_too_long() -> None:
    for bad in ("{{consumer_name}}", "{{x", "x" * 501):
        with pytest.raises(TemplateVariableError) as caught:
            instantiate(_template(), AgreementInstantiateBody(variables={"provider_name": bad, "consumer_name": "B"}))
        assert caught.value.code == "invalid_variables"


def test_instantiate_checks_the_result_as_an_agreement() -> None:
    with pytest.raises(ValidationError, match="unique"):
        instantiate(_template(), AgreementInstantiateBody(variables={"provider_name": "Same", "consumer_name": "same"}))


# ------------------------------------------------------------------------------- save as template

AGREEMENT = {
    "id": "00000000-0000-4000-8000-000000000001",
    "title": "Acme Labs ↔ Globex Orders SLA",
    "description": "Acme Labs serves Globex; Acme is the parent.",
    "parties": [
        {"name": "Acme Labs", "role": "provider"},
        {"name": "Globex", "role": "consumer", "organization": "globex.example"},
        {"name": "Auditor", "role": "observer"},
        {"name": "Initech", "role": "consumer"},
    ],
    "terms": [dict(UPTIME, title="Uptime", exclusions="Maintenance by Acme Labs")],
    "legal_text": "Acme Labs provides the API to Globex and Initech. Globexian is a word.",
}


def test_save_as_template_copies_the_agreement_as_it_is() -> None:
    content = template_from_agreement(AGREEMENT, replace_party_names=False)
    assert content.title == AGREEMENT["title"]
    assert [p.name for p in content.parties] == ["Acme Labs", "Globex", "Auditor", "Initech"]
    assert content.legal_text == AGREEMENT["legal_text"]
    assert content.placeholders == []


def test_save_as_template_can_turn_party_names_into_placeholders() -> None:
    content = template_from_agreement(AGREEMENT, replace_party_names=True)
    assert [p.name for p in content.parties] == [
        "{{provider_name}}",
        "{{consumer_name}}",
        "{{observer_name}}",
        "{{consumer_2_name}}",
    ]
    assert content.title == "{{provider_name}} ↔ {{consumer_name}} Orders SLA"
    # The longer name wins and a word that merely starts with a name is left alone.
    assert content.description == "{{provider_name}} serves {{consumer_name}}; Acme is the parent."
    assert content.legal_text == (
        "{{provider_name}} provides the API to {{consumer_name}} and {{consumer_2_name}}. Globexian is a word."
    )
    assert content.terms[0].exclusions == "Maintenance by {{provider_name}}"
    labels = {p.name: p.label for p in content.placeholders}
    assert labels["provider_name"] == "Provider name"
    assert labels["consumer_2_name"] == "Consumer 2 name"
    # The copy instantiates back with new names.
    filled = instantiate(
        content,
        AgreementInstantiateBody(
            variables={
                "provider_name": "Umbrella",
                "consumer_name": "Hooli",
                "observer_name": "Regulator",
                "consumer_2_name": "Pied Piper",
            }
        ),
    )
    assert filled.title == "Umbrella ↔ Hooli Orders SLA"
    assert filled.parties[1].organization == "globex.example"


def test_create_body_takes_one_source() -> None:
    AgreementTemplateCreateBody(name="Mine", source_agreement_id=AGREEMENT["id"])
    AgreementTemplateCreateBody(name="Mine", content=_template().model_dump())
    with pytest.raises(ValidationError, match="either"):
        AgreementTemplateCreateBody(name="Mine")
    with pytest.raises(ValidationError, match="either"):
        AgreementTemplateCreateBody(name="Mine", source_agreement_id=AGREEMENT["id"], content=_template().model_dump())
    with pytest.raises(ValidationError, match="replace_party_names"):
        AgreementTemplateCreateBody(name="Mine", content=_template().model_dump(), replace_party_names=True)
    with pytest.raises(ValidationError, match="blank"):
        AgreementTemplateCreateBody(name="  ", source_agreement_id=AGREEMENT["id"])
    with pytest.raises(ValidationError):
        AgreementTemplateCreateBody(name="Mine", category="legal", source_agreement_id=AGREEMENT["id"])


# ----------------------------------------------------------------------------- legal text, hashes


def _agreement_content(**extra: Any) -> AgreementContent:
    return AgreementContent.model_validate({"title": "T", "parties": AGREEMENT["parties"][:2], "terms": [], **extra})


def test_legal_text_is_in_the_snapshot_only_when_there_is_one() -> None:
    without = _agreement_content().snapshot()
    blank = _agreement_content(legal_text="  ").snapshot()
    assert "legal_text" not in without and "legal_text" not in blank
    assert content_hash(without) == content_hash(blank)
    withtext = _agreement_content(legal_text=" 1. Scope. \n").snapshot()
    assert withtext["legal_text"] == "1. Scope."
    assert content_hash(withtext) != content_hash(without)


# ------------------------------------------------------------------------------- V482 built-ins

_V482 = Path(__file__).resolve().parents[2] / "apiome-db" / "scripts" / "V482__agreement_templates_6977.sql"


def _builtins() -> List[Dict[str, Any]]:
    """The five built-in templates as written in V482: name, title, description, the JSON blocks."""
    sql = _V482.read_text(encoding="utf-8")
    seed = sql[sql.index("INSERT INTO agreement_template") : sql.index("ON CONFLICT (id)")]
    chunks = re.split(r"^-- 3\.\d .*$", seed, flags=re.MULTILINE)[1:]
    out = []
    for chunk in chunks:
        strings = re.findall(r"^\s*'((?:[^']|'')*)',\s*$", chunk, flags=re.MULTILINE)
        name = re.search(r"^\s*'([^']+)', '([a-z_]+)',\s*$", chunk, flags=re.MULTILINE)
        blocks = re.findall(r"\$json\$(.*?)\$json\$", chunk, flags=re.DOTALL)
        legal = re.search(r"\$txt\$(.*?)\$txt\$", chunk, flags=re.DOTALL)
        _summary, title, description = [s.replace("''", "'") for s in strings[:3]]
        out.append(
            {
                "name": name.group(1),
                "category": name.group(2),
                "content": {
                    "title": title,
                    "description": description,
                    "parties": json.loads(blocks[0]),
                    "terms": json.loads(blocks[1]),
                    "legal_text": legal.group(1),
                    "placeholders": json.loads(blocks[2]),
                },
            }
        )
    return out


BUILTINS = _builtins()


def test_v482_has_the_five_built_ins_the_issue_names() -> None:
    assert [(t["name"], t["category"]) for t in BUILTINS] == [
        ("Standard API Agreement", "api"),
        ("Data Sharing Agreement", "data_sharing"),
        ("Data Processing Agreement (DPA)", "data_processing"),
        ("Internal Service Level Agreement", "internal"),
        ("Partner Integration Agreement", "partner"),
    ]


@pytest.mark.parametrize("builtin", BUILTINS, ids=lambda t: t["category"])
def test_each_built_in_is_a_valid_template_that_declares_every_placeholder(builtin: Dict[str, Any]) -> None:
    content = AgreementTemplateContent.model_validate(builtin["content"])
    assert content.terms, "a built-in pre-populates SLA clauses"
    assert content.legal_text and "\n\n" in content.legal_text, "a built-in carries legal boilerplate"
    assert [p.name for p in declared_placeholders(content)] == [p.name for p in content.placeholders]


@pytest.mark.parametrize("builtin", BUILTINS, ids=lambda t: t["category"])
def test_each_built_in_instantiates_with_its_required_placeholders(builtin: Dict[str, Any]) -> None:
    content = AgreementTemplateContent.model_validate(builtin["content"])
    required = {p.name: f"Value {i}" for i, p in enumerate(content.placeholders) if p.default is None}
    agreement = instantiate(content, AgreementInstantiateBody(variables=required))
    snap = agreement.snapshot()
    assert "{{" not in json.dumps(snap, ensure_ascii=False)
    assert len(agreement.terms) == len(content.terms)
