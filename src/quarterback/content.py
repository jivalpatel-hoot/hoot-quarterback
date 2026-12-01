"""Loaders for per-account content: account config, approved claim library, doctor profiles.

Files live under src/content (override with QB_CONTENT_DIR):
- accounts/<account_id>.yaml
- claims/<account_id>.yaml
- doctors/<doctor_id>.yaml
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from quarterback.twin import Channel


class ContentNotFoundError(FileNotFoundError):
    pass


class CopayProgram(BaseModel):
    name: str
    summary: str
    url: str | None = None


class FinancingOption(BaseModel):
    name: str
    summary: str


class AccountConfig(BaseModel):
    account_id: str
    display_name: str
    account_type: str = Field(default="practice", description="practice or pharma")
    therapy_name: str = ""
    review_mode: bool = Field(
        default=True, description="Default; the dashboard toggle stored in the DB overrides it"
    )
    phi_allowed_in_sms: bool = False
    phi_terms: list[str] = Field(
        default_factory=list, description="Diagnosis and drug names to keep out of SMS and RCS"
    )
    allow_replies_in_quiet_hours: bool = False
    send_cap_per_week: int | None = None
    safe_holding_message: str = (
        "Thank you for your message. A member of our care team will reach out to you soon."
    )
    authenticated_link_base: str | None = None
    copay_programs: list[CopayProgram] = Field(default_factory=list)
    financing_options: list[FinancingOption] = Field(default_factory=list)
    default_channel: Channel = Channel.sms
    hoot_service_id: str = Field(default="default", description="Hoot service for video uploads")
    video_message_named: str = "Hi {first_name}: {doctor_name} recorded a short video for you."
    video_message_generic: str = "{doctor_name} recorded a short video for you."
    escalation_roles: dict[str, str] = Field(
        default_factory=lambda: {
            "clinical_question": "nurse_line",
            "adverse_event": "nurse_line",
            "distress": "practice_staff",
            "complaint": "practice_staff",
            "human_request": "practice_staff",
            "cost": "practice_staff",
        }
    )


class Claim(BaseModel):
    id: str
    text: str
    required_safety_info: str | None = None
    allowed_contexts: list[str] = Field(default_factory=lambda: ["any"])

    def allowed_in(self, context: str) -> bool:
        return "any" in self.allowed_contexts or context in self.allowed_contexts


class ClaimLibrary(BaseModel):
    account_id: str
    version: str = "draft"
    therapy_name: str = ""
    claims: list[Claim]

    def get(self, claim_id: str) -> Claim | None:
        return next((c for c in self.claims if c.id == claim_id), None)

    def as_prompt_block(self) -> str:
        lines = []
        for c in self.claims:
            lines.append(f"[{c.id}] {c.text} (contexts: {', '.join(c.allowed_contexts)})")
            if c.required_safety_info:
                lines.append(f"    required safety info: {c.required_safety_info}")
        return "\n".join(lines)


class DoctorProfile(BaseModel):
    doctor_id: str
    name: str
    specialty: str
    practice_name: str = ""
    speaking_style: list[str] = Field(default_factory=list)
    avatar_id: str | None = None
    languages: list[str] = Field(default_factory=lambda: ["en"])


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        raise ContentNotFoundError(str(path))
    with path.open() as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping")
    return data


class ContentRepo:
    def __init__(self, content_dir: Path) -> None:
        self.content_dir = content_dir
        self._accounts: dict[str, AccountConfig] = {}
        self._claims: dict[str, ClaimLibrary] = {}
        self._doctors: dict[str, DoctorProfile] = {}

    def account(self, account_id: str) -> AccountConfig:
        if account_id not in self._accounts:
            data = _load_yaml(self.content_dir / "accounts" / f"{account_id}.yaml")
            self._accounts[account_id] = AccountConfig.model_validate(
                {"account_id": account_id, **data}
            )
        return self._accounts[account_id]

    def claims(self, account_id: str) -> ClaimLibrary:
        if account_id not in self._claims:
            data = _load_yaml(self.content_dir / "claims" / f"{account_id}.yaml")
            self._claims[account_id] = ClaimLibrary.model_validate(
                {"account_id": account_id, **data}
            )
        return self._claims[account_id]

    def doctor(self, doctor_id: str) -> DoctorProfile:
        if doctor_id not in self._doctors:
            data = _load_yaml(self.content_dir / "doctors" / f"{doctor_id}.yaml")
            self._doctors[doctor_id] = DoctorProfile.model_validate(
                {"doctor_id": doctor_id, **data}
            )
        return self._doctors[doctor_id]

    def reload(self) -> None:
        self._accounts.clear()
        self._claims.clear()
        self._doctors.clear()
