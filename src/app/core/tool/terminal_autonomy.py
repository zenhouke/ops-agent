from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from app.core.loop.loop_events import LoopEvent
from app.core.loop.loop_state import LoopState
from app.core.loop.message_manager import MessageManager
from app.core.loop.runtime_manager import LoopRuntimeManager
from app.core.tool.handler import ToolDisplayMetadata
from app.core.tool.schema import LLMToolDefinition
from app.core.tool.ports import AssetCatalog


def _json_tool_output(tool: str, status: str, payload: dict[str, Any] | None = None) -> str:
    return json.dumps({"tool": tool, "status": status, **(payload or {})}, ensure_ascii=False, separators=(",", ":"))


class ListAssetsHandler:
    def __init__(self, catalog: AssetCatalog) -> None:
        self._catalog = catalog

    @property
    def definition(self) -> LLMToolDefinition:
        return LLMToolDefinition(
            name="list_assets",
            description="List visible diagnostic assets with non-secret connection summaries. Only call this when remote asset discovery is required for the user's task.",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Case-insensitive name, IP, vendor, group or tag search; leave empty to discover candidates."},
                    "asset_type": {"type": "string", "description": "Optional exact asset type filter."},
                    "offset": {"type": "integer", "minimum": 0, "default": 0},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                    "intent": {
                        "type": "string",
                        "enum": ["user_requested_assets", "remote_execution_required"],
                        "description": "Why asset discovery is needed. Use user_requested_assets when the user asked about assets/hosts; use remote_execution_required when the task cannot be completed in the current authorized terminal context.",
                    },
                    "justification": {
                        "type": "string",
                        "description": "A concise explanation grounded in the user's request or current task requirements.",
                    },
                },
                "required": ["intent", "justification"],
            },
        )

    def needs_approval(self, args: dict[str, Any]) -> tuple[str, str]:
        intent = str(args.get("intent") or "").strip()
        justification = str(args.get("justification") or "").strip()
        if intent not in {"user_requested_assets", "remote_execution_required"} or not justification:
            return "deny", "Asset discovery requires an explicit intent and justification."
        return "allow", "Listing assets only returns non-secret summaries."

    def display_metadata(self, args: dict[str, Any]) -> ToolDisplayMetadata:
        _ = args
        return ToolDisplayMetadata(
            description="List visible diagnostic assets.",
            display_text="List assets",
            extra={"kind": "asset_list"},
        )

    def execute(self, *, state: LoopState, step_id: str, args: dict[str, Any], manager: MessageManager | None = None) -> Iterator[LoopEvent]:
        _ = state, step_id
        assets = self._catalog.list_assets()
        query = str(args.get("query") or "").strip().casefold()
        asset_type = str(args.get("asset_type") or "").strip()
        assets = [asset for asset in assets
                  if (not asset_type or asset.asset_type == asset_type)
                  and (not query or query in " ".join((asset.name, asset.host, asset.vendor, asset.group_name, *asset.tags)).casefold())]
        offset = max(0, int(args.get("offset") or 0))
        limit = max(1, min(100, int(args.get("limit") or 50)))
        result = {
            "total": len(assets),
            "next_offset": offset + limit if offset + limit < len(assets) else None,
            "assets": [
                {
                    "asset_id": asset.id,
                    "name": asset.name,
                    "asset_type": asset.asset_type,
                    "group_id": asset.group_id,
                    "host": asset.host,
                    "vendor": asset.vendor,
                    "group_name": asset.group_name,
                    "access_via": asset.access_via,
                    "connection_status": "not_checked",
                    "tags": list(asset.tags),
                    "connectable": asset.id is not None,
                }
                for asset in assets[offset:offset + limit]
                if asset.id is not None
            ]
        }
        output = _json_tool_output("list_assets", "ok", result)
        if manager:
            yield from manager.update(tool_output=output)
        return True, output


