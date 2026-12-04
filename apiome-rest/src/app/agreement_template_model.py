"""The shape of an agreement template — CAG-1.3 (#6977), the Contract Template Library.

A template is a ready-made agreement (:mod:`app.agreement_model`): a title, a description, parties,
SLA terms and legal text, any of whose words may hold **placeholder variables** written
``{{name}}`` (``{{ name }}`` too). Creating a draft from a template — *instantiating* it — fills every
placeholder with a value and checks the result as a new agreement.

* **Placeholders** — ``{name, label, description?, default?}``. ``name`` is lower-case letters,
  digits and ``_``, starting with a letter. A placeholder with no ``default`` must be given a value.
  Every placeholder the text uses is declared: one the template's author did not declare is added
  with a label made from its name (:func:`declared_placeholders`).
* **Where they may appear** — the title, the description, the legal text, each party's ``name`` and
  ``organization``, and each term's ``title``, ``description``, ``exclusions`` and ``scope``
  (:data:`TERM_TEXT_FIELDS`). Numbers (targets, credits) are never placeholders: a template's terms
  are valid terms.
* **Categories** — :data:`CATEGORIES`; the database checks the same vocabulary (V482).
* **Saving an agreement as a template** — :func:`template_from_agreement` copies an agreement's
  content; with ``replace_party_names`` each party's name becomes a placeholder
  (``{{provider_name}}``, ``{{consumer_name}}``, ``{{observer_name}}``, then ``…_2_name``…) wherever
  it appears in the text, so the template is reusable between other organizations.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, Iterable, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .agreement_model import MAX_LEGAL_TEXT, MAX_PARTIES, MAX_TERMS, AgreementCreateBody, Party, Term

__all__ = [
    "CATEGORIES",
    "MAX_PLACEHOLDERS",
    "PLACEHOLDER_PATTERN",
    "TERM_TEXT_FIELDS",
    "AgreementTemplateCreateBody",
    "Category",
    "AgreementInstantiateBody",
    "AgreementTemplatePlaceholder",
    "AgreementTemplateContent",
    "TemplateVariableError",
    "declared_placeholders",
    "fill",
    "instantiate",
    "placeholder_names",
    "template_from_agreement",
]

#: The kinds of agreement a template is for (V482 checks the same list).
CATEGORIES = ("api", "data_sharing", "data_processing", "internal", "partner", "other")
Category = Literal["api", "data_sharing", "data_processing", "internal", "partner", "other"]

#: The most placeholders one template declares (V482 checks the same number).
MAX_PLACEHOLDERS = 50
#: The longest value a placeholder is filled with.
MAX_VALUE = 500

#: ``{{name}}`` or ``{{ name }}``; group 1 is the name.
PLACEHOLDER_PATTERN = re.compile(r"\{\{\s*([a-z][a-z0-9_]{0,49})\s*\}\}")
_NAME = r"^[a-z][a-z0-9_]{0,49}$"

#: The text fields of a term that may hold placeholders.
TERM_TEXT_FIELDS = ("title", "description", "exclusions", "scope")
#: The text fields of a party that may hold placeholders.
PARTY_TEXT_FIELDS = ("name", "organization")


class _Strict(BaseModel):
    """A model that refuses unknown fields."""

    model_config = ConfigDict(extra="forbid")


class AgreementTemplatePlaceholder(_Strict):
    """One variable a template's text uses."""

    name: str = Field(
        pattern=_NAME,
        description="Written `{{name}}` in the text, e.g. `provider_name`.",
        examples=["provider_name"],
    )
    label: str = Field(min_length=1, max_length=120, description="What the form asks for, e.g. `Provider name`.")
    description: Optional[str] = Field(default=None, max_length=500, description="A hint for the form.")
    default: Optional[str] = Field(
        default=None,
        max_length=MAX_VALUE,
        description="The value used when none is given. A placeholder without one must be filled.",
    )


