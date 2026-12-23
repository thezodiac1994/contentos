"""Mobile ops service: critical alerts, slash commands, and idempotent button handling."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Protocol

from contentos.ops.channel import OpsChannel
from contentos.ops.models import (
    ACTION_LABELS,
    ActionButton,
    ActionKind,
    AlertContract,
    ButtonTapAction,
    ChannelMessage,
    ParsedAction,
    SentMessage,
    SlashCommandAction,
    VideoStatusContract,
    allowed_actions_for_breaker,
)
from contentos.ops.store import InMemoryOpsStore, OpsStore


@dataclass
class SpendSnapshot:
    day_spent_usd: float
    day_cap_usd: float
    month_spent_usd: float
    month_cap_usd: float
    costliest_videos: list[tuple[str, float]] = field(default_factory=list)


@dataclass
class DigestSnapshot:
    published_today: int
    top_movers: list[str]
    spend: SpendSnapshot
    rsi_changes: list[tuple[str, str]]  # (mutation_id, description)
    pending_studio_cards: int
    soak_summary: str = "No adverse signal detected on active soak videos."


@dataclass
class FactoryStatusSnapshot:
    running: bool
    jobs_by_stage: dict[str, int]
    open_alerts: int
    next_publishes: list[VideoStatusContract]


class OpsBackend(Protocol):
    """Domain backend interface consumed by OpsService (seam for Postgres/API)."""

    def get_factory_status(self) -> FactoryStatusSnapshot: ...
    def get_spend_snapshot(self) -> SpendSnapshot: ...
    def get_digest_snapshot(self) -> DigestSnapshot: ...
    def pause_channel(self, channel_name: str, *, actor: str) -> str: ...
    def resume_channel(self, channel_name: str, *, actor: str) -> str: ...
    def apply_alert_action(self, alert_id: str, action: ActionKind, *, actor: str) -> str: ...
    def undo_rsi_mutation(self, mutation_id: str, *, actor: str) -> str: ...


class InMemoryOpsBackend:
    """Stateful in-memory backend for tests and local development."""

    def __init__(
        self,
        *,
        running: bool = True,
        channels: dict[str, str] | None = None,
        videos: list[VideoStatusContract] | None = None,
        spend: SpendSnapshot | None = None,
        digest: DigestSnapshot | None = None,
    ) -> None:
        self.running = running
        self.channels: dict[str, str] = dict(
            channels or {"KestrelAtlas": "full_autopilot", "CinderWorkshop": "safe_launch_mode"}
        )
        self.videos: list[VideoStatusContract] = list(videos or [])
        self.spend = spend or SpendSnapshot(
            day_spent_usd=3.42,
            day_cap_usd=15.00,
            month_spent_usd=48.75,
            month_cap_usd=250.00,
            costliest_videos=[
                ("How Clockwork Lighthouses Kept Time in Fog", 2.18),
                ("Why Desert Wind Towers Need No Fans", 1.94),
                ("Inside a Paper-Bridge Truss Test", 1.62),
            ],
        )
        self.digest = digest or DigestSnapshot(
            published_today=2,
            top_movers=[
                "How Clockwork Lighthouses Kept Time in Fog: 14.2k engaged views, 7.1% CTR, 54% AVD",
                "Folding a 40-Foot Solar Sail (Short #1): 9.8k engaged views, 76% stayed-to-watch",
            ],
            spend=self.spend,
            rsi_changes=[
                ("mut-001", "KestrelAtlas pacing.target_wpm 158 -> 166"),
            ],
            pending_studio_cards=1,
        )
        self.applied_actions: list[tuple[str, str, str]] = []
        self.undone_mutations: list[tuple[str, str]] = []
        self.open_alerts_count = 1

    def get_factory_status(self) -> FactoryStatusSnapshot:
        by_stage: dict[str, int] = {}
        for v in self.videos:
            by_stage[v.stage] = by_stage.get(v.stage, 0) + 1
        next_pub = [v for v in self.videos if v.publish_slot_at is not None][:3]
        return FactoryStatusSnapshot(
            running=self.running,
            jobs_by_stage=by_stage or {"Unlisted Soak": 2, "Rendered": 1},
            open_alerts=self.open_alerts_count,
            next_publishes=next_pub,
        )

    def get_spend_snapshot(self) -> SpendSnapshot:
        return self.spend

    def get_digest_snapshot(self) -> DigestSnapshot:
        return self.digest

    def pause_channel(self, channel_name: str, *, actor: str) -> str:
        self.channels[channel_name] = "paused"
        return f"Paused {channel_name}"

    def resume_channel(self, channel_name: str, *, actor: str) -> str:
        self.channels[channel_name] = "full_autopilot"
        return f"Resumed {channel_name}"

    def apply_alert_action(self, alert_id: str, action: ActionKind, *, actor: str) -> str:
        self.applied_actions.append((alert_id, action, actor))
        if self.open_alerts_count > 0:
            self.open_alerts_count -= 1
        return f"Applied {action} on alert {alert_id}"

    def undo_rsi_mutation(self, mutation_id: str, *, actor: str) -> str:
        self.undone_mutations.append((mutation_id, actor))
        return f"Rolled back RSI change {mutation_id}"


class OpsService:
    """Orchestrates alerts, slash commands, and idempotent button taps over OpsChannel."""

    def __init__(
        self,
        channel: OpsChannel,
        backend: OpsBackend,
        store: OpsStore | None = None,
        *,
        token_ttl_hours: int = 72,
    ) -> None:
        self.channel = channel
        self.backend = backend
        self.store = store or InMemoryOpsStore()
        self.token_ttl_hours = token_ttl_hours
        self._alert_messages: dict[str, tuple[str, str]] = {}  # alert_id -> (header_text, channel_name)

    def send_breaker_alert(
        self,
        chat_id: str,
        alert: AlertContract,
        *,
        is_strike_freeze: bool = False,
        now: datetime | None = None,
    ) -> SentMessage:
        """Send a critical circuit-breaker alert with single-use inline buttons."""
        allowed = allowed_actions_for_breaker(alert.breaker, is_strike_freeze=is_strike_freeze)
        # Intersect with alert.actions if caller provided actions; otherwise use allowed policy.
        requested = [a.action for a in alert.actions] if alert.actions else allowed
        permitted = [a for a in requested if a in allowed]

        buttons: list[ActionButton] = []
        for act in permitted:
            record = self.store.issue_token(
                alert_id=str(alert.id),
                action=act,
                ttl_hours=self.token_ttl_hours,
                target_channel=alert.channel_name,
                now=now,
            )
            buttons.append(ActionButton(label=ACTION_LABELS[act], callback_data=record.token))

        channel_label = alert.channel_name or "Factory"
        text_lines = [
            f"{'HOLD' if alert.breaker else 'ACTION NEEDED'}  {channel_label}",
            f'"{alert.title}"',
            alert.body or "Manual review required.",
            "Everything else is still running.",
        ]
        text = "\n".join(text_lines)
        self._alert_messages[str(alert.id)] = (text, channel_label)

        rows: list[list[ActionButton]] = []
        if buttons:
            rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]

        return self.channel.send(chat_id, ChannelMessage(text=text, buttons=rows))

    def handle_action(
        self,
        parsed: ParsedAction,
        *,
        now: datetime | None = None,
    ) -> dict[str, str]:
        """Dispatch a parsed slash command or inline button tap."""
        if isinstance(parsed, SlashCommandAction):
            return self._handle_command(parsed, now=now)
        if isinstance(parsed, ButtonTapAction):
            return self._handle_button_tap(parsed, now=now)
        return {"status": "ignored"}

    def _handle_command(
        self,
        cmd: SlashCommandAction,
        *,
        now: datetime | None = None,
    ) -> dict[str, str]:
        actor = cmd.username or cmd.user_id

        if cmd.command == "/status":
            snap = self.backend.get_factory_status()
            state_label = "RUNNING" if snap.running else "PAUSED"
            stages = ", ".join(f"{k}: {v}" for k, v in snap.jobs_by_stage.items()) or "none"
            lines = [
                f"Factory: {state_label}",
                f"Jobs by stage: {stages}",
                f"Open alerts: {snap.open_alerts}",
            ]
            if snap.next_publishes:
                lines.append("Next publishes:")
                for v in snap.next_publishes[:3]:
                    slot = v.publish_slot_at.isoformat() if v.publish_slot_at else "unscheduled"
                    lines.append(f"- {v.channel_name}: {v.title or v.video_id} ({slot})")
            else:
                lines.append("Next publishes: none scheduled")
            self.channel.send(cmd.chat_id, ChannelMessage(text="\n".join(lines)))
            return {"status": "ok", "command": "/status"}

        if cmd.command in ("/pause", "/resume"):
            channel_name = cmd.args.strip()
            if not channel_name:
                self.channel.send(
                    cmd.chat_id,
                    ChannelMessage(text=f"Usage: {cmd.command} <channel>"),
                )
                return {"status": "invalid_args", "command": cmd.command}

            if cmd.command == "/pause":
                summary = self.backend.pause_channel(channel_name, actor=actor)
                undo_op = "resume_channel"
            else:
                summary = self.backend.resume_channel(channel_name, actor=actor)
                undo_op = "pause_channel"

            undo_rec = self.store.issue_token(
                alert_id=None,
                action="undo",
                ttl_hours=self.token_ttl_hours,
                target_channel=channel_name,
                undo_operation=undo_op,
                now=now,
            )
            self.channel.send(
                cmd.chat_id,
                ChannelMessage(
                    text=f"{summary}.",
                    buttons=[[ActionButton(label="Undo", callback_data=undo_rec.token)]],
                ),
            )
            return {"status": "ok", "command": cmd.command}

        if cmd.command == "/budget":
            sp = self.backend.get_spend_snapshot()
            lines = [
                "Budget",
                f"Today: ${sp.day_spent_usd:.2f} / ${sp.day_cap_usd:.2f}",
                f"Month: ${sp.month_spent_usd:.2f} / ${sp.month_cap_usd:.2f}",
                "Top 3 costliest videos:",
            ]
            for title, cost in sp.costliest_videos[:3]:
                lines.append(f"- {title}: ${cost:.2f}")
            self.channel.send(cmd.chat_id, ChannelMessage(text="\n".join(lines)))
            return {"status": "ok", "command": "/budget"}

        if cmd.command == "/digest":
            dg = self.backend.get_digest_snapshot()
            lines = [
                "Daily Digest",
                f"Published today: {dg.published_today}",
                f"Spend: ${dg.spend.day_spent_usd:.2f}/${dg.spend.day_cap_usd:.2f} today | "
                f"${dg.spend.month_spent_usd:.2f}/${dg.spend.month_cap_usd:.2f} month",
                f"Soak status: {dg.soak_summary}",
                f"Pending Studio cards: {dg.pending_studio_cards}",
            ]
            if dg.top_movers:
                lines.append("Top movers:")
                for m in dg.top_movers[:3]:
                    lines.append(f"- {m}")
            buttons: list[list[ActionButton]] = []
            if dg.rsi_changes:
                lines.append("Automatic RSI changes:")
                for mut_id, desc in dg.rsi_changes[:3]:
                    lines.append(f"- {desc}")
                    undo_rec = self.store.issue_token(
                        alert_id=None,
                        action="undo",
                        ttl_hours=self.token_ttl_hours,
                        undo_operation="undo_rsi",
                        undo_target_id=mut_id,
                        now=now,
                    )
                    buttons.append(
                        [ActionButton(label=f"Undo {mut_id}", callback_data=undo_rec.token)]
                    )
            self.channel.send(cmd.chat_id, ChannelMessage(text="\n".join(lines), buttons=buttons))
            return {"status": "ok", "command": "/digest"}

        self.channel.send(
            cmd.chat_id,
            ChannelMessage(
                text="Unknown command. Try /status, /pause <channel>, /resume <channel>, /budget, or /digest."
            ),
        )
        return {"status": "unknown_command", "command": cmd.command}

    def _handle_button_tap(
        self,
        tap: ButtonTapAction,
        *,
        now: datetime | None = None,
    ) -> dict[str, str]:
        actor = tap.username or tap.user_id
        current = now or datetime.now(timezone.utc)
        outcome, record = self.store.consume_token(tap.callback_data, actor=actor, now=current)

        if outcome == "not_found":
            self.channel.answer_callback(tap.callback_query_id, "Unknown or invalid action.")
            return {"status": "not_found"}

        if outcome == "already_used":
            self.channel.answer_callback(tap.callback_query_id, "Already handled.")
            return {"status": "already_handled"}

        if outcome == "expired":
            self.channel.answer_callback(tap.callback_query_id, "Action link expired (>72h).")
            return {"status": "expired"}

        assert record is not None

        # Two-step confirmation for Kill (section 11.1: "Kill asks for one confirmation.")
        if record.action == "kill":
            confirm_rec = self.store.issue_token(
                alert_id=record.alert_id,
                action="confirm_kill",
                ttl_hours=1,
                target_channel=record.target_channel,
                now=current,
            )
            cancel_rec = self.store.issue_token(
                alert_id=record.alert_id,
                action="cancel_kill",
                ttl_hours=1,
                target_channel=record.target_channel,
                now=current,
            )
            base_text = self._alert_messages.get(record.alert_id or "", ("HOLD", ""))[0]
            confirm_msg = ChannelMessage(
                text=f"{base_text}\n\nConfirm Kill? This cancels the job permanently.",
                buttons=[
                    [
                        ActionButton(label="Confirm Kill", callback_data=confirm_rec.token),
                        ActionButton(label="Cancel", callback_data=cancel_rec.token),
                    ]
                ],
            )
            self.channel.answer_callback(tap.callback_query_id, "Tap Confirm Kill to proceed.")
            if tap.message_id:
                self.channel.edit(tap.chat_id, tap.message_id, confirm_msg)
            else:
                self.channel.send(tap.chat_id, confirm_msg)
            return {"status": "confirm_required", "action": "kill"}

        if record.action == "cancel_kill":
            base_text = self._alert_messages.get(record.alert_id or "", ("HOLD", ""))[0]
            self.channel.answer_callback(tap.callback_query_id, "Kill cancelled; job stays held.")
            if tap.message_id:
                self.channel.edit(
                    tap.chat_id,
                    tap.message_id,
                    ChannelMessage(text=f"{base_text}\n\nKill cancelled by {actor}. Job stays held."),
                )
            return {"status": "cancelled", "action": "kill"}

        if record.action == "confirm_kill":
            assert record.alert_id is not None
            result_text = self.backend.apply_alert_action(record.alert_id, "kill", actor=actor)
            self.store.mark_alert_tokens_used(record.alert_id, actor=actor, now=current)
            base_text = self._alert_messages.get(record.alert_id, ("HOLD", ""))[0]
            self.channel.answer_callback(tap.callback_query_id, "Killed.")
            if tap.message_id:
                self.channel.edit(
                    tap.chat_id,
                    tap.message_id,
                    ChannelMessage(text=f"{base_text}\n\nResult: {result_text} (by {actor})"),
                )
            return {"status": "handled", "action": "kill"}

        if record.action == "undo":
            if record.undo_operation == "resume_channel" and record.target_channel:
                result_text = self.backend.resume_channel(record.target_channel, actor=actor)
            elif record.undo_operation == "pause_channel" and record.target_channel:
                result_text = self.backend.pause_channel(record.target_channel, actor=actor)
            elif record.undo_operation == "undo_rsi" and record.undo_target_id:
                result_text = self.backend.undo_rsi_mutation(record.undo_target_id, actor=actor)
            else:
                result_text = "Undo applied"
            self.channel.answer_callback(tap.callback_query_id, result_text)
            if tap.message_id:
                self.channel.edit(
                    tap.chat_id,
                    tap.message_id,
                    ChannelMessage(text=f"Undone: {result_text} (by {actor})"),
                )
            return {"status": "handled", "action": "undo"}

        # Standard single-tap breaker actions: approve, retry, pause_channel
        assert record.alert_id is not None
        if record.action == "pause_channel" and record.target_channel:
            self.backend.pause_channel(record.target_channel, actor=actor)
        result_text = self.backend.apply_alert_action(record.alert_id, record.action, actor=actor)
        self.store.mark_alert_tokens_used(record.alert_id, actor=actor, now=current)
        base_text = self._alert_messages.get(record.alert_id, ("HOLD", ""))[0]
        self.channel.answer_callback(tap.callback_query_id, f"{ACTION_LABELS[record.action]} applied.")
        if tap.message_id:
            self.channel.edit(
                tap.chat_id,
                tap.message_id,
                ChannelMessage(text=f"{base_text}\n\nResult: {result_text} (by {actor})"),
            )
        return {"status": "handled", "action": record.action}