class RequestTerminalSessionHandler:
    def __init__(self, runtime_manager: LoopRuntimeManager, *, catalog: AssetCatalog) -> None:
        self._runtime_manager = runtime_manager
        self._catalog = catalog

    @property
    def definition(self) -> LLMToolDefinition:
        return LLMToolDefinition(
            name="request_terminal_session",
            description="Request user approval to open a terminal session for a visible asset.",
            input_schema={
                "type": "object",
                "properties": {
                    "asset_id": {"type": "integer", "description": "Target asset ID."},
                    "reason": {"type": "string", "description": "Why this terminal session is needed."},
                    "intent": {
                        "type": "string",
                        "enum": ["user_requested_connection", "remote_execution_required"],
                        "description": "Why remote terminal access is needed. Use user_requested_connection when the user asked to connect to an asset; use remote_execution_required when the task cannot be completed in the current authorized terminal context.",
                    },
                },
                "required": ["asset_id", "reason", "intent"],
            },
        )

    def needs_approval(self, args: dict[str, Any]) -> tuple[str, str]:
        intent = str(args.get("intent") or "").strip()
        reason = str(args.get("reason") or "").strip()
        if intent not in {"user_requested_connection", "remote_execution_required"} or not reason:
            return "deny", "Remote terminal requests require an explicit intent and reason."
        return "allow", "Terminal session requests require separate user confirmation."

    def display_metadata(self, args: dict[str, Any]) -> ToolDisplayMetadata:
        asset_id = args.get("asset_id")
        return ToolDisplayMetadata(
            description="Request terminal access for an asset.",
            display_text=f"Request terminal access for asset {asset_id}",
            extra={"kind": "terminal_request"},
        )

    def execute(self, *, state: LoopState, step_id: str, args: dict[str, Any], manager: MessageManager | None = None) -> Iterator[LoopEvent]:
        _ = step_id
        try:
            asset_id = int(args.get("asset_id") or -1)
        except (TypeError, ValueError):
            output = _json_tool_output("request_terminal_session", "error", {"message": "A valid asset_id is required to request terminal access."})
            if manager:
                yield from manager.update(tool_output=output)
            return False, output
        reason = str(args.get("reason") or "").strip()
        if not reason:
            output = _json_tool_output("request_terminal_session", "error", {"message": "A reason is required to request terminal access."})
            if manager:
                yield from manager.update(tool_output=output)
            return False, output
        allowed_asset_ids = state.context.allowed_asset_ids
        if allowed_asset_ids and asset_id not in allowed_asset_ids:
            output = _json_tool_output(
                "request_terminal_session",
                "rejected",
                {
                    "assetId": asset_id,
                    "allowedAssetIds": list(allowed_asset_ids),
                    "message": (
                        "Asset is outside the assets selected for this conversation. "
                        "Refuse execution on unselected assets and ask the user to select the asset in the chat dialog if access is needed."
                    ),
                },
            )
            if manager:
                yield from manager.update(tool_output=output)
            return False, output
        scope_expansion_required = asset_id not in allowed_asset_ids
        asset = self._catalog.get_asset(asset_id)
        if asset is None or asset.id is None:
            output = _json_tool_output("request_terminal_session", "error", {"assetId": asset_id, "message": "Asset is not visible or does not exist."})
            if manager:
                yield from manager.update(tool_output=output)
            return False, output
        if self._runtime_manager.has_active_initial_authorization(state.context.runtime_id, asset.id):
            output = _json_tool_output(
                "request_terminal_session",
                "already_authorized",
                {
                    "assetId": asset.id,
                    "assetName": asset.name,
                    "message": "The current terminal is already authorized for this asset. Use execute_command with the current authorization instead of requesting a new terminal session.",
                },
            )
            if manager:
                yield from manager.update(tool_output=output)
            return False, output
        request, _token, event = self._runtime_manager.create_terminal_request(
            state.context.runtime_id,
            conversation_id=state.context.conversation_id,
            asset_id=asset.id,
            asset_name=asset.name,
            reason=reason,
            scope_expansion_required=scope_expansion_required,
        )
        yield LoopEvent(
            event_type="terminal_session_request",
            runtime_id=state.context.runtime_id,
            phase=state.phase,
            payload=event,
        )
        output = _json_tool_output(
            "request_terminal_session",
            "pending_user_confirmation",
            {
                "requestId": request.request_id,
                "assetId": request.asset_id,
                "assetName": request.asset_name,
                "reason": request.reason,
                "scopeExpansionRequired": request.scope_expansion_required,
            },
        )
        if manager:
            yield from manager.update(tool_output=output)
        return True, output