class AgreementTemplateContent(_Strict):
    """What a template holds: an agreement's content, with placeholders in its text."""

    title: str = Field(min_length=1, max_length=200, description="The title a draft starts with.")
    description: Optional[str] = Field(default=None, max_length=4000, description="The draft's description.")
    parties: List[Party] = Field(
        min_length=2,
        max_length=MAX_PARTIES,
        description="The parties: at least one provider and one consumer. Names may be placeholders.",
    )
    terms: List[Term] = Field(default_factory=list, max_length=MAX_TERMS, description="The SLA clauses.")
    legal_text: Optional[str] = Field(default=None, max_length=MAX_LEGAL_TEXT, description="The legal boilerplate.")
    placeholders: List[AgreementTemplatePlaceholder] = Field(
        default_factory=list,
        max_length=MAX_PLACEHOLDERS,
        description="The variables; any `{{name}}` used in the text and not listed is added.",
    )

    @model_validator(mode="after")
    def _check(self) -> "AgreementTemplateContent":
        """Refuse a blank title, a missing provider or consumer and duplicate placeholder names."""
        if not self.title.strip():
            raise ValueError("title must not be blank")
        roles = {party.role for party in self.parties}
        if "provider" not in roles or "consumer" not in roles:
            raise ValueError("parties must include at least one provider and one consumer")
        names = [placeholder.name for placeholder in self.placeholders]
        if len(set(names)) != len(names):
            raise ValueError("placeholder names must be unique within a template")
        if len(declared_placeholders(self)) > MAX_PLACEHOLDERS:
            raise ValueError(f"a template uses at most {MAX_PLACEHOLDERS} placeholders")
        return self


class AgreementTemplateCreateBody(_Strict):
    """The body of ``POST …/agreement-templates``: a custom template for this workspace.

    Either ``source_agreement_id`` (**Save as template**: the agreement's content is copied) or the
    content itself (``title``, ``parties``… as :class:`AgreementTemplateContent`), not both.
    """

    name: str = Field(min_length=1, max_length=120, description="The template's name, unique in the workspace.")
    category: Category = Field(default="other", description="The kind of agreement it is for.")
    summary: Optional[str] = Field(default=None, max_length=1000, description="What it is for, shown on its card.")
    source_agreement_id: Optional[str] = Field(
        default=None, description="Save this agreement of the workspace as a template."
    )
    replace_party_names: bool = Field(
        default=False,
        description=(
            "With `source_agreement_id`: turn each party's name into a placeholder (`{{provider_name}}`, "
            "`{{consumer_name}}`…) wherever it appears."
        ),
    )
    content: Optional[AgreementTemplateContent] = Field(
        default=None, description="The template's content, when it is not copied from an agreement."
    )

    @model_validator(mode="after")
    def _one_source(self) -> "AgreementTemplateCreateBody":
        """Exactly one of ``source_agreement_id`` and ``content``; a name that is not blank."""
        if not self.name.strip():
            raise ValueError("name must not be blank")
        if (self.source_agreement_id is None) == (self.content is None):
            raise ValueError("send either source_agreement_id or content")
        if self.replace_party_names and self.source_agreement_id is None:
            raise ValueError("replace_party_names applies to source_agreement_id only")
        return self


class AgreementInstantiateBody(_Strict):
    """The body of ``POST …/agreement-templates/{id}/instantiate``: a new draft from a template."""

    variables: Dict[str, str] = Field(
        default_factory=dict, description="A value for each placeholder, by name. Defaults fill the rest."
    )
    title: Optional[str] = Field(
        default=None, min_length=1, max_length=200, description="The draft's title instead of the template's."
    )
    effective_start: Optional[date] = Field(default=None, description="The first day the agreement is in effect.")
    effective_end: Optional[date] = Field(default=None, description="The last day it is in effect.")
    renewal_date: Optional[date] = Field(default=None, description="When it is up for renewal.")


class TemplateVariableError(ValueError):
    """The values sent do not fill the template.

    Attributes:
        code: ``missing_variables`` or ``unknown_variables`` or ``invalid_variables``.
        names: The placeholders concerned.
    """

    def __init__(self, message: str, *, code: str, names: List[str]) -> None:
        super().__init__(message)
        self.code = code
        self.names = names


