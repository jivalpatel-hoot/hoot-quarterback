"""Step 2 of a wake: update the twin from the signal. Pure and deterministic."""

from __future__ import annotations

from datetime import datetime

from quarterback.signals import Signal, SignalKind
from quarterback.twin import (
    Channel,
    DecisionMaker,
    Direction,
    PatientTwin,
    Stage,
    TouchKind,
    TouchRecord,
)

LOW_WATCH = 30.0
FULL_WATCH = 80.0


def _channel(value: object) -> Channel | None:
    try:
        return Channel(str(value)) if value else None
    except ValueError:
        return None


def twin_from_enrollment(signal: Signal, now: datetime) -> PatientTwin:
    p = signal.payload
    twin = PatientTwin(
        patient_id=signal.patient_id,
        account_id=str(p.get("account_id") or "unknown"),
        journey_id=str(p.get("journey_id") or "default"),
        doctor_id=str(p.get("doctor_id") or "unknown"),
        approved_content_set_id=str(p.get("content_set_id") or p.get("account_id") or "unknown"),
        first_name=p.get("first_name"),
        language=str(p.get("language") or "en"),
        channel_preference=_channel(p.get("channel_preference")) or Channel.sms,
    )
    if p.get("decision_maker"):
        try:
            twin.decision_maker = DecisionMaker(str(p["decision_maker"]))
        except ValueError:
            pass
    c = twin.consent
    c.sms_opted_in = bool(p.get("sms_opted_in", False))
    c.rcs_opted_in = bool(p.get("rcs_opted_in", False))
    c.email_opted_in = bool(p.get("email_opted_in", False))
    c.timezone = str(p.get("timezone") or c.timezone)
    c.consent_source = "hoot_enrollment"
    twin.history.append(
        TouchRecord(
            timestamp=now,
            direction=Direction.inbound,
            kind=TouchKind.system_event,
            content_ref=signal.signal_id,
        )
    )
    twin.scores_at_last_wake = twin.scores.values()
    return twin


def apply_signal(twin: PatientTwin, signal: Signal, now: datetime) -> PatientTwin:
    p = signal.payload
    channel = _channel(p.get("channel"))

    if signal.kind == SignalKind.reply:
        text = str(p.get("body") or "")
        twin.history.append(
            TouchRecord(
                timestamp=now,
                direction=Direction.inbound,
                channel=channel,
                kind=TouchKind.question if "?" in text else TouchKind.reply,
                content_ref=str(p.get("message_id") or signal.signal_id),
                text=text,
            )
        )
        engaged = twin.scores.emotional_readiness.value
        twin.scores.set("emotional_readiness", engaged + 0.05, "patient replied", now)
        if twin.stage == Stage.educated:
            twin.stage = Stage.deciding

    elif signal.kind == SignalKind.watch_event:
        pct = float(p.get("watch_pct") or 0.0)
        twin.history.append(
            TouchRecord(
                timestamp=now,
                direction=Direction.inbound,
                kind=TouchKind.watch_event,
                content_ref=str(p.get("video_id") or ""),
                watch_pct=pct,
            )
        )
        prev = twin.scores.clinical_understanding.value
        blended = 0.6 * prev + 0.4 * (pct / 100.0)
        twin.scores.set("clinical_understanding", blended, f"watched {pct:.0f}% of a video", now)
        if pct < LOW_WATCH:
            behavioral = twin.scores.behavioral_fit.value
            twin.scores.set("behavioral_fit", behavioral - 0.15, "video abandoned early", now)
        if pct >= FULL_WATCH and twin.stage == Stage.enrolled:
            twin.stage = Stage.educated

    elif signal.kind == SignalKind.delivery_status:
        twin.history.append(
            TouchRecord(
                timestamp=now,
                direction=Direction.inbound,
                channel=channel,
                kind=TouchKind.system_event,
                content_ref=f"status:{p.get('status')}:{p.get('message_id')}",
            )
        )

    elif signal.kind == SignalKind.opt_out:
        c = twin.consent
        if channel == Channel.sms:
            c.sms_opted_in = False
        elif channel == Channel.rcs:
            c.rcs_opted_in = False
        elif channel == Channel.email:
            c.email_opted_in = False
        else:
            c.sms_opted_in = c.rcs_opted_in = c.email_opted_in = c.voice_opted_in = False
        if channel in (Channel.sms, Channel.rcs):
            # Carrier STOP on one text channel is treated as stopping both text channels.
            c.sms_opted_in = c.rcs_opted_in = False
        if not (c.sms_opted_in or c.rcs_opted_in or c.email_opted_in):
            c.opted_out_at = now
            twin.stage = Stage.paused
            twin.timer_at = None
            twin.timer_reason = None
        twin.history.append(
            TouchRecord(
                timestamp=now,
                direction=Direction.inbound,
                channel=channel,
                kind=TouchKind.system_event,
                content_ref=f"opt_out:{p.get('via') or p.get('source') or 'hoot'}",
            )
        )

    elif signal.kind == SignalKind.system:
        twin.history.append(
            TouchRecord(
                timestamp=now,
                direction=Direction.inbound,
                kind=TouchKind.system_event,
                content_ref=signal.source_event_type or "system",
            )
        )
    return twin
