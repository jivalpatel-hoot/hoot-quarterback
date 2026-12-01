"""Studio: Brief in, rendered and uploaded video out.

1. script_writer writes the script in the doctor's voice
2. the script passes the claims check before rendering; one retry with the problems listed,
   then StudioError
3. renderer renders on Synthesia (cached by script and avatar)
4. publisher uploads to Hoot
Common moments are pre-rendered once per doctor as variants and reused unless the Brief needs
patient-specific content. Studio is also the video Composer for the orchestrator; the send
still passes every hook afterwards.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging

from pydantic import BaseModel
from sqlalchemy import Engine, insert, select

from agents.base import Move
from agents.studio.publisher import Publisher
from agents.studio.renderer import Renderer, RenderResult, cache_key
from agents.studio.script_writer import ScriptDraft, ScriptRuleError, ScriptWriter
from hooks.base import HookContext
from hooks.claims import check_claims
from quarterback.actions import ProposedAction
from quarterback.brief import Brief
from quarterback.config import Settings
from quarterback.content import ContentRepo
from quarterback.signals import Signal
from quarterback.twin import DecisionMaker, PatientTwin, utcnow
from tools.db import variant_cache
from tools.llm import LLM, LLMError

log = logging.getLogger(__name__)

COMMON_MOMENTS = {"welcome", "cost", "first_dose_reminder"}
WORDS_PER_MINUTE = 150


class StudioError(RuntimeError):
    pass


class RenderCost(BaseModel):
    minutes: float
    usd: float | None = None


class SendableVideo(BaseModel):
    video_ref: str
    script: str
    claims_used: list[str]
    render_cost_estimate: RenderCost
    variant: bool = False
    cached: bool = False


MOMENT_BRIEFS: dict[str, str] = {
    "welcome": "Welcome the family, say what the treatment is for, and invite questions.",
    "cost": "Explain the savings and payment options in plain numbers.",
    "first_dose_reminder": "Remind them how to use the treatment tonight and that you are here.",
}


class Studio:
    name = "studio"

    def __init__(
        self,
        settings: Settings,
        llm: LLM,
        content: ContentRepo,
        engine: Engine,
        renderer: Renderer | None,
        publisher: Publisher | None,
        *,
        dry_run: bool = False,
    ) -> None:
        self.settings = settings
        self.llm = llm
        self.content = content
        self.engine = engine
        self.writer = ScriptWriter(settings, llm)
        self.renderer = renderer
        self.publisher = publisher
        self.dry_run = dry_run

    # Composer interface ---------------------------------------------------------------------

    async def compose(
        self, brief: Brief, twin: PatientTwin, signal: Signal, feedback: str | None = None
    ) -> ProposedAction:
        video = await self.produce(brief, twin, feedback=feedback, dry_run=self.dry_run)
        doctor = self.content.doctor(twin.doctor_id)
        account = self.content.account(twin.account_id)
        template = account.video_message_named if twin.first_name else account.video_message_generic
        body = template.format(first_name=twin.first_name or "", doctor_name=doctor.name)
        return ProposedAction(
            patient_id=twin.patient_id,
            account_id=twin.account_id,
            kind="video",
            purpose="reply" if signal.kind.value == "reply" else "journey",
            channel=brief.channel,
            body=body,
            script=video.script,
            video_ref=video.video_ref,
            claim_context=brief.claim_context,
            agent_provenance=[*brief.provenance, self.name],
            claims_used=video.claims_used,
        )

    # Production -----------------------------------------------------------------------------

    async def produce(
        self,
        brief: Brief,
        twin: PatientTwin,
        *,
        feedback: str | None = None,
        dry_run: bool | None = None,
    ) -> SendableVideo:
        dry = self.dry_run if dry_run is None else dry_run
        doctor = self.content.doctor(twin.doctor_id)
        library = self.content.claims(twin.account_id)
        account = self.content.account(twin.account_id)
        avatar = doctor.avatar_id or self.settings.synthesia_avatar_id
        variant = brief.moment in COMMON_MOMENTS and not brief.patient_specific
        vkey = variant_key(twin.doctor_id, brief.moment or "", brief.language, library.version)

        if variant and not feedback:
            hit = await asyncio.to_thread(self._variant, vkey)
            if hit is not None:
                return hit

        draft = await self.write_checked(brief, twin, feedback)
        minutes = len(draft.script.split()) / WORDS_PER_MINUTE
        cost = RenderCost(
            minutes=round(minutes, 2),
            usd=round(minutes * self.settings.render_cost_per_minute_usd, 2)
            if self.settings.render_cost_per_minute_usd is not None
            else None,
        )
        if dry:
            return SendableVideo(
                video_ref=f"dry_run:{cache_key(draft.script, avatar or 'none')[:16]}",
                script=draft.script,
                claims_used=draft.claim_ids,
                render_cost_estimate=cost,
                variant=variant,
            )
        if not avatar:
            raise StudioError("no avatar id for this doctor and no SYNTHESIA_AVATAR_ID")
        if self.renderer is None or self.publisher is None:
            raise StudioError("Studio has no renderer or publisher configured")

        title = f"{doctor.name}: {brief.moment or 'personal'} ({twin.account_id})"
        result = await self.renderer.render(draft.script, avatar, title)
        if result.cached:
            cost = RenderCost(minutes=0.0, usd=0.0)
        else:
            if not result.download_url:
                raise StudioError("render finished without a download url")
            result.hoot_video_ref = await self.publisher.publish(
                result.download_url, title, account.hoot_service_id
            )
            await asyncio.to_thread(self.renderer.remember, result)
        video = SendableVideo(
            video_ref=_ref(result),
            script=draft.script,
            claims_used=draft.claim_ids,
            render_cost_estimate=cost,
            variant=variant,
            cached=result.cached,
        )
        if variant:
            await asyncio.to_thread(self._store_variant, vkey, twin.doctor_id, brief, video)
        return video

    async def write_checked(
        self, brief: Brief, twin: PatientTwin, feedback: str | None = None
    ) -> ScriptDraft:
        """Write, then claims-check, with one retry. Raises StudioError after that.

        For a reusable variant (brief.patient_specific False) the writer leaves out the name.
        """
        doctor = self.content.doctor(twin.doctor_id)
        library = self.content.claims(twin.account_id)
        ctx = HookContext(
            settings=self.settings,
            llm=self.llm,
            now=utcnow(),
            account=self.content.account(twin.account_id),
            claims=library,
        )
        problem = feedback
        for _attempt in (1, 2):
            try:
                draft = await self.writer.write(brief, twin, doctor, library, problem)
            except ScriptRuleError as exc:
                problem = f"The script {exc}."
                continue
            try:
                verdict = await check_claims(library, draft.script, brief.claim_context, ctx)
            except LLMError as exc:
                raise StudioError(f"claims check unavailable: {exc}") from exc
            if verdict.unsupported:
                problem = "Unsupported statements: " + "; ".join(verdict.unsupported)
                continue
            script = draft.script
            if verdict.missing_safety_info:
                script = f"{script} {' '.join(verdict.missing_safety_info)}"
            return ScriptDraft(script=script, claim_ids=verdict.claims_used)
        log.error("studio script failed checks twice", extra={"moment": brief.moment})
        raise StudioError(f"script failed checks after one retry: {problem}")

    async def prerender_variants(
        self, twin_like: PatientTwin, moments: list[str] | None = None
    ) -> dict[str, SendableVideo]:
        """Pre-render common moments for a doctor. twin_like supplies account and doctor ids."""
        out: dict[str, SendableVideo] = {}
        for moment in moments or sorted(COMMON_MOMENTS):
            brief = Brief(
                move=Move.send,
                moment=moment,
                patient_specific=False,
                video_needed=True,
                what_to_say=MOMENT_BRIEFS.get(moment, ""),
                claim_context="cost" if moment == "cost" else "education",
                language=twin_like.language,
                audience=DecisionMaker.self_,
            )
            out[moment] = await self.produce(brief, twin_like)
        return out

    # Variant cache ----------------------------------------------------------------------------

    def _variant(self, key: str) -> SendableVideo | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(variant_cache.c.data).where(variant_cache.c.variant_key == key)
            ).first()
        if row is None:
            return None
        video = SendableVideo.model_validate(row.data)
        return video.model_copy(
            update={"cached": True, "render_cost_estimate": RenderCost(minutes=0.0, usd=0.0)}
        )

    def _store_variant(self, key: str, doctor_id: str, brief: Brief, video: SendableVideo) -> None:
        with self.engine.begin() as conn:
            exists = conn.execute(
                select(variant_cache.c.variant_key).where(variant_cache.c.variant_key == key)
            ).first()
            if exists:
                return
            conn.execute(
                insert(variant_cache).values(
                    variant_key=key,
                    doctor_id=doctor_id,
                    moment=brief.moment or "",
                    language=brief.language,
                    hoot_video_ref=video.video_ref,
                    created_at=utcnow(),
                    data=video.model_dump(mode="json"),
                )
            )


def variant_key(doctor_id: str, moment: str, language: str, library_version: str) -> str:
    raw = f"{doctor_id}|{moment}|{language}|{library_version}"
    return f"{doctor_id}:{moment}:{language}:{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def _ref(result: RenderResult) -> str:
    if not result.hoot_video_ref:
        raise StudioError("render has no Hoot video ref")
    return result.hoot_video_ref