# ------------------------------------------------------------------------------------ placeholders


def placeholder_names(texts: Iterable[Optional[str]]) -> List[str]:
    """The placeholder names used in some texts, in order of first use.

    Args:
        texts: Any texts; ``None`` is skipped.

    Returns:
        Each name once.
    """
    seen: List[str] = []
    for text in texts:
        for match in PLACEHOLDER_PATTERN.finditer(text or ""):
            if match.group(1) not in seen:
                seen.append(match.group(1))
    return seen


def _texts(content: AgreementTemplateContent) -> List[Optional[str]]:
    """Every text of a template that may hold placeholders, in reading order."""
    texts: List[Optional[str]] = [content.title, content.description]
    for party in content.parties:
        texts.extend(getattr(party, field) for field in PARTY_TEXT_FIELDS)
    for term in content.terms:
        texts.extend(getattr(term, field) for field in TERM_TEXT_FIELDS)
    texts.append(content.legal_text)
    return texts


def _label_from_name(name: str) -> str:
    """``provider_name`` → ``Provider name``."""
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def declared_placeholders(content: AgreementTemplateContent) -> List[AgreementTemplatePlaceholder]:
    """The template's placeholders: those it declares, then any its text uses without declaring.

    Args:
        content: The template's content.

    Returns:
        The full list; an undeclared one gets a label made from its name and no default.
    """
    declared = list(content.placeholders)
    known = {placeholder.name for placeholder in declared}
    for name in placeholder_names(_texts(content)):
        if name not in known:
            declared.append(AgreementTemplatePlaceholder(name=name, label=_label_from_name(name)))
            known.add(name)
    return declared


def fill(text: Optional[str], values: Dict[str, str]) -> Optional[str]:
    """Replace every ``{{name}}`` whose name has a value; leave the others as they are.

    Args:
        text: The text, or ``None``.
        values: The value of each placeholder, by name.

    Returns:
        The filled text (``None`` stays ``None``).
    """
    if text is None:
        return None
    return PLACEHOLDER_PATTERN.sub(lambda match: values.get(match.group(1), match.group(0)), text)


def _values(placeholders: List[AgreementTemplatePlaceholder], variables: Dict[str, str]) -> Dict[str, str]:
    """The value of every placeholder: the one sent, else its default.

    Raises:
        TemplateVariableError: A variable the template does not have, a value that is too long or
            holds a placeholder, or a placeholder with neither a value nor a default.
    """
    by_name = {placeholder.name: placeholder for placeholder in placeholders}
    unknown = sorted(name for name in variables if name not in by_name)
    if unknown:
        raise TemplateVariableError(
            f"The template has no placeholder {', '.join(unknown)}.", code="unknown_variables", names=unknown
        )
    values: Dict[str, str] = {}
    invalid: List[str] = []
    for name, placeholder in by_name.items():
        value = (variables.get(name) or "").strip() or (placeholder.default or "").strip()
        if not value:
            continue
        if len(value) > MAX_VALUE or PLACEHOLDER_PATTERN.search(value) or "{{" in value:
            invalid.append(name)
        values[name] = value
    if invalid:
        raise TemplateVariableError(
            f"These values are too long or hold a placeholder: {', '.join(invalid)}.",
            code="invalid_variables",
            names=invalid,
        )
    missing = [name for name in by_name if name not in values]
    if missing:
        labels = ", ".join(by_name[name].label for name in missing)
        raise TemplateVariableError(f"Fill in: {labels}.", code="missing_variables", names=missing)
    return values


def instantiate(content: AgreementTemplateContent, body: AgreementInstantiateBody) -> AgreementCreateBody:
    """A new agreement's content from a template: every placeholder filled, checked as a create body.

    Args:
        content: The template's content.
        body: The values and the overrides sent.

    Returns:
        The draft's content.

    Raises:
        TemplateVariableError: The values do not fill the template (see :func:`_values`).
        pydantic.ValidationError: The filled content is not a valid agreement (e.g. two parties
            filled with the same name).
    """
    values = _values(declared_placeholders(content), body.variables)
    parties = []
    for party in content.parties:
        data = party.model_dump(exclude_none=True)
        for field in PARTY_TEXT_FIELDS:
            if field in data:
                data[field] = fill(data[field], values)
        parties.append(data)
    terms = []
    for term in content.terms:
        data = term.model_dump(exclude_none=True)
        for field in TERM_TEXT_FIELDS:
            if field in data:
                data[field] = fill(data[field], values)
        terms.append(data)
    return AgreementCreateBody.model_validate(
        {
            "title": (body.title or "").strip() or fill(content.title, values),
            "description": fill(content.description, values),
            "parties": parties,
            "terms": terms,
            "legal_text": fill(content.legal_text, values),
            "effective_start": body.effective_start,
            "effective_end": body.effective_end,
            "renewal_date": body.renewal_date,
        }
    )


# ------------------------------------------------------------------------------ save as template


def _party_placeholders(parties: List[Dict[str, Any]]) -> List[Tuple[str, str, str]]:
    """``(party name, placeholder name, label)`` for each party, by role and order.

    The first provider is ``provider_name``, the second ``provider_2_name``; the same for consumers and
    observers.
    """
    counts: Dict[str, int] = {}
    out: List[Tuple[str, str, str]] = []
    for party in parties:
        role = party["role"]
        counts[role] = counts.get(role, 0) + 1
        number = counts[role]
        name = f"{role}_name" if number == 1 else f"{role}_{number}_name"
        label = f"{role.capitalize()} name" if number == 1 else f"{role.capitalize()} {number} name"
        out.append((party["name"], name, label))
    return out


def _replace_names(text: Optional[str], swaps: List[Tuple[str, str]]) -> Optional[str]:
    """Replace each party name with its placeholder, longest name first so `Acme Labs` wins over `Acme`."""
    if not text:
        return text
    for old, placeholder in sorted(swaps, key=lambda swap: -len(swap[0])):
        text = re.sub(rf"(?<!\w){re.escape(old)}(?!\w)", "{{" + placeholder + "}}", text)
    return text


def template_from_agreement(agreement: Dict[str, Any], *, replace_party_names: bool) -> AgreementTemplateContent:
    """A template's content copied from an agreement (**Save as template**).

    Args:
        agreement: The agreement as :func:`app.agreement_store.read_agreement` answers it.
        replace_party_names: Turn each party's name into a placeholder wherever it appears.

    Returns:
        The content, with its placeholders declared.

    Raises:
        pydantic.ValidationError: The copy is not a valid template (not expected for a valid agreement).
    """
    parties = [dict(party) for party in agreement["parties"]]
    terms = [dict(term) for term in agreement["terms"]]
    title = agreement["title"]
    description = agreement.get("description")
    legal_text = agreement.get("legal_text")
    placeholders: List[Dict[str, Any]] = []
    if replace_party_names:
        mapping = _party_placeholders(parties)
        swaps = [(old, placeholder) for old, placeholder, _ in mapping]
        for party, (old, placeholder, label) in zip(parties, mapping):
            party["name"] = "{{" + placeholder + "}}"
            placeholders.append({"name": placeholder, "label": label, "default": None})
            if party.get("organization"):
                party["organization"] = _replace_names(party["organization"], swaps)
        title = _replace_names(title, swaps) or title
        description = _replace_names(description, swaps)
        legal_text = _replace_names(legal_text, swaps)
        for term in terms:
            for field in TERM_TEXT_FIELDS:
                if term.get(field):
                    term[field] = _replace_names(term[field], swaps)
    content = AgreementTemplateContent.model_validate(
        {
            "title": title,
            "description": description,
            "parties": parties,
            "terms": terms,
            "legal_text": legal_text,
            "placeholders": [{k: v for k, v in p.items() if v is not None} for p in placeholders],
        }
    )
    return content.model_copy(update={"placeholders": declared_placeholders(content)})
